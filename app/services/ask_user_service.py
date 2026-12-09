"""
用户提问网关（ask_user）
========================
让 Agent 在工具循环中途向用户弹出一个结构化问题并暂停本轮，直到用户回答或超时：

- ask()：创建待答问题并通过当前轮次的事件通道（ContextVar TURN_EVENT_SINK）推送
  question 事件；随后等待回答。等待期间每 _HEARTBEAT_SECONDS 推送一次 heartbeat，
  避免反向代理因长时间无数据掐断 SSE。
- answer()：回答端点调用，按 question_id 找到 Future 并唤醒等待中的工具调用。
- 超时不视为错误：返回提示文本让模型基于合理假设继续，绝不阻断对话。

限制：待答问题保存在进程内存（Future 无法跨进程唤醒）。部署为单进程/单 worker
时工作正常；若将来启用多 worker，需要换成带会话粘滞的路由或外部消息队列。
"""
import asyncio
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.logging import logger

# 当前轮次的事件出口：run_turn 在执行工具前注入一个 put_nowait 回调，
# 工具（ask_user）借此把 question/heartbeat 事件送回 SSE 队列
TURN_EVENT_SINK: ContextVar[Optional[Callable[[Dict[str, Any]], None]]] = ContextVar(
    "agent_turn_event_sink", default=None
)

# 等待回答期间的保活间隔（秒）
_HEARTBEAT_SECONDS = 15.0

# 待答问题：question_id → 等待中的调用
_pending: Dict[str, "_PendingQuestion"] = {}


@dataclass
class _PendingQuestion:
    session_id: str
    user_id: str
    future: "asyncio.Future[str]"
    created_at: float


async def ask(
    *,
    session_id: str,
    user_id: str,
    question: str,
    options: List[str],
    multi_select: bool,
    allow_free_text: bool,
    timeout_seconds: float,
) -> Tuple[bool, str]:
    """推送 question 事件并等待用户回答。

    返回 (是否拿到回答, 文本)：False 时文本是给模型的引导语（超时/通道不可用），
    由工具层决定是否加「用户回答：」前缀。
    """
    emit = TURN_EVENT_SINK.get()
    if emit is None:
        return (
            False,
            "ask_user 当前不可用（没有前端事件通道），请直接给出回答或说明需要用户补充的信息。",
        )

    timeout = max(float(timeout_seconds), 0.1)
    question_id = f"q-{uuid.uuid4().hex[:12]}"
    future: "asyncio.Future[str]" = asyncio.get_running_loop().create_future()
    _pending[question_id] = _PendingQuestion(
        session_id=session_id,
        user_id=user_id,
        future=future,
        created_at=time.time(),
    )
    emit({
        "type": "question",
        "question_id": question_id,
        "session_id": session_id,
        "content": question,
        "options": options,
        "multi_select": multi_select,
        "allow_free_text": allow_free_text,
        "timeout_seconds": int(timeout),
    })
    logger.info(
        f"会话 {session_id} 向用户提问 {question_id}：{question[:60]}（选项 {len(options)} 个）"
    )

    try:
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                # 超时与回答到达可能同时发生：先看 Future 是否已被唤醒
                if future.done():
                    return True, (future.result() or "").strip() or "用户未填写内容。"
                logger.info(f"提问 {question_id} 等待超时（{timeout:.0f}s），模型将自行继续")
                return (
                    False,
                    f"用户未在 {int(timeout)} 秒内回答，可能暂时离开。"
                    "请基于合理默认继续完成当前任务，并在回复中说明你采用的假设；"
                    "不要再次调用本工具追问同一问题。",
                )
            done, _ = await asyncio.wait({future}, timeout=min(remaining, _HEARTBEAT_SECONDS))
            if future in done:
                answer_text = (future.result() or "").strip()
                logger.info(f"提问 {question_id} 已收到回答（{len(answer_text)} 字）")
                return True, answer_text or "用户未填写内容。"
            emit({"type": "heartbeat"})
    finally:
        _pending.pop(question_id, None)


def answer(question_id: str, user_id: str, answer_text: str) -> bool:
    """提交用户回答并唤醒等待中的工具调用。

    返回 False 表示问题不存在、已失效（超时/已取消）或不属于该用户。
    """
    pending = _pending.get(question_id)
    if pending is None or pending.user_id != user_id:
        return False
    if pending.future.done():
        return False
    pending.future.set_result(answer_text.strip())
    return True
