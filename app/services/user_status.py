"""
账户停用 / 启用
==============
状态复用 ICT_ADDUSER.USERGRANT 这一列（该表不加新列的取舍）：
停用写入 'disabled'，启用统一恢复为空串（非管理员）。
遗留角色值（'ICT'、'PE' 等）会在停用时被覆盖，因此原始值会记进日志，
需要还原时由程序员按日志在数据库改回。

停用不删任何业务数据，只是让对方进不来：登录被拒、刷新令牌不再续发、
已有刷新令牌当场作废，已签发的 Access Token 是无状态 JWT，最长还能用到自然过期。
"""
from datetime import datetime
from typing import List, Tuple

from fastapi import Depends
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.dependencies import get_db
from app.models.appstore_db import AppStoreInformation, AppStoreVersions
from app.models.check_db import (
    CheckDevice, CheckImage, CheckPlan, CheckRecord, CheckTask, CheckTemplate,
    CheckTemplateVersion,
)
from app.models.glass_db import GlassStorageData
from app.models.ict_db import ICTCalData
from app.models.knowledge_db import KnowledgeInformation
from app.models.message_db import Message
from app.models.refresh_token import RefreshToken
from app.models.sample_db import Sample
from app.models.user_db import User
from app.schemas.exception import BusinessException, ErrorCode
from app.schemas.user import RecordSummaryItem, RecordSummaryResponse
from app.services.user_service import DISABLED_GRANT_VALUE, is_admin_grant, is_disabled_grant

# 记录清单：(key, 展示名, 模型, 关联列)。都是"这个人留下过什么"，停用不会动它们
_RECORD_COLUMNS: Tuple = (
    ("check_device", "点检设备", CheckDevice, CheckDevice.created_by),
    ("check_template", "点检模板", CheckTemplate, CheckTemplate.created_by),
    ("check_version", "点检模板版本", CheckTemplateVersion, CheckTemplateVersion.published_by),
    ("check_plan", "点检计划", CheckPlan, CheckPlan.created_by),
    ("check_task", "点检任务（经手取消）", CheckTask, CheckTask.cancelled_by),
    ("check_record", "点检记录", CheckRecord, CheckRecord.submitted_by),
    ("check_image", "点检图片", CheckImage, CheckImage.uploaded_by),
    ("app", "应用商店上传的应用", AppStoreInformation, AppStoreInformation.USERID),
    ("app_version", "应用版本记录", AppStoreVersions, AppStoreVersions.USERID),
    ("knowledge", "知识库上传的文件", KnowledgeInformation, KnowledgeInformation.USERID),
    ("ict_cal", "ICT 校准标准值", ICTCalData, ICTCalData.ADDUSER),
    ("glass", "玻璃出入库经手记录", GlassStorageData, GlassStorageData.USERID),
    ("sample", "样品点检添加记录", Sample, Sample.SAMP_ADDER),
)


class UserStatusService:
    """管理员停用/启用账户，并给出这个人在系统里留下的记录规模"""

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    async def record_summary(self, user_id: str) -> RecordSummaryResponse:
        """只读统计，不做任何写入"""
        user = await self._get_user(user_id)
        return await self._build(user)

    async def set_status(self, user_id: str, actor_id: str, disabled: bool) -> RecordSummaryResponse:
        """
        停用或启用一个账户
        :raises BusinessException: 操作自己、目标是管理员、状态已经是想要的值、用户不存在
        """
        target_id = (user_id or "").strip()
        actor = (actor_id or "").strip()
        if target_id == actor:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="不能停用或启用自己的账户", status_code=400
            )

        user = await self._get_user(target_id)
        # 管理员不参与页面停用：与"管理员只能由程序员在数据库设置"同一口径，
        # 否则一个误操作就能把唯一的管理员挡在系统外
        if is_admin_grant(user.USERGRANT):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="管理员账户不能在页面停用或启用，请联系程序员在数据库处理",
                status_code=400,
            )

        already_disabled = is_disabled_grant(user.USERGRANT)
        if already_disabled == disabled:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="该账户已处于停用状态" if disabled else "该账户本来就是可用的",
                status_code=400,
            )

        previous = (user.USERGRANT or "").strip()
        user.USERGRANT = DISABLED_GRANT_VALUE if disabled else ""
        if disabled:
            # 停用即刻作废全部刷新令牌，别让对方在 30 分钟后又续上一张新 Access Token
            await self.db.execute(
                update(RefreshToken)
                .where(RefreshToken.user_id == target_id, RefreshToken.is_revoked == False)  # noqa: E712
                .values(is_revoked=True)
            )
        await self.db.commit()

        logger.info(
            f"管理员{'停用' if disabled else '启用'}账户: actor={actor} -> {target_id}"
            f" | 停用前 USERGRANT={previous or '空'}"
        )
        from app.core.config import settings
        if settings.SECURITY_NOTIFY_ENABLED:
            from app.services.notification_service import notify_security

            await notify_security(
                self.db, target_id,
                "账户已停用" if disabled else "账户已启用",
                "\n".join([
                    f"处理时间：{datetime.now():%Y-%m-%d %H:%M}",
                    f"操作人：{actor or '管理员'}",
                    "",
                    "你的账号当前已停用，无法登录系统。" if disabled
                    else "你的账号已恢复使用，可重新登录系统。",
                ]),
                ref_type="security",
                ref_id="status",
            )
        # commit 会让会话里的实例整体过期，直接拿旧 user 读属性会触发同步懒加载，
        # 在异步会话里就是 MissingGreenlet 500（写库已成功，只有响应挂了）。
        # 这里按主键重查一次，顺带返回停用后的最新状态。
        return await self._build(await self._get_user(target_id))

    async def _get_user(self, user_id: str) -> User:
        target_id = (user_id or "").strip()
        user = (
            await self.db.execute(select(User).where(User.USERID == target_id))
        ).scalar_one_or_none()
        if user is None:
            raise BusinessException(
                code=ErrorCode.USER_NOT_EXIST,
                message=f"用户不存在: {target_id}",
                status_code=404,
            )
        return user

    async def _build(self, user: User) -> RecordSummaryResponse:
        db = self.db
        target_id = (user.USERID or "").strip()
        items: List[RecordSummaryItem] = []
        for key, label, model, column in _RECORD_COLUMNS:
            count = (
                await db.execute(select(func.count()).select_from(model).where(column == target_id))
            ).scalar() or 0
            if count:
                items.append(RecordSummaryItem(key=key, label=label, count=count))
        message_count = (
            await db.execute(
                select(func.count()).select_from(Message).where(
                    or_(Message.TARGET_USERID == target_id, Message.SENDER_USERID == target_id)
                )
            )
        ).scalar() or 0
        if message_count:
            items.append(RecordSummaryItem(key="message", label="站内消息", count=message_count))
        token_count = (
            await db.execute(
                select(func.count()).select_from(RefreshToken).where(
                    RefreshToken.user_id == target_id, RefreshToken.is_revoked == False  # noqa: E712
                )
            )
        ).scalar() or 0

        return RecordSummaryResponse(
            user_id=target_id,
            username=(user.USERNAME or "").strip() or None,
            section=(user.USERSECTION or "").strip() or None,
            admin=is_admin_grant(user.USERGRANT),
            disabled=is_disabled_grant(user.USERGRANT),
            items=items,
            total=sum(i.count for i in items),
            active_tokens=token_count,
        )
