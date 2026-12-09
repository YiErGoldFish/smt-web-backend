"""
Agent 统一入口规则路由
======================
对齐 docs/agent_profile_routing_design.md 第 5 节：显式指定 → 会话粘滞 → 规则打分 →
LLM 兜底 → 默认 Agent。本模块只做决策，不碰会话存储。

规则优先于 LLM：本地小模型路由误判率高且多一次调用，关键词/代码块/附件类型
命中即返回；同分或领先不足 1 分视为歧义，交给 LLM 兜底或默认 Agent，绝不硬猜。
LLM 兜底仅在首轮生效（AGENT_ROUTING_MODE=hybrid/llm），mock 模式下跳过；
任何异常、超时或解析失败都回落默认 Agent，不重试、不阻断对话。

规则表集中在下方常量区，按线上问句迭代即可，不改调用方。
"""
import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

from app.core import llm
from app.core.config import settings
from app.core.logging import logger
from app.services.agent_profiles import is_enabled_agent, list_profiles

AUTO = "auto"

MODE_EXPLICIT = "explicit"
MODE_STICKY = "sticky"
MODE_RULE = "rule"
MODE_LLM = "llm"
MODE_TOOL = "tool"      # switch_agent 工具请求的切换，下一轮生效
MODE_DEFAULT = "default"

_ROUTING_MODES = ("rules", "hybrid", "llm")
_LLM_PROMPT_MESSAGE_MAX_CHARS = 2000

# 路由阈值：胜者至少 2 分且领先第二名 1 分才判定，避免「提一句 SQL」就切走
_MIN_SCORE = 2
_MIN_LEAD = 1

_CODE_FENCE = "```"

_CODING_WORDS = (
    "报错", "异常", "堆栈", "traceback", "bug", "修复", "重构", "单元测试",
    "pytest", "函数", "接口签名", "sql", "索引", "慢查询", "git", "commit", "merge",
)
_OFFICE_WORDS = (
    "邮件", "发送", "通知", "周报", "月报", "会议纪要", "请假", "排班",
    "日程", "流程", "公文",
)
_DOC_WORDS = ("ppt", "幻灯片", "word", "excel", "表格", "pdf", "汇报材料", "提案")

_CODING_EXTS = (".py", ".ts", ".js", ".java", ".sql", ".go")
_OFFICE_EXTS = (".pptx", ".xlsx", ".docx", ".pdf")

_WORD_RE = re.compile(r"[a-z]+")


@dataclass(frozen=True)
class RouteDecision:
    """一次路由决策；mode 对应 SSE session.route.mode"""

    agent: str
    mode: str
    reason: str
    switched_from: Optional[str] = None

    def as_event(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"mode": self.mode, "reason": self.reason}
        if self.switched_from:
            data["switched_from"] = self.switched_from
        return data


def _enabled_ids() -> Tuple[str, ...]:
    return tuple(profile.id for profile in list_profiles())


def _add(scores: Dict[str, int], reasons: Dict[str, list], agent: str, points: int, reason: str) -> None:
    if agent not in scores:
        return
    scores[agent] += points
    reasons[agent].append(reason)


def _keyword_hits(text: str, words: Sequence[str]) -> list:
    """英文按词边界匹配（避免 merge 命中 emergency），中文按子串匹配"""
    lowered = text.lower()
    hits = []
    for word in words:
        if word.isascii():
            if re.search(rf"\b{re.escape(word)}\b", lowered):
                hits.append(word)
        elif word in lowered:
            hits.append(word)
    return hits


def _attachment_exts(names: Optional[Iterable[str]]) -> list:
    exts = []
    for name in names or ():
        text = str(name or "").strip().lower()
        if "." in text:
            exts.append("." + text.rsplit(".", 1)[-1])
    return exts


def rule_scores(message: str, attachment_names: Optional[Iterable[str]] = None) -> Tuple[Dict[str, int], Dict[str, list]]:
    """按规则表给每个已启用 Agent 打分

    :returns: (agent_id → 分数, agent_id → 命中原因列表)
    """
    text = message or ""
    scores = {agent_id: 0 for agent_id in _enabled_ids()}
    reasons: Dict[str, list] = {agent_id: [] for agent_id in scores}

    if _CODE_FENCE in text:
        _add(scores, reasons, "coding", 2, "代码块")

    coding_hits = _keyword_hits(text, _CODING_WORDS)
    if coding_hits:
        _add(scores, reasons, "coding", min(len(coding_hits), 3), "编码/报错词：" + "、".join(coding_hits[:3]))

    office_hits = _keyword_hits(text, _OFFICE_WORDS)
    if office_hits:
        _add(scores, reasons, "office", min(len(office_hits), 3), "办公事务词：" + "、".join(office_hits[:3]))

    doc_hits = _keyword_hits(text, _DOC_WORDS)
    if doc_hits:
        _add(scores, reasons, "office", min(len(doc_hits), 2), "文档生成词：" + "、".join(doc_hits[:2]))

    exts = _attachment_exts(attachment_names)
    coding_ext = next((ext for ext in exts if ext in _CODING_EXTS), None)
    if coding_ext:
        _add(scores, reasons, "coding", 2, f"附件类型 {coding_ext}")
    office_ext = next((ext for ext in exts if ext in _OFFICE_EXTS), None)
    if office_ext:
        _add(scores, reasons, "office", 2, f"附件类型 {office_ext}")

    return scores, reasons


def _ranked(scores: Dict[str, int], exclude: Optional[str] = None) -> list:
    return sorted(
        ((agent, score) for agent, score in scores.items() if agent != exclude),
        key=lambda item: item[1],
        reverse=True,
    )


def _describe(agent: str, reasons: Dict[str, list]) -> str:
    return "命中 " + "、".join(reasons.get(agent) or []) if reasons.get(agent) else "规则命中"


def default_agent() -> str:
    """兜底 Agent：配置值不可用时退回注册表第一个已启用 Agent"""
    configured = settings.AGENT_ROUTING_DEFAULT_AGENT
    if is_enabled_agent(configured):
        return configured
    fallback = next(iter(_enabled_ids()), "office")
    logger.warning(f"AGENT_ROUTING_DEFAULT_AGENT={configured!r} 不可用，改用 {fallback}")
    return fallback


def validate_requested(agent_id: str) -> str:
    """校验请求里的 assistant_type：auto 或注册表内已启用的 id，否则 ValueError"""
    value = (agent_id or "").strip()
    if value == AUTO or is_enabled_agent(value):
        return value
    raise ValueError(f"assistant_type 非法：{agent_id!r}，可选 auto 或 {', '.join(_enabled_ids())}")


def _rule_decision(message: str, attachment_names: Optional[Iterable[str]]) -> RouteDecision:
    """无会话时的规则路由；歧义/无信号回落默认 Agent"""
    scores, reasons = rule_scores(message, attachment_names)
    ranked = _ranked(scores)
    if not ranked:
        return RouteDecision(default_agent(), MODE_DEFAULT, "没有可用 Agent")
    best, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0
    if best_score >= _MIN_SCORE and best_score - second_score >= _MIN_LEAD:
        return RouteDecision(best, MODE_RULE, _describe(best, reasons))
    return RouteDecision(default_agent(), MODE_DEFAULT, "无路由信号，使用默认 Agent")


def decide(
    session: Optional[Dict[str, Any]],
    requested: str,
    message: str,
    attachment_names: Optional[Iterable[str]] = None,
) -> RouteDecision:
    """统一入口决策（优先级与伪代码见设计稿 5.1 / 13.1）

    :param session: 已有会话（含 assistant_type）；None 表示新会话
    :param requested: "auto" 或已校验的具体 Agent id
    """
    current = (session or {}).get("assistant_type")

    if session is None:
        if requested != AUTO:
            return RouteDecision(requested, MODE_EXPLICIT, "用户显式指定")
        if not settings.AGENT_ROUTING_ENABLED:
            return RouteDecision(default_agent(), MODE_DEFAULT, "路由未启用，使用默认 Agent")
        return _rule_decision(message, attachment_names)

    if requested != AUTO:
        if requested == current:
            return RouteDecision(current, MODE_EXPLICIT, "用户显式指定")
        return RouteDecision(requested, MODE_EXPLICIT, "用户显式切换", switched_from=current)

    if not settings.AGENT_ROUTING_ENABLED:
        return RouteDecision(current, MODE_STICKY, "沿用当前 Agent")

    scores, reasons = rule_scores(message, attachment_names)

    if settings.AGENT_STICKY_SESSION:
        if scores.get(current, 0) == 0:
            ranked = _ranked(scores, exclude=current)
            if ranked and ranked[0][1] >= _MIN_SCORE:
                target = ranked[0][0]
                return RouteDecision(
                    target, MODE_RULE, "当前 Agent 无信号；" + _describe(target, reasons),
                    switched_from=current,
                )
        return RouteDecision(current, MODE_STICKY, "沿用当前 Agent")

    # 非粘滞：每轮按规则重判，仍要求达到阈值与领先分
    best, best_score = _ranked(scores)[0] if scores else (current, 0)
    second_score = next((score for agent, score in _ranked(scores) if agent != best), 0)
    if best != current and best_score >= _MIN_SCORE and best_score - second_score >= _MIN_LEAD:
        return RouteDecision(best, MODE_RULE, _describe(best, reasons), switched_from=current)
    return RouteDecision(current, MODE_STICKY, "沿用当前 Agent")


# ---------- LLM 兜底（设计稿 5.4） ----------

def routing_mode() -> str:
    """规范化路由模式：非法值按 rules 处理（配置错误不阻断对话）"""
    mode = (settings.AGENT_ROUTING_MODE or "rules").strip().lower()
    return mode if mode in _ROUTING_MODES else "rules"


def _llm_prompt(message: str, attachment_names: Optional[Iterable[str]] = None) -> str:
    """固定模板 + 注册表中已启用的 Agent 清单"""
    lines = [f"- {profile.id}：{profile.description}" for profile in list_profiles()]
    prompt = (
        "你是任务路由器。根据用户消息选择最合适的助手，只输出 JSON。\n"
        "可选助手：\n" + "\n".join(lines) + "\n"
        '输出格式：{"agent":"<助手id>","confidence":0.0-1.0}\n'
        "用户消息：" + (message or "")[:_LLM_PROMPT_MESSAGE_MAX_CHARS]
    )
    files = ", ".join(str(name) for name in attachment_names or () if str(name).strip())
    if files:
        prompt += "\n附件文件名：" + files[:500]
    return prompt


def _parse_llm_reply(raw: str) -> Optional[Tuple[str, float]]:
    """取回复中首个 {...}，返回 (agent, confidence)；解析失败返回 None"""
    match = re.search(r"\{[^{}]*\}", raw or "", re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    agent = str(data.get("agent") or "").strip()
    try:
        confidence = float(data.get("confidence", 0))
    except (TypeError, ValueError):
        return None
    return (agent, confidence) if agent else None


async def _llm_decide(
    message: str,
    attachment_names: Optional[Iterable[str]],
    current: Optional[str],
) -> Optional[RouteDecision]:
    """一次短请求判定；失败/低置信度/非法 Agent 返回 None，由调用方回落默认"""
    timeout = max(float(settings.AGENT_ROUTING_LLM_TIMEOUT_SECONDS), 0.1)
    try:
        raw = await asyncio.wait_for(
            llm.complete(
                [{"role": "user", "content": _llm_prompt(message, attachment_names)}],
                max_tokens=settings.AGENT_ROUTING_LLM_MAX_TOKENS,
                temperature=0.0,
                timeout=timeout,
            ),
            timeout=timeout,
        )
    except Exception as exc:
        logger.warning(f"LLM 路由失败（{timeout:.0f}s 内未得到有效结果），回落默认 Agent: {exc}")
        return None

    parsed = _parse_llm_reply(raw)
    if parsed is None:
        logger.warning(f"LLM 路由输出无法解析: {(raw or '')[:120]}")
        return None
    agent, confidence = parsed
    if not is_enabled_agent(agent):
        logger.warning(f"LLM 路由返回未知 Agent {agent!r}，回落默认 Agent")
        return None
    if confidence < settings.AGENT_ROUTING_MIN_CONFIDENCE:
        logger.info(
            f"LLM 路由置信度 {confidence:.2f} 低于阈值 "
            f"{settings.AGENT_ROUTING_MIN_CONFIDENCE:.2f}，使用默认 Agent"
        )
        return None
    logger.info(f"LLM 路由判定 {agent}（confidence={confidence:.2f}）")
    return RouteDecision(
        agent,
        MODE_LLM,
        f"LLM 判定 confidence={confidence:.2f}",
        switched_from=current if current and current != agent else None,
    )


async def decide_async(
    session: Optional[Dict[str, Any]],
    requested: str,
    message: str,
    attachment_names: Optional[Iterable[str]] = None,
) -> RouteDecision:
    """带 LLM 兜底的统一入口决策（路由层调用；同步 decide 保留给纯规则场景）

    LLM 仅在首轮（新会话或尚无消息的空会话）且规则不达标时参与：
    - rules：不调用 LLM；
    - hybrid：规则不达标才兜底；
    - llm：首轮直接询问 LLM（规则结果仅作调用失败时的参考，不直接采用）。
    mock 模式直接返回规则结果，保证离线联调确定性。
    """
    decision = decide(session, requested, message, attachment_names)
    if requested != AUTO or not settings.AGENT_ROUTING_ENABLED:
        return decision

    current = (session or {}).get("assistant_type")
    if session is not None and (session.get("messages") or []):
        return decision
    if session is not None:
        # 空会话（前端先 POST /sessions 再发首条消息）按首轮处理：
        # 忽略粘滞、按规则重判，使 LLM 兜底与新建会话链路一致
        decision = decide(None, requested, message, attachment_names)
        if decision.agent != current:
            decision = RouteDecision(
                decision.agent, decision.mode, decision.reason, switched_from=current
            )

    mode = routing_mode()
    if mode == "rules" or settings.LLM_MOCK:
        return decision
    if mode == "hybrid" and decision.mode != MODE_DEFAULT:
        return decision

    llm_decision = await _llm_decide(message, attachment_names, current)
    if llm_decision is None:
        return RouteDecision(default_agent(), MODE_DEFAULT, "LLM 路由未给出有效结果，使用默认 Agent")
    return llm_decision
