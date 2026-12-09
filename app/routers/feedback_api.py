"""
反馈资源路由（/api/v1/feedback）
================================
前端"关于"页面的需求反馈与 Bug 报告功能。
改造后：反馈落库 + 扇出管理员消息中心 + 邮件短通知
"""
from fastapi import APIRouter, Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.response import success
from app.core.auth import get_current_user
from app.core.logging import logger
from app.core.mail import send_mail
from app.core.config import settings
from app.dependencies.db import get_db
from app.schemas.message import FeedbackSubmitRequest
from app.services.message_service import MessageService

feedback_api = APIRouter(
    prefix="/api/v1/feedback",
    tags=["Feedback"],
)


@feedback_api.post("")
async def submit_feedback(
    req: FeedbackSubmitRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    提交反馈（功能需求 / Bug 报告 / 其他建议）
    - 需要登录，反馈人信息从 Token 提取
    - 反馈落库 + 扇出管理员消息中心 + 邮件短通知
    """
    user_id = current_user.get("sub", "")
    username = current_user.get("username", "")

    # 创建反馈消息（扇出给所有管理员）
    message_service = MessageService(db)
    message_id = await message_service.create_feedback(
        user_id=user_id,
        username=username,
        feedback_type=req.type,
        title=req.title,
        content=req.content,
        attachment_ids=req.attachment_ids,
    )

    # 邮件短通知（best-effort，失败不阻断）
    recipients = settings.FEEDBACK_RECIPIENTS.strip()
    if recipients:
        type_labels = {"feature": "功能需求", "bug": "Bug報告", "other": "其他建議"}
        label = type_labels.get(req.type, "反饋")
        title = f"【{label}】{req.title}"
        attach_count = len(req.attachment_ids)
        attach_text = f"，附件 {attach_count} 個" if attach_count else ""
        content = (
            f"<p>收到新反饋：</p>"
            f"<p><b>{title}</b></p>"
            f"<p>提交人：{username}（{user_id}）{attach_text}</p>"
            f"<p>請登錄消息中心查看詳情並處理。</p>"
        )
        try:
            await send_mail(title=title, content=content, recipients=recipients)
            logger.info(f"反馈邮件通知发送成功 | 反馈人={username}({user_id}) | 标题={req.title}")
        except Exception as e:
            logger.warning(f"反馈邮件通知发送失败（不阻断）: {e}")

    logger.info(f"反馈提交成功 | 类型={req.type} | 反馈人={username}({user_id}) | 标题={req.title} | 消息ID={message_id}")
    return success(message="反馈已提交，管理员将在消息中心查看并处理")
