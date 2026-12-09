"""
Agent 轮次执行器
================
承载「一轮对话」里与 LLM 上游的交互循环：流式请求 → 产出 delta 事件 →
模型发起工具调用时执行并回填 → 再次请求，直到模型给出最终回复。

从 agent_service.stream_turn 拆分而来（行为逐行等价，SSE 事件契约不变）：
- agent_service 保留会话定位、上下文组装、产物收集、记忆与落盘；
- 本模块只负责 while 工具循环本身，输入 messages + registry + workspace，
  输出事件流（delta / tool / notice / error），循环结束后把正文、最后一轮的
  上游元数据与上下文占用写进调用方传入的 TurnResult（异步生成器无法用
  return 带返回值，故以就地填充方式带出）。

截断自动续写：finish_reason=length 时把已流出的部分答案拼回工作副本重发
（截断根因是输出预算而非输入超窗），最多 AGENT_TRUNCATION_MAX_RETRIES 次，
每次先产出 notice 事件；重试耗尽仍无正文时产出 error 事件明确报错，
续写后仍有截断时产出 truncated_final 提醒前端可能不完整。

token 估算助手（estimate_tokens / message_tokens）也从 agent_service 迁来：
上下文组装（agent_service）与用量兜底估算（本模块）都需要，放这里供两处共用。
"""
import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

from app.core import llm
from app.core.config import settings
from app.core.logging import logger
from app.services import ask_user_service
from app.services.agent_tools.registry import ToolRegistry

# 截断续写时拼在部分答案后的续写指令（仅进本轮工作副本，不落盘）
CONTINUE_PROMPT = "你上一条回复因长度限制被截断，请从中断处继续，不要重复已有内容。"

# 单张图片的粗略 token 成本（视觉模型实际按分辨率计，取偏高常数防低估）
_IMAGE_TOKEN_COST = 1000

# 工具执行期间的轮询间隔：ask_user 会在执行中把 question/heartbeat 塞进事件队列，
# 这里边等工具边把队列内容转成 SSE 事件（普通工具几乎立即完成，开销可忽略）
_TOOL_POLL_SECONDS = 0.15


def estimate_tokens(text: str) -> int:
    """粗略估算文本 token 数：中文按 1 字 1 token，其余按 4 字符 1 token

    不引入 tokenizer 依赖；对 Qwen 系分词器误差在两成上下，配合输出预留量足够安全。
    """
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk + (len(text) - cjk) // 4 + 1


def message_tokens(message: Dict[str, Any]) -> int:
    """估算单条消息的 token 成本（content 可能是字符串或多模态 content 数组）"""
    content = message.get("content")
    if not isinstance(content, list):
        return estimate_tokens(str(content or ""))
    text_tokens = sum(
        estimate_tokens(str(part.get("text") or ""))
        for part in content
        if isinstance(part, dict) and part.get("type") == "text"
    )
    images = sum(
        1 for part in content if isinstance(part, dict) and part.get("type") == "image_url"
    )
    return text_tokens + images * _IMAGE_TOKEN_COST


@dataclass
class TurnResult:
    """一轮工具循环结束后带回给编排层的结果（由 run_turn 填充）"""

    content: str = ""                       # 各轮增量文本拼接成的完整回复
    meta: Dict[str, Any] = field(default_factory=dict)  # 最后一轮的上游元数据
    used_tokens: int = 0                    # 本轮结束后的上下文占用（usage 优先，估算兜底）
    rounds: int = 0                         # 实际执行的请求轮数（含工具轮与续写轮）


async def run_turn(
    *,
    assistant_type: str,
    messages: List[Dict[str, Any]],
    registry: ToolRegistry,
    workspace: Optional[Path] = None,
    result: TurnResult,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    max_tool_rounds: Optional[int] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """执行一轮对话的工具循环，逐个产出事件，结束时填充 result

    :param messages: 首轮组装结果（system + 历史 + 本轮用户消息），只读；
                     工具交换只进内部的 messages_work 工作副本，不落盘
    :param registry: 本 Agent 的工具注册表（definitions 供请求携带，execute 负责执行）
    :param workspace: 本轮 run_python 的工作区；未启用代码执行时为 None
    :param temperature: 角色生成参数，None 时沿用全局 LLM_TEMPERATURE
    :param max_tokens: 角色生成参数，None 时沿用全局 LLM_MAX_TOKENS
    :param max_tool_rounds: 角色工具轮数上限，None 时沿用全局配置
    :raises llm.LLMUpstreamError: 上游不可用时不捕获，向上穿透由路由层转 error 事件
    """
    tools = registry.definitions()
    round_limit = (
        max_tool_rounds
        if max_tool_rounds is not None
        else settings.AGENT_SKILL_MAX_TOOL_ROUNDS
    )
    max_rounds = round_limit if tools else 0

    # 工具交换只进这份工作副本，不落盘、不进历史（会话 JSON 结构保持不变）；
    # 无工具时循环退化为单轮，行为与引入技能功能之前一致
    messages_work = list(messages)
    content_parts: List[str] = []
    meta: Dict[str, Any] = {}
    round_no = 0
    retries = 0
    while True:
        round_no += 1
        # 上限之后的收尾轮剥掉 tools，让模型物理上无法再发起调用
        round_tools = tools if round_no <= max_rounds else None

        meta = {}
        chunks: List[str] = []
        async for token in llm.stream_chat(
            messages_work,
            meta=meta,
            tools=round_tools,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            chunks.append(token)
            yield {"type": "delta", "content": token}
        content_parts.append("".join(chunks))
        logger.info(
            f"Agent({assistant_type}) 轮次 {round_no} 结束: finish_reason={meta.get('finish_reason')}, "
            f"文本 {len(content_parts[-1])} 字, tool_calls {len(meta.get('tool_calls') or [])}"
        )

        tool_calls = meta.get("tool_calls") or []
        if not tool_calls:
            if (
                meta.get("finish_reason") == "length"
                and retries < settings.AGENT_TRUNCATION_MAX_RETRIES
            ):
                # 输出被 max_tokens 截断：截断的根因是输出预算而非输入超窗
                # （组装时已保证输入 ≤ 预算），压缩输入治不了它。续写式重发——
                # 重置为首轮组装结果（丢弃工具交换副本），把已流出的部分答案
                # 拼回去让模型接着写；delta 在前端自然追加，落盘内容为拼接全文
                retries += 1
                logger.warning(
                    f"Agent({assistant_type}) 轮次 {round_no} 输出被 max_tokens 截断"
                    f"（已有正文 {len(content_parts[-1])} 字），"
                    f"自动续写 {retries}/{settings.AGENT_TRUNCATION_MAX_RETRIES}"
                )
                yield {"type": "notice", "event": "truncated_resume", "attempt": retries}
                messages_work = list(messages)
                partial = content_parts[-1]
                if partial.strip():
                    messages_work.append({"role": "assistant", "content": partial})
                    messages_work.append({"role": "user", "content": CONTINUE_PROMPT})
                continue
            if meta.get("finish_reason") == "length" and not content_parts[-1].strip():
                # 重试耗尽后整轮仍无正文：明确报错，避免静默收尾让用户只看到残缺文本
                logger.warning(f"Agent({assistant_type}) 轮次 {round_no} 输出被 max_tokens 截断且无正文")
                yield {
                    "type": "error",
                    "message": "模型回复被截断且自动续写未成功，请重试一次，或把任务拆小一点。",
                }
            elif meta.get("finish_reason") == "length":
                # 续写后仍有截断：内容可用但告知前端可能不完整
                yield {"type": "notice", "event": "truncated_final"}
            break

        messages_work.append({
            "role": "assistant",
            # 该轮可能已有先行文本（如「我先查一下技能」），OpenAI 允许 content 为 null
            "content": content_parts[-1] or None,
            "tool_calls": tool_calls,
        })
        # 事件通道：ask_user 等长耗时工具通过 ContextVar 把 question/heartbeat
        # 放进队列，下面在等待工具完成的同时把队列内容转成 SSE 事件。
        # 仅在存在工具调用时创建，普通对话无额外开销
        event_queue: asyncio.Queue = asyncio.Queue()
        sink_token = ask_user_service.TURN_EVENT_SINK.set(event_queue.put_nowait)
        try:
            for call in tool_calls:
                # 进度事件：前端未知 type 会静默忽略，执行耗时期间也维持 SSE 不被代理掐断
                fn = call.get("function") or {}
                yield {"type": "tool", "name": fn.get("name") or "", "status": "running"}
                task = asyncio.create_task(
                    registry.execute(
                        fn.get("name") or "", fn.get("arguments") or "{}", workspace
                    )
                )
                try:
                    while True:
                        done, _ = await asyncio.wait({task}, timeout=_TOOL_POLL_SECONDS)
                        while not event_queue.empty():
                            yield event_queue.get_nowait()
                        if task in done:
                            break
                    while not event_queue.empty():
                        yield event_queue.get_nowait()
                    result_text = task.result()
                finally:
                    # 客户端断开导致生成器关闭时，连同阻塞中的工具调用一起取消；
                    # ask_user 的 finally 会清理待答问题
                    if not task.done():
                        task.cancel()
                        try:
                            await task
                        except asyncio.CancelledError:
                            pass
                        except Exception:
                            pass
                messages_work.append({
                    "role": "tool",
                    "tool_call_id": call.get("id") or "",
                    "content": result_text,
                })
        finally:
            ask_user_service.TURN_EVENT_SINK.reset(sink_token)
        if round_no >= max_rounds:
            messages_work.append({
                "role": "user",
                "content": "工具调用次数已达上限，请基于已获取的信息直接给出最终回答。",
            })
        if round_no > max_rounds + 1:
            # 硬保险丝：异常中转站在未带 tools 的轮次仍回 tool_calls 时防死循环
            break

    result.content = "".join(content_parts)
    result.meta = meta
    result.rounds = round_no

    # 本轮结束后的上下文占用：优先用上游真实 usage（最后一次请求的输入 + 输出），
    # mock/中转站拿不到时降级为本地估算；供编排层组装 context_usage
    usage = meta.get("usage")
    if usage:
        result.used_tokens = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
    else:
        result.used_tokens = sum(message_tokens(m) for m in messages_work) + estimate_tokens(result.content)
