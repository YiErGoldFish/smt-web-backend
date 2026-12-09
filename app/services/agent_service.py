"""
Agent 对话编排
==============
把「一轮对话」串起来：定位/新建会话 → 组装上下文 → 流式请求中转站 → 产出事件 → 后台抽取记忆。

产出的是纯 dict 事件，由路由层负责序列化成 SSE 的 data: 行（契约见 app/routers/ai_api.py）：
- {"type": "session", ...}  最先产出，前端由此拿到 session_id，无需先调 POST /sessions
- {"type": "delta",   ...}  模型增量文本（推理模型的推理阶段为空 content，仅作心跳）
- {"type": "tool",    ...}  工具开始执行的通知（前端当前忽略；产物等待期保持 SSE 活跃）
- {"type": "notice", ...}  非致命状态提醒：truncated_resume=回复被截断正在自动续写、
                           truncated_final=续写后仍可能不完整（前端未知 type 容错跳过）
- {"type": "question", ...} ask_user 工具向用户提问：本轮暂停在此等待，用户经
                           POST /api/v1/ai/chat/answers 回答后作为工具结果继续生成；
                           等待期间每 15 秒产出 heartbeat 事件保活
- {"type": "done",   ...}  完整回复 + 产物附件 + 上下文用量 + 上游元数据，前端用它对齐一次防止丢 delta

上游异常（LLMUpstreamError）不在这里吞掉：流式已经开始后 HTTP 状态码无法再改，
由路由层捕获并转成 error 事件收尾，比在生成器内部边 yield 边处理错误更直白。

上下文压缩：本地 GPU 模型窗口有限，组装时按 token 预算（AGENT_CONTEXT_MAX_TOKENS −
输出预留）估算 system + 历史的成本；超预算时把较早轮次交给模型压成要点摘要，
摘要持久化在会话 JSON（context_summary），后续轮次滚动合并，最近
AGENT_COMPRESSION_KEEP_RECENT 条消息永远原样保留。压缩失败或不可用时自动降级为
「从最旧开始丢弃」的兜底裁剪，至少保留最新一条，绝不阻断对话。

截断自动续写：输出被 max_tokens 截断（finish_reason=length）时，重置为组装消息、
把已流出的部分答案拼回 assistant 消息并附续写指令重发（截断根因是输出预算而非输入
超窗，压缩输入无效），最多 AGENT_TRUNCATION_MAX_RETRIES 次；每次重发先产出 notice
事件。done.context_usage 记录本轮结束后的上下文占用（上游 usage 优先、本地估算兜底），
持久化在会话 JSON（context_usage）供前端进度条与详情接口读取。

技能（function calling）：AGENT_SKILLS_ENABLED 开启且该 agent 装载了技能时，
system prompt 注入技能清单，模型按需调用 read_skill 工具读取技能正文。
工具的定义与执行统一收口在 app/services/agent_tools/（ToolRegistry 注册/分发/
参数预校验/结果截断），工具循环本体在 app/services/agent_runner.run_turn：
把 assistant(tool_calls) + tool 结果回填进**本轮工作副本** messages_work
（不落盘、不进历史），上限轮数后剥掉 tools 强制收尾。
工具失败一律转成 tool 结果文本回给模型自纠，绝不中断用户可见的流。

记忆 V2（AGENT_MEMORY_V2）：每轮对话原文追加进 memory/{user_id}/history.jsonl，
后台 curator（本模块 start_maintenance_tasks 启动）定时把新条目整理进
USER.md / MEMORY.md；关闭时回退旧的「每轮抽取条目 + JSON」行为。

autocompact：后台定时扫描空闲超 AGENT_AUTOCOMPACT_IDLE_MINUTES 且完整历史
超出上下文预算的会话，提前复用 _compress_history 压缩并持久化摘要，
避免用户隔天回来时首轮请求才触发压缩。

代码执行（run_python）：AGENT_CODE_EXEC_ENABLED 开启时工具清单追加 run_python，
本轮先建一次性工作区并把非图片附件复制进去，模型按技能说明写代码实际生成文件；
本轮结束把工作区里新增/变更的文件持久化为聊天附件，挂到 assistant 消息上
（持久化 + done 事件携带），前端即收到可预览/下载的产物文件，最后删除工作区。

邮件发送（send_mail）：AGENT_MAIL_ENABLED 开启时办公 Agent 追加 send_mail 工具，
用户明确要求发邮件时经公司邮件接口真实发送，收件人限公司域名（见 mail_tool_service）。

用户提问（ask_user）：AGENT_ASK_USER_ENABLED 开启时为所有 Agent 挂载 ask_user。
模型在工具循环中途调用时，run_turn 边执行边把 question 事件送出并等待用户回答，
回答经 /chat/answers 端点唤醒同一进程内的 Future，随后沿原 SSE 流继续生成；
超时后模型基于合理假设继续（见 app/services/ask_user_service.py）。
"""
import asyncio
import json
import re
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import llm
from app.core.config import settings
from app.core.database import engine
from app.core.logging import logger
from app.core.prompts import (
    CONTEXT_COMPRESS_PROMPT,
    MEMORY_BLOCK_TEMPLATE,
    MEMORY_EXTRACT_PROMPT,
    SYSTEM_PROMPTS,
)
from app.schemas.exception import BusinessException, ErrorCode
from app.services import attachment_service, code_exec_service, skill_service
from app.services import agent_router
from app.services.agent_memory import AgentMemoryService, memory_curator_loop
from app.services.agent_profiles import get_profile, is_enabled_agent
from app.services.agent_runner import TurnResult, estimate_tokens, message_tokens, run_turn
from app.services.agent_tools import build_registry
from app.services.code_exec_service import RUN_PYTHON_TOOL_NAME
from app.services.message_service import MessageService

# 后台任务跟踪集合（应用关闭时统一取消），沿用 knowledge_service 的做法
_background_tasks: set[asyncio.Task] = set()

# 会话标题取首条用户消息的前 20 字，与前端历史实现一致
_TITLE_MAX_CHARS = 20

# 送入抽取提示词的助手回复长度上限，避免长回复把抽取请求撑爆
_EXTRACT_REPLY_MAX_CHARS = 2000

# 记忆抽取消毒：命中「盘符路径 / URL / IPv4」任一模式的候选条目直接丢弃。
# 提示词层面已要求模型不提取这类内容，这里是纵深防御——本地量化模型并不总是听话，
# 而长期记忆会被反复注入提示词，一旦混入内网地址就是持久化的信息泄露面。
_MEMORY_SENSITIVE_RE = re.compile(
    r"[A-Za-z]:[\\/]"                       # Windows 盘符路径（z:\、d:\ ...）
    r"|https?://"                            # 任意 URL
    r"|\b\d{1,3}(?:\.\d{1,3}){3}\b",         # IPv4 地址
    re.IGNORECASE,
)


def _derive_title(message: str) -> str:
    """用首条用户消息的前 20 字作标题（压掉换行与多余空白）"""
    return " ".join(message.split())[:_TITLE_MAX_CHARS]


def _attachment_placeholders(attachments: List[Dict[str, Any]]) -> str:
    """历史轮次附件的占位文本（不重发图片，避免吃光上下文预算）"""
    tags = []
    for meta in attachments:
        kind = "图片" if meta.get("kind") == "image" else "附件"
        tags.append(f"[{kind}: {meta.get('filename') or ''}]")
    return "\n" + " ".join(tags)


# 单张图片的粗略 token 成本与 token 估算助手已迁至 agent_runner（组装与用量兜底两处共用）


def _expand_attachments(
    text: str,
    attachments: List[Dict[str, Any]],
    images_out: List[Dict[str, Any]],
    workspace_names: Optional[Dict[str, str]] = None,
) -> str:
    """把最近一条 user 消息的附件展开进消息内容

    文本/Excel 附件抽取全文以分隔块并入 text；图片转成 base64 content part 追加进
    images_out，由调用方组装成 OpenAI 多模态 content 数组。只发生在组装时，
    落盘的 content 仍是用户原文。文件读取失败降级为占位文本，不阻断对话。
    workspace_names（附件 id → 工作区文件名）非空时注明文件已进工作区，
    提示模型可用 run_python 直接读取原文件处理（抽出的文本只是预览，可能被截断）。
    """
    parts = [text] if text else []
    for meta in attachments:
        filename = meta.get("filename") or "附件"
        try:
            if meta.get("kind") == "image":
                images_out.append(attachment_service.build_image_part(meta))
                parts.append(f"[图片: {filename}]")
            else:
                body = attachment_service.extract_text(meta)
                local_name = (workspace_names or {}).get(meta.get("id") or "")
                note = (
                    f"\n（该文件已复制到本轮工作区，文件名「{local_name}」，"
                    "内容如被截断可用 run_python 工具直接读取原文件处理）"
                    if local_name
                    else ""
                )
                parts.append(f"--- 附件: {filename} ---\n{body}{note}")
        except OSError as exc:
            logger.warning(f"附件 {meta.get('id')} 读取失败，降级为占位: {exc}")
            parts.append(f"[附件已失效: {filename}]")
    return "\n\n".join(parts)


def _parse_candidates(raw: str) -> List[Dict[str, Any]]:
    """解析抽取结果中的 JSON 数组

    容忍 markdown 代码块包裹与前后多余文字：只取第一个 '[' 到最后一个 ']' 之间的内容。
    解析失败返回空列表，不抛异常。
    """
    text = (raw or "").strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        parsed = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        logger.debug(f"记忆抽取结果不是合法 JSON，跳过: {text[:200]}")
        return []
    if not isinstance(parsed, list):
        return []
    return [
        item for item in parsed
        if isinstance(item, dict) and str(item.get("content") or "").strip()
    ]


def _sanitize_memory_items(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """记忆抽取结果消毒：命中敏感模式（路径/URL/IP）的条目丢弃并告警

    提示词已禁止模型提取这类内容，此处为程序化的第二道防线。
    """
    kept: List[Dict[str, Any]] = []
    for item in candidates:
        content = str(item.get("content") or "")
        if _MEMORY_SENSITIVE_RE.search(content):
            logger.warning(f"记忆条目命中敏感模式（路径/URL/IP），已丢弃: {content[:80]}")
            continue
        kept.append(item)
    return kept


async def cancel_background_tasks() -> None:
    """应用关闭时取消尚未结束的记忆抽取任务"""
    if not _background_tasks:
        return
    logger.info(f"正在取消 {len(_background_tasks)} 个 Agent 后台任务...")
    for task in list(_background_tasks):
        task.cancel()
    await asyncio.gather(*list(_background_tasks), return_exceptions=True)


class AgentService:
    """编排一轮 Agent 对话"""

    # memory 用 Depends() 声明而非普通默认值：路由以 Depends() 无参注入本类时，
    # FastAPI 会把 __init__ 签名当子依赖解析，Optional[...] 不是合法的字段类型
    def __init__(self, memory: AgentMemoryService = Depends()):
        self.memory = memory

    # ---------- 会话与上下文 ----------

    async def resolve_session(
        self,
        user_id: str,
        session_id: Optional[str],
        requested_agent: str,
        message: str,
        attachment_names: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, Any], "agent_router.RouteDecision"]:
        """定位/新建会话并完成路由决策，返回 (会话, 路由结果)

        由路由层在返回 StreamingResponse **之前**调用：流一旦开始就无法再改 HTTP 状态码，
        会话不存在、assistant_type 非法这类错误必须在此处以标准信封 JSON 返回。

        路由决策（设计稿 5.1）：显式指定 → 上一轮 switch_agent 请求 → 会话粘滞 →
        规则打分 → LLM 兜底 → 默认 Agent；需要切换时先落盘 assistant_type 与
        agent_switches，再返回新会话对象。
        """
        try:
            requested = agent_router.validate_requested(requested_agent)
        except ValueError as exc:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message=str(exc), status_code=400
            ) from exc

        if session_id:
            session = await self.memory.get_session(session_id, user_id)
            if session is None:
                # 他人会话同样按 404 处理，不泄露其是否存在
                raise BusinessException(
                    code=ErrorCode.NOT_FOUND, message="会话不存在", status_code=404
                )
            session, pending_decision = await self._consume_pending_agent(
                session_id, session, requested
            )
            if pending_decision is not None:
                return session, pending_decision

            decision = await agent_router.decide_async(
                session, requested, message, attachment_names
            )
            if decision.agent != session.get("assistant_type"):
                await self.memory.update_session_agent(
                    session_id, decision.agent, decision.mode
                )
                logger.info(
                    f"会话 {session_id} 切换 Agent：{decision.switched_from} → {decision.agent}"
                    f"（{decision.mode}：{decision.reason}）"
                )
                session = {**session, "assistant_type": decision.agent}
            return session, decision

        decision = await agent_router.decide_async(
            None, requested, message, attachment_names
        )
        session = await self.memory.create_session(
            user_id, decision.agent, title=_derive_title(message)
        )
        logger.info(
            f"新会话 {session['id']} 路由到 {decision.agent}"
            f"（{decision.mode}：{decision.reason}）"
        )
        return session, decision

    async def _consume_pending_agent(
        self, session_id: str, session: Dict[str, Any], requested: str
    ) -> Tuple[Dict[str, Any], Optional["agent_router.RouteDecision"]]:
        """消费上一轮 switch_agent 留下的待切换信号（设计稿 5.5）

        auto 请求下按待切换 Agent 生效；用户显式指定时以显式值为准，丢弃信号。
        返回 (会话, 生效的决策或 None)；None 表示继续走常规路由。
        """
        pending = session.get("pending_agent") or {}
        target = str(pending.get("agent") or "").strip()
        if not target:
            return session, None

        current = session.get("assistant_type")
        cleaned = {key: value for key, value in session.items() if key != "pending_agent"}
        if requested == agent_router.AUTO and target != current and is_enabled_agent(target):
            if await self.memory.update_session_agent(
                session_id, target, "switch_agent 工具", clear_pending=True
            ):
                reason = str(pending.get("reason") or "").strip()
                logger.info(
                    f"会话 {session_id} 按上一轮 switch_agent 请求切换 Agent：{current} → {target}"
                    f"（{reason or '未说明原因'}）"
                )
                decision = agent_router.RouteDecision(
                    target,
                    agent_router.MODE_TOOL,
                    "上一轮 switch_agent 请求" + (f"：{reason}" if reason else ""),
                    switched_from=current,
                )
                return {**cleaned, "assistant_type": target}, decision

        await self.memory.clear_pending_agent(session_id)
        return cleaned, None

    async def _compose_messages(
        self,
        user_id: str,
        assistant_type: str,
        session_id: str,
        workspace_names: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """组装送给模型的消息列表：system prompt（含长期记忆）+ 裁剪后的历史

        历史此时已包含本轮的用户消息（stream_turn 先落盘再组装），因此不必额外拼接。
        附件只对最近一条 user 消息展开（图片转 base64 content part、文本/Excel 抽全文），
        更早轮次仅留 [图片: xx] 占位——本地量化模型上下文有限，历史图片不重发。
        workspace_names 透传给附件展开，为 run_python 注明工作区文件名。
        """
        profile = get_profile(assistant_type)
        system_prompt = SYSTEM_PROMPTS.get(profile.prompt_key) or SYSTEM_PROMPTS["office"]

        if settings.AGENT_MEMORY_ENABLED:
            memory_block = await self.memory.render_memory_block(user_id)
            if memory_block:
                system_prompt += MEMORY_BLOCK_TEMPLATE.format(items=memory_block)

        # 技能清单（渐进式披露）：正文由模型经 read_skill 工具按需获取，这里只注入名称+描述；
        # 无技能时 render_manifest 返回空串，不改变原 prompt
        if settings.AGENT_SKILLS_ENABLED:
            system_prompt += skill_service.render_manifest(profile.skills_dir)

        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]

        history = await self.memory.load_history(session_id, settings.AGENT_HISTORY_TURNS)
        last_user_index = next(
            (
                index
                for index in range(len(history) - 1, -1, -1)
                if history[index].get("role") == "user"
            ),
            None,
        )

        # 附件展开：最近一条 user 消息全文/多模态，其余轮次占位；随后统一按纯文本裁剪
        current_images: List[Dict[str, Any]] = []
        for index, item in enumerate(history):
            attachments = item.pop("attachments", None) or []
            if not attachments:
                continue
            if index == last_user_index:
                item["content"] = _expand_attachments(
                    item.get("content") or "", attachments, current_images, workspace_names
                )
            else:
                item["content"] = (item.get("content") or "") + _attachment_placeholders(attachments)

        budget = (
            settings.AGENT_CONTEXT_MAX_TOKENS
            - settings.AGENT_CONTEXT_OUTPUT_RESERVE_TOKENS
            - message_tokens(messages[0])
        )
        kept: List[Dict[str, Any]] = history
        summary_text: Optional[str] = None
        if sum(message_tokens(item) for item in history) > budget:
            kept, summary_text = await self._compress_history(session_id, history)

        # 兜底裁剪：压缩失败/不可用或压缩后仍超预算时，从最旧往新丢，至少保留最新一条
        trimmed: List[Dict[str, Any]] = []
        for item in reversed(kept):
            cost = message_tokens(item)
            if trimmed and cost > budget:
                break
            budget -= cost
            trimmed.append(item)
        kept = list(reversed(trimmed))

        # 摘要只在「本轮真的压缩过」时注入：预算充足走全文时注入会与原文重复
        if summary_text:
            messages.append({
                "role": "system",
                "content": (
                    "以下是本会话早期对话的压缩摘要，与后面的原文消息共同构成上下文：\n"
                    f"{summary_text}"
                ),
            })

        expanded_item = history[last_user_index] if last_user_index is not None else None
        for item in kept:
            if item is expanded_item and current_images:
                content: Any = [{"type": "text", "text": item.get("content") or ""}, *current_images]
            else:
                content = item.get("content") or ""
            messages.append({"role": item.get("role", "user"), "content": content})
        return messages

    async def _compress_history(
        self, session_id: str, history: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """把超出预算的较早轮次压缩成摘要，返回 (保留的消息, 摘要文本)

        摘要与既有 context_summary 滚动合并后持久化（covered_ids 记账防重复压缩）。
        待压缩内容太少（不值得多等一次 LLM 调用）或压缩失败时，返回原历史 + None，
        由调用方走兜底裁剪。
        """
        keep = max(settings.AGENT_COMPRESSION_KEEP_RECENT, 1)
        split = len(history) - keep
        if split <= 0:
            return history, None
        dropped, recent = history[:split], history[split:]

        if sum(message_tokens(m) for m in dropped) < 200:
            return history, None

        summary_text = await self._summarize_dropped(session_id, dropped)
        if summary_text is None:
            return history, None

        logger.info(
            f"会话 {session_id} 历史压缩：{len(dropped)} 条消息 → 摘要 {len(summary_text)} 字，"
            f"原样保留最近 {len(recent)} 条"
        )
        return recent, summary_text

    async def _summarize_dropped(
        self, session_id: str, dropped: List[Dict[str, Any]]
    ) -> Optional[str]:
        """把被压缩的消息（连同上一次的旧摘要）交给模型压成新摘要并持久化

        mock 模式不请求中转站，改用确定性的本地拼接摘要，离线联调同样能走通压缩链路。
        任何异常都返回 None，调用方降级为兜底裁剪——压缩只是优化，绝不能阻断对话。
        """
        try:
            previous = await self.memory.load_context_summary(session_id)
            covered = list(previous.get("covered_ids") or []) if previous else []
            prev_text = previous.get("text", "") if previous else ""

            def _line(message: Dict[str, Any]) -> str:
                role = "用户" if message.get("role") == "user" else "助手"
                content = message.get("content") or ""
                if not isinstance(content, str):
                    content = " ".join(
                        str(part.get("text") or "")
                        for part in content
                        if isinstance(part, dict)
                    )
                return f"{role}：{content}"

            transcript = "\n\n".join(_line(m) for m in dropped)
            transcript = transcript[: settings.AGENT_COMPRESSION_SOURCE_MAX_CHARS]

            if settings.LLM_MOCK:
                summary_text = (
                    (prev_text + "\n" if prev_text else "")
                    + f"（离线压缩摘要）已归纳此前 {len(dropped)} 条消息：\n"
                    + "\n".join(line[:100] for line in transcript.splitlines() if line.strip())
                ).strip()
            else:
                prompt = CONTEXT_COMPRESS_PROMPT.format(
                    previous=(
                        f"已有的早期摘要（请与其后的新内容合并）：\n{prev_text}\n\n"
                        if prev_text
                        else ""
                    ),
                    transcript=transcript,
                )
                summary_text = (
                    await llm.complete(
                        [{"role": "user", "content": prompt}],
                        max_tokens=settings.AGENT_COMPRESSION_SUMMARY_MAX_TOKENS,
                    )
                ).strip()
            if not summary_text:
                return None

            await self.memory.save_context_summary(
                session_id,
                summary_text,
                covered + [m.get("id") for m in dropped if m.get("id")],
            )
            return summary_text
        except Exception as exc:
            logger.warning(f"会话 {session_id} 历史压缩失败，降级为截断: {exc}")
            return None

    # ---------- 一轮对话 ----------

    async def stream_turn(
        self,
        *,
        user_id: str,
        session: Dict[str, Any],
        message: str,
        attachment_ids: Optional[List[str]] = None,
        route: Optional[Dict[str, Any]] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """流式执行一轮对话，依次产出 session / delta / tool / done 事件

        :param session: 由 resolve_session 返回的会话对象（已校验归属）
        :param attachment_ids: 本轮附件 ID 列表（已经过上传端点），非法或非本人的会被过滤
        :param route: 路由决策（session 事件的 agent/route 字段，只增不改）
        :raises llm.LLMUpstreamError: 上游不可用。此时流已开始，由路由层转成 error 事件
        """
        current_session_id = session["id"]
        # 以落盘的 assistant_type 为准，避免前端传错导致人格串味
        active_type = session.get("assistant_type") or "office"
        profile = get_profile(active_type)

        session_event: Dict[str, Any] = {
            "type": "session",
            "session_id": current_session_id,
            "assistant_type": active_type,
            "agent": {"id": profile.id, "display_name": profile.display_name},
            "title": session.get("title", ""),
        }
        if route:
            session_event["route"] = route
        yield session_event

        attachment_metas = (
            attachment_service.resolve_owned(user_id, attachment_ids)
            if attachment_ids
            else []
        )
        await self.memory.append_message(
            current_session_id, "user", message, attachments=attachment_metas or None
        )
        # 记忆 V2：用户发言原文追加进 history.jsonl（V2 关闭时内部自动跳过）
        await self.memory.append_history(user_id, "user", message)

        # 工具定义与执行统一走 registry（定义仍以 OpenAI wire 格式交给上游）；
        # 未注册任何工具时 definitions() 为空，run_turn 退化为单轮直答
        registry = build_registry(
            profile,
            session_id=current_session_id,
            memory=self.memory,
            user_id=user_id,
        )
        use_code_exec = registry.has_tool(RUN_PYTHON_TOOL_NAME)

        # 代码执行启用时建一次性工作区，把本轮非图片附件复制进去供 run_python 读取；
        # snapshot 是执行前的文件快照，结束时对比它收集产物
        workspace: Optional[Any] = None
        workspace_names: Dict[str, str] = {}
        workspace_snapshot: Dict[str, Tuple[int, int]] = {}
        if use_code_exec:
            workspace, copied, workspace_snapshot = code_exec_service.prepare_workspace(
                current_session_id, attachment_metas
            )
            workspace_names = {item["id"]: item["workspace_name"] for item in copied}

        try:
            messages = await self._compose_messages(
                user_id, active_type, current_session_id, workspace_names
            )

            # 工具循环委托给 agent_runner.run_turn（行为逐行等价的拆分）：
            # 它只负责 LLM 请求与工具交换，产出 delta / tool / notice / error 事件，
            # 会话定位、上下文组装、产物收集与记忆落盘仍在本层；
            # 正文、最后一轮的上游元数据与上下文占用经 TurnResult 就地带回。
            result = TurnResult()
            used_tools = False
            async for event in run_turn(
                assistant_type=active_type,
                messages=messages,
                registry=registry,
                workspace=workspace,
                result=result,
                temperature=profile.temperature,
                max_tokens=profile.max_tokens,
                max_tool_rounds=profile.max_tool_rounds,
            ):
                if event.get("type") == "tool":
                    used_tools = True
                yield event
            content = result.content

            # 本轮结束后的上下文占用：runner 内已按「上游 usage 优先、本地估算兜底」算好，
            # 这里组装成前端进度条的结构并持久化，供详情接口与下一轮预算参考
            context_usage = {
                "used_tokens": result.used_tokens,
                "max_tokens": settings.AGENT_CONTEXT_MAX_TOKENS,
                "percent": round(
                    result.used_tokens / max(settings.AGENT_CONTEXT_MAX_TOKENS, 1) * 100, 1
                ),
            }
            await self.memory.save_usage(current_session_id, context_usage)

            # 收集工作区产物并持久化为聊天附件，挂到 assistant 消息返还用户
            artifact_metas: List[Dict[str, Any]] = []
            if use_code_exec and workspace is not None:
                for artifact in code_exec_service.collect_artifacts(workspace, workspace_snapshot):
                    try:
                        artifact_metas.append(
                            attachment_service.persist_artifact(
                                user_id, artifact["path"], artifact["filename"]
                            )
                        )
                    except Exception as exc:
                        logger.warning(f"产物 {artifact['filename']} 持久化失败，已跳过: {exc}")
                if artifact_metas:
                    logger.info(
                        f"会话 {current_session_id} 本轮产出 {len(artifact_metas)} 个产物附件: "
                        + ", ".join(item["filename"] for item in artifact_metas)
                    )

            saved = await self.memory.append_message(
                current_session_id, "assistant", content, attachments=artifact_metas or None
            )
            # 记忆 V2：助手回复原文追加进 history.jsonl，供后台 curator 整理
            await self.memory.append_history(user_id, "assistant", content)

            # 任务通知：工具型请求或产出文件时写一条站内消息，用户离开页面也能收到提醒。
            # 后台执行不拖慢 done 事件，写库失败只记日志，绝不影响本轮回复
            notified = settings.AGENT_NOTIFY_ENABLED and bool(used_tools or artifact_metas)
            if notified:
                _spawn(asyncio.create_task(self._notify_turn(
                    user_id=user_id,
                    profile=profile,
                    session=session,
                    user_message=message,
                    reply=content,
                    artifacts=artifact_metas,
                )))

            yield {
                "type": "done",
                "session_id": current_session_id,
                "message_id": (saved or {}).get("id"),
                "content": content,
                "attachments": artifact_metas,
                "context_usage": context_usage,
                "node_id": result.meta.get("node_id"),
                "queue_wait_ms": result.meta.get("queue_wait_ms"),
                # 已调度站内通知，前端稍后刷新未读数即可及时弹出提示
                "notified": notified,
            }

            if content.strip():
                self._schedule_extraction(user_id, active_type, message, content)
        finally:
            # 工作区是一次性目录，产物已持久化；异常路径同样清理，避免磁盘残留
            code_exec_service.cleanup_workspace(workspace)

    # ---------- 站内任务通知 ----------

    async def _notify_turn(
        self,
        *,
        user_id: str,
        profile: Any,
        session: Dict[str, Any],
        user_message: str,
        reply: str,
        artifacts: List[Dict[str, Any]],
    ) -> None:
        """把一轮任务完成写入消息中心；失败仅记日志，不影响对话结果"""
        request_text = " ".join(user_message.split())[:200]
        reply_text = " ".join(reply.split())[:500]
        notified = artifacts[: max(settings.AGENT_NOTIFY_MAX_ATTACHMENTS, 0)]
        file_names = [str(item.get("filename") or "未命名文件") for item in notified]

        lines = [f"「{profile.display_name}」已完成本轮任务。"]
        session_title = str(session.get("title") or "").strip()
        if session_title:
            lines.append(f"会话：{session_title}")
        if request_text:
            lines.append(f"请求：{request_text}")
        if reply_text:
            lines.append(f"结果摘要：{reply_text}")
        if artifacts:
            shown = "、".join(file_names) if file_names else "多个文件"
            rest = len(artifacts) - len(notified)
            suffix = f" 等 {len(artifacts)} 个" if rest > 0 else ""
            lines.append(f"生成文件：{shown}{suffix}")

        title = (
            f"AI 任务完成：生成 {len(artifacts)} 个文件"
            if artifacts
            else "AI 任务完成"
        )
        try:
            async with AsyncSession(engine) as db:
                await MessageService(db).system_to_user(
                    user_id=user_id,
                    title=title,
                    content="\n".join(lines),
                    msg_type="agent",
                    # 前端据 ref_type 跳回对应 Agent 的会话（agent_office / agent_coding）
                    ref_type=f"agent_{profile.id}",
                    ref_id=session.get("id"),
                    attachments=notified,
                )
        except Exception as exc:
            logger.warning(
                f"会话 {session.get('id')} 任务通知写入失败（不影响对话）: "
                f"{type(exc).__name__}: {exc}"
            )
        else:
            logger.info(
                f"会话 {session.get('id')} 已写入任务完成通知，"
                f"附件 {len(notified)}/{len(artifacts)} 个"
            )

    # ---------- 长期记忆抽取 ----------

    def _schedule_extraction(
        self, user_id: str, assistant_type: str, user_message: str, assistant_reply: str
    ) -> None:
        """起后台任务抽取长期记忆。不阻塞用户可见的回复。

        记忆 V2 开启时改由后台 curator 定时整理 history.jsonl，不再每轮抽取。
        """
        if not settings.AGENT_MEMORY_ENABLED or settings.AGENT_MEMORY_V2:
            return
        task = asyncio.create_task(
            self._extract_memory(user_id, assistant_type, user_message, assistant_reply)
        )
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)

    async def _extract_memory(
        self, user_id: str, assistant_type: str, user_message: str, assistant_reply: str
    ) -> None:
        """抽取并合并长期记忆。全程吞异常——用户已经拿到回复，这里失败不该有任何可见影响。"""
        try:
            existing = await self.memory.render_memory_block(user_id)
            conversation = (
                f"用户：{user_message}\n\n"
                f"{assistant_type} 助手：{assistant_reply[:_EXTRACT_REPLY_MAX_CHARS]}"
            )
            prompt = MEMORY_EXTRACT_PROMPT.format(
                existing=existing or "（暂无）", conversation=conversation
            )
            raw = await llm.complete(
                [{"role": "user", "content": prompt}], max_tokens=800
            )
            candidates = _sanitize_memory_items(_parse_candidates(raw))
            if not candidates:
                logger.debug(f"用户 {user_id} 本轮无值得长期记住的内容")
                return
            await self.memory.upsert_memories(user_id, candidates)
            logger.info(f"用户 {user_id} 更新长期记忆 {len(candidates)} 条")
        except Exception as exc:
            logger.warning(f"用户 {user_id} 长期记忆抽取失败（不影响本轮回复）: {exc}")


# ---------- 后台维护（autocompact） ----------

# 正在后台压缩的会话 ID 集合：防止同一会话被连续两轮扫描重复压缩；
# 压缩不持有会话锁跑 LLM 调用（asyncio.Lock 不可重入），并发安全由
# _archiving 集合 + save_context_summary 内部的短锁保证
_archiving: set[str] = set()

# 单次扫描最多压缩的会话数：积压多个会话时分摊到多个周期，避免挤占 LLM 并发
_AUTOCOMPACT_MAX_PER_SCAN = 3

# 已提前压缩会话的签名（session_id → (updated_at, 消息条数)）：
# _compress_history 只持久化摘要、不裁剪消息列表（组装时按 covered_ids 跳过），
# 不加此守卫的话同一空闲会话每轮扫描都会重复触发一次 LLM 压缩。
# 进程内存活即可：重启后最多多压缩一次，属幂等的滚动合并。
_autocompacted: Dict[str, Tuple[int, int]] = {}


def _scan_sessions_snapshot(memory: AgentMemoryService) -> List[Dict[str, Any]]:
    """线程池里跑的会话快照扫描（同步文件 IO 不进事件循环）"""
    return list(memory.iter_sessions())


async def autocompact_idle_sessions(service: "AgentService") -> int:
    """扫描「空闲超阈值且完整历史超上下文预算」的会话，提前压缩并持久化摘要

    复用运行时的 _compress_history：摘要与 covered_ids 的持久化格式与首轮
    请求触发压缩完全一致，用户回来组装上下文时直接命中摘要，无需再等一次 LLM。
    返回本轮实际压缩的会话数。
    """
    if not settings.AGENT_AUTOCOMPACT_ENABLED:
        return 0
    budget = settings.AGENT_CONTEXT_MAX_TOKENS - settings.AGENT_CONTEXT_OUTPUT_RESERVE_TOKENS
    idle_ms = settings.AGENT_AUTOCOMPACT_IDLE_MINUTES * 60 * 1000
    now = int(time.time() * 1000)
    processed = 0

    sessions = await asyncio.to_thread(_scan_sessions_snapshot, service.memory)
    for session in sessions:
        if processed >= _AUTOCOMPACT_MAX_PER_SCAN:
            break
        session_id = session.get("id") or ""
        if not session_id or session_id in _archiving:
            continue
        # 只压缩空闲会话：用户可能正在对话，此时压缩纯属抢跑
        if now - int(session.get("updated_at") or 0) < idle_ms:
            continue
        history = await service.memory.load_history(session_id, limit=10 ** 9)
        if not history or sum(message_tokens(m) for m in history) <= budget:
            continue
        # 与上轮压缩时相比 updated_at 与条数都没变，说明期间无新消息，跳过
        sig = (int(session.get("updated_at") or 0), len(history))
        if _autocompacted.get(session_id) == sig:
            continue

        _archiving.add(session_id)
        try:
            # 快照与压缩之间用户可能刚好回来：再核一次 updated_at，变了就放弃本轮
            if await service.memory.get_updated_at(session_id) != session.get("updated_at"):
                continue
            kept, summary_text = await service._compress_history(session_id, history)
            if summary_text:
                logger.info(
                    f"autocompact 已提前压缩会话 {session_id} 的历史"
                    f"（保留 {len(kept)} 条原样消息）"
                )
                _autocompacted[session_id] = sig
                processed += 1
        finally:
            _archiving.discard(session_id)
    return processed


async def _autocompact_loop(service: "AgentService") -> None:
    """后台 autocompact 循环：定时扫描空闲会话并提前压缩超预算历史"""
    await asyncio.sleep(30)  # 启动缓冲，避开应用启动期
    logger.info(
        f"autocompact 已启动，扫描周期 {settings.AGENT_AUTOCOMPACT_SCAN_SECONDS} 秒，"
        f"空闲阈值 {settings.AGENT_AUTOCOMPACT_IDLE_MINUTES} 分钟"
    )
    while True:
        try:
            count = await autocompact_idle_sessions(service)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"autocompact 扫描失败（下周期重试）: {exc}")
        else:
            if count:
                logger.info(f"autocompact 本轮已提前压缩 {count} 个会话的历史")
        await asyncio.sleep(settings.AGENT_AUTOCOMPACT_SCAN_SECONDS)


def _spawn(task: asyncio.Task) -> None:
    """注册后台任务，应用关闭时由 cancel_background_tasks 统一取消"""
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def start_maintenance_tasks(memory: AgentMemoryService) -> None:
    """启动 Agent 后台维护任务：记忆 curator（V2）与 autocompact

    由 main.py 在 startup 事件里调用一次。
    """
    if settings.AGENT_MEMORY_ENABLED and settings.AGENT_MEMORY_V2:
        _spawn(asyncio.create_task(memory_curator_loop(memory)))
    if settings.AGENT_AUTOCOMPACT_ENABLED:
        service = AgentService(memory=memory)
        _spawn(asyncio.create_task(_autocompact_loop(service)))
