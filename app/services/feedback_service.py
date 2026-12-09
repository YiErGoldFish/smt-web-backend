"""
@Time : 2026/8/20
@Author : GoldFish
@File : feedback_service.py
@Description: 反馈服务层 — 前端"关于"页面的需求反馈与 Bug 报告，通过邮件发送给管理员
"""
from datetime import datetime

from app.core.logging import logger
from app.core.mail import send_mail
from app.core.config import settings
from app.schemas.feedback import FeedbackRequest
from app.schemas.exception import BusinessException, ErrorCode

# 反馈类型 → 邮件标题前缀
# 邮件文案统一繁體：公司邮件系统为繁体环境，服务端自动简转繁的转换表有 bug 会产生乱码（如 内→?）
_TYPE_LABEL = {
    "feature": "功能需求",
    "bug": "Bug 報告",
    "other": "其他建議",
}


class FeedbackService:
    """反馈服务（无状态，无需依赖注入数据库）"""

    async def send_feedback(self, req: FeedbackRequest, user_id: str, username: str) -> None:
        """
        将用户反馈通过公司邮件接口发送给管理员
        :param req: 反馈请求
        :param user_id: 反馈人工号（从 Token 提取）
        :param username: 反馈人姓名（从 Token 提取）
        :raises BusinessException: 收件人未配置或邮件发送失败
        """
        recipients = settings.FEEDBACK_RECIPIENTS.strip()
        if not recipients:
            logger.error("反馈邮件发送失败：FEEDBACK_RECIPIENTS 未配置")
            raise BusinessException(
                code=ErrorCode.SERVER_ERROR,
                message="反馈功能暂未开启，请联系管理员配置收件人",
                status_code=500,
            )

        label = _TYPE_LABEL[req.type]
        title = f"【{label}】{req.title}"

        # 构造 HTML 邮件正文
        feedback_time = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        content = (
            f"<h3>{label}</h3>"
            f"<p><b>標題：</b>{req.title}</p>"
            f"<p><b>內容：</b></p>"
            f"<p style=\"white-space: pre-wrap;\">{req.content}</p>"
            f"<hr/>"
            f"<p style=\"color: #888; font-size: 12px;\">"
            f"反饋人：{username}（{user_id}）<br/>"
            f"反饋時間：{feedback_time}"
            f"</p>"
        )

        ok = await send_mail(title=title, content=content, recipients=recipients)
        if not ok:
            raise BusinessException(
                code=ErrorCode.SERVER_ERROR,
                message="邮件发送失败，请稍后重试",
                status_code=500,
            )

        logger.info(f"反馈邮件发送成功 | 类型={label} | 反馈人={username}({user_id}) | 标题={req.title}")
