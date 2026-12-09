"""
Agent 邮件工具
==============
把公司统一邮件接口（app.core.mail）包装成办公 Agent 的 send_mail 工具：
用户在对话里明确要求发送邮件时，模型经本工具真实发信，而不是只输出一段
「邮件内容」让用户自己复制。

安全立场：收件人域名白名单（AGENT_MAIL_ALLOWED_DOMAIN，默认 example.com），
防止对话上下文被诱导后向公司外地址发信；发送行为经公司邮件接口留有日志。
工具参数校验失败一律返回中文文本给模型自纠（同 SkillError 惯例），不抛异常。
"""
import re
from typing import Any, Dict, List

from app.core.config import settings
from app.core.mail import send_mail

SEND_MAIL_TOOL_NAME = "send_mail"

# 参数上限：正文 2000 字是公司接口投递安全线（2026-09-04 探针实测：2000 字可达，
# 3000 字起开始静默不投递）；标题防模型失控输出超长文本
_TITLE_MAX_CHARS = 200
_CONTENT_MAX_CHARS = 2000
_RECIPIENTS_MAX_COUNT = 20

# 收件人邮箱形态：本地部分 + @ + 域名，宽松校验（防注入/缺域名），真实可达性由邮件接口兜底
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

SEND_MAIL_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": SEND_MAIL_TOOL_NAME,
        "description": (
            "通过公司邮件接口真实发送一封邮件。"
            "只有当用户明确要求发送邮件（如「把这个发给xxx」「帮我发邮件通知」）时才调用本工具；"
            "用户只是让你起草或润色邮件内容时，直接在对话里输出文本，不要调用。"
            "调用前收件人、标题、正文三项必须已由用户明确给出或确认，缺哪项就先在对话里向用户询问，"
            "不要替用户编造收件人或擅自发送。"
            "正文支持 HTML（可用 br、p、table 等标签排版，也接受纯文本）。"
            "正文请用繁體中文書寫（公司邮件系统为繁体环境，简体会被服务端自动转换且偶发乱码）。"
            "正文请控制在 2000 字以内，公司接口限长，超长邮件会静默不投递；"
            "正文/标题避免使用半角单引号（接口缺陷会吞信，系统会自动替换为弯引号）。"
            "收件人仅限公司邮箱，必须使用全域名 @example.com（短域名 @example 不会投递），多个用英文逗号分隔。"
            "发送成功后把结果（收件人、标题）简短告知用户；发送失败时把失败原因转告用户并给出建议，"
            "不要重复尝试超过两次。"
            "不要用于群发、骚扰或发送与用户请求无关的内容。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "邮件标题，简短明确",
                },
                "content": {
                    "type": "string",
                    "description": "邮件正文，支持 HTML 或纯文本",
                },
                "recipients": {
                    "type": "string",
                    "description": "收件人邮箱，必须为 @example.com 全域名，多个用英文逗号分隔，如 user1@example.com,user2@example.com",
                },
            },
            "required": ["title", "content", "recipients"],
        },
    },
}


def _validate_recipients(raw: str) -> tuple[List[str], str]:
    """解析并校验收件人列表，返回 (合法邮箱列表, 错误信息)

    错误信息非空表示校验失败（此时列表为空）。
    """
    candidates = [item.strip() for item in re.split(r"[,，;；]", raw or "") if item.strip()]
    if not candidates:
        return [], "recipients 不能为空，请向用户确认收件人邮箱。"
    if len(candidates) > _RECIPIENTS_MAX_COUNT:
        return [], f"收件人过多（{len(candidates)} 个），上限 {_RECIPIENTS_MAX_COUNT} 个。"

    allowed_domain = settings.AGENT_MAIL_ALLOWED_DOMAIN.lower()
    valid: List[str] = []
    for email in candidates:
        lowered = email.lower()
        if not _EMAIL_RE.fullmatch(lowered):
            return [], f"收件人邮箱格式不正确：{email}。请向用户确认后重试。"
        if not lowered.endswith("@" + allowed_domain):
            return [], (
                f"收件人 {email} 不在公司邮箱白名单内，"
                f"只允许 @{allowed_domain} 域名，不要尝试向外部地址发送。"
            )
        valid.append(lowered)
    return valid, ""


async def execute_send_mail(args: Dict[str, Any]) -> str:
    """send_mail 工具执行入口，返回回填给模型的 tool 结果文本

    参数来自模型的 JSON arguments。校验失败返回可自纠的中文提示；
    真实发送交给 app.core.mail.send_mail，其内部已记录成功/失败日志。
    """
    title = str(args.get("title") or "").strip()
    content = str(args.get("content") or "").strip()
    raw_recipients = str(args.get("recipients") or "")

    if not title:
        return "title 不能为空，请向用户确认邮件标题后重试。"
    if not content:
        return "content 不能为空，请向用户确认邮件正文后重试。"
    if len(title) > _TITLE_MAX_CHARS:
        return f"title 过长（{len(title)} 字符），上限 {_TITLE_MAX_CHARS}，请精简后重试。"
    if len(content) > _CONTENT_MAX_CHARS:
        return f"content 过长（{len(content)} 字符），公司邮件接口投递上限约 2000 字，请精简正文后重试。"

    recipients, error = _validate_recipients(raw_recipients)
    if error:
        return error

    ok = await send_mail(title=title, content=content, recipients=",".join(recipients))
    if ok:
        return f"邮件已发送成功：标题「{title}」，收件人 {', '.join(recipients)}。请把发送结果告知用户。"
    return "邮件发送失败（邮件接口超时或返回异常）。请把失败情况告知用户，建议其稍后重试或改用邮箱客户端发送，不要连续重试超过两次。"
