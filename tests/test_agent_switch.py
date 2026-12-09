"""switch_agent 工具与待切换信号的单元测试（落盘到临时目录）"""
import json

import pytest

from app.core.config import settings
from app.services import agent_memory
from app.services.agent_memory import AgentMemoryService
from app.services.agent_profiles import get_profile
from app.services.agent_service import AgentService
from app.services.agent_tools import build_registry


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_memory, "AGENT_SESSIONS_DIR", tmp_path / "sessions")
    monkeypatch.setattr(agent_memory, "AGENT_MEMORY_DIR", tmp_path / "memory")
    monkeypatch.setattr(settings, "AGENT_ROUTING_ENABLED", True)
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "rules")
    return AgentMemoryService()


def _read_session(session_id: str):
    path = agent_memory.AGENT_SESSIONS_DIR / f"{session_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


async def test_switch_agent_takes_effect_next_turn(memory):
    session = await memory.create_session("u1", "office", "测试")
    registry = build_registry(
        get_profile("office"), session_id=session["id"], memory=memory
    )
    assert registry.has_tool("switch_agent")

    result = await registry.execute(
        "switch_agent",
        json.dumps({"agent": "coding", "reason": "需要修改项目代码"}),
    )
    assert "下一轮" in result
    raw = _read_session(session["id"])
    assert raw["assistant_type"] == "office"  # 本轮不切换人格
    assert raw["pending_agent"]["agent"] == "coding"

    service = AgentService(memory=memory)
    new_session, decision = await service.resolve_session(
        "u1", session["id"], "auto", "继续处理"
    )
    assert decision.agent == "coding"
    assert decision.mode == "tool"
    assert new_session["assistant_type"] == "coding"

    raw = _read_session(session["id"])
    assert "pending_agent" not in raw
    last_switch = raw["agent_switches"][-1]
    assert (last_switch["from"], last_switch["to"], last_switch["reason"]) == (
        "office",
        "coding",
        "switch_agent 工具",
    )


async def test_explicit_request_discards_pending(memory):
    session = await memory.create_session("u1", "office", "测试")
    await memory.set_pending_agent(session["id"], "coding", "需要改代码")

    service = AgentService(memory=memory)
    new_session, decision = await service.resolve_session(
        "u1", session["id"], "office", "先不用"
    )
    assert decision.mode == "explicit"
    assert new_session["assistant_type"] == "office"
    raw = _read_session(session["id"])
    assert "pending_agent" not in raw
    assert "agent_switches" not in raw


async def test_switch_agent_rejects_unknown_target(memory):
    session = await memory.create_session("u1", "office", "测试")
    registry = build_registry(
        get_profile("office"), session_id=session["id"], memory=memory
    )
    result = await registry.execute(
        "switch_agent", json.dumps({"agent": "ops", "reason": "试试"})
    )
    assert "未知" in result
    assert "pending_agent" not in _read_session(session["id"])


async def test_switch_agent_ignores_same_agent(memory):
    session = await memory.create_session("u1", "office", "测试")
    registry = build_registry(
        get_profile("office"), session_id=session["id"], memory=memory
    )
    result = await registry.execute(
        "switch_agent", json.dumps({"agent": "office", "reason": "测试"})
    )
    assert "无需切换" in result
    assert "pending_agent" not in _read_session(session["id"])


def test_switch_agent_not_mounted_without_session(memory):
    registry = build_registry(get_profile("office"))
    assert not registry.has_tool("switch_agent")
