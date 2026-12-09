"""ask_user 提问链路测试：工具注册、事件推送、回答唤醒、超时与归属校验"""
import asyncio
import json

import pytest

from app.core import llm
from app.core.config import settings
from app.services import ask_user_service
from app.services.agent_profiles import get_profile
from app.services.agent_tools import build_registry
from app.services.agent_runner import TurnResult, run_turn


@pytest.fixture(autouse=True)
def _clean_pending():
    ask_user_service._pending.clear()
    yield
    ask_user_service._pending.clear()


def test_ask_user_mounted_with_context():
    registry = build_registry(
        get_profile("office"), session_id="s1", user_id="u1", memory=object()
    )
    assert registry.has_tool("ask_user")


def test_ask_user_not_mounted_without_user_or_disabled(monkeypatch):
    registry = build_registry(get_profile("office"), session_id="s1")
    assert not registry.has_tool("ask_user")

    monkeypatch.setattr(settings, "AGENT_ASK_USER_ENABLED", False)
    registry = build_registry(get_profile("office"), session_id="s1", user_id="u1")
    assert not registry.has_tool("ask_user")


async def test_ask_wait_answer_roundtrip():
    events = []
    token = ask_user_service.TURN_EVENT_SINK.set(events.append)
    try:
        task = asyncio.create_task(
            ask_user_service.ask(
                session_id="s1",
                user_id="u1",
                question="请选择导出格式",
                options=["PDF", "Word"],
                multi_select=False,
                allow_free_text=True,
                timeout_seconds=5,
            )
        )
        for _ in range(100):
            await asyncio.sleep(0.01)
            if events:
                break
        question = events[0]
        assert question["type"] == "question"
        assert question["content"] == "请选择导出格式"
        assert question["options"] == ["PDF", "Word"]

        # 非本人回答无效，问题应继续等待
        assert not ask_user_service.answer(question["question_id"], "u2", "PDF")
        assert not task.done()

        assert ask_user_service.answer(question["question_id"], "u1", "PDF")
        assert await asyncio.wait_for(task, timeout=2) == (True, "PDF")
    finally:
        ask_user_service.TURN_EVENT_SINK.reset(token)
    assert question["question_id"] not in ask_user_service._pending


async def test_ask_times_out_and_cleans_up():
    events = []
    token = ask_user_service.TURN_EVENT_SINK.set(events.append)
    try:
        answered, result = await asyncio.wait_for(
            ask_user_service.ask(
                session_id="s1",
                user_id="u1",
                question="继续吗",
                options=[],
                multi_select=False,
                allow_free_text=True,
                timeout_seconds=0.2,
            ),
            timeout=2,
        )
    finally:
        ask_user_service.TURN_EVENT_SINK.reset(token)
    assert not answered
    assert "未在" in result
    assert events and events[0]["type"] == "question"
    assert not ask_user_service._pending


async def test_ask_user_tool_returns_answer():
    events = []
    token = ask_user_service.TURN_EVENT_SINK.set(events.append)
    try:
        registry = build_registry(
            get_profile("office"), session_id="s1", user_id="u1"
        )
        task = asyncio.create_task(
            registry.execute(
                "ask_user",
                json.dumps({"question": "用哪个模板？", "options": ["A", "B"]}),
            )
        )
        for _ in range(100):
            await asyncio.sleep(0.01)
            if events:
                break
        assert ask_user_service.answer(events[0]["question_id"], "u1", "B")
        result = await asyncio.wait_for(task, timeout=2)
    finally:
        ask_user_service.TURN_EVENT_SINK.reset(token)
    assert result == "用户回答：B"


async def test_run_turn_streams_question_and_resumes(monkeypatch):
    """工具循环里 ask_user 的事件应经 run_turn 流出，回答后同一轮继续生成"""
    async def fake_stream_chat(messages, *, meta=None, tools=None, temperature=None, max_tokens=None):
        assert meta is not None
        if not any(message.get("role") == "tool" for message in messages):
            yield "我先确认一下。"
            meta["tool_calls"] = [{
                "id": "call-1",
                "type": "function",
                "function": {
                    "name": "ask_user",
                    "arguments": json.dumps({"question": "选哪个？", "options": ["A", "B"]}),
                },
            }]
            meta["finish_reason"] = "tool_calls"
        else:
            yield "已按你的选择继续。"

    monkeypatch.setattr(llm, "stream_chat", fake_stream_chat)
    registry = build_registry(get_profile("office"), session_id="s1", user_id="u1")
    result = TurnResult()
    events = []

    async def consume():
        async for event in run_turn(
            assistant_type="office",
            messages=[{"role": "user", "content": "帮我导出"}],
            registry=registry,
            result=result,
            max_tool_rounds=2,
        ):
            events.append(event)

    task = asyncio.create_task(consume())
    for _ in range(200):
        await asyncio.sleep(0.01)
        question = next((e for e in events if e.get("type") == "question"), None)
        if question:
            break
    assert question is not None
    assert ask_user_service.answer(question["question_id"], "u1", "A")
    await asyncio.wait_for(task, timeout=5)

    assert result.content == "我先确认一下。已按你的选择继续。"
    assert any(e.get("type") == "tool" and e.get("name") == "ask_user" for e in events)
