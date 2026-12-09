"""
站内消息中心服务层
=================
消息的 CRUD、扇出、状态流转、附件上传等核心逻辑
"""
import json
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import UploadFile
from sqlmodel import select, func, and_, or_
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.core.storage import MESSAGE_ATTACHMENTS_DIR
from app.models.message_db import Message, db_now
from app.schemas.message import AttachmentInfo, MessageItem
from app.schemas.exception import BusinessException, ErrorCode

# 附件扩展名白名单
_ATTACHMENT_WHITELIST = frozenset({
    "png", "jpg", "jpeg", "gif", "webp",
    "pdf", "doc", "docx", "xls", "xlsx",
    "txt", "log", "csv",
})

# 每次反馈最多附件数
_ATTACHMENT_MAX_COUNT = 5

# 安全的 ID 正则
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 流式写盘块大小
_CHUNK_SIZE = 1024 * 1024


class MessageService:
    """站内消息服务"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_unread_count(self, user_id: str) -> int:
        """获取用户未读消息数"""
        stmt = select(func.count()).select_from(Message).where(
            and_(
                Message.TARGET_USERID == user_id,
                Message.READ_AT.is_(None),
            )
        )
        result = await self.db.execute(stmt)
        return result.scalar() or 0

    async def get_messages(
        self,
        user_id: str,
        is_admin: bool,
        msg_type: Optional[str] = None,
        unread_only: bool = False,
        read_only: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[MessageItem], int, int]:
        """
        获取消息列表
        :param user_id: 用户工号
        :param is_admin: 是否管理员（管理员可看所有 feedback 类型）
        :param msg_type: 消息类型筛选
        :param unread_only: 是否只看未读
        :param read_only: 是否只看已读
        :param page: 页码
        :param page_size: 每页数量
        :return: (消息列表, 总数, 未读数)
        """
        # 构建查询条件
        types = [part.strip() for part in (msg_type or "").split(",") if part.strip()]
        conditions = []
        if is_admin and types == ["feedback"]:
            # 管理员看反馈：所有发给管理员的（TARGET_USERID 是 admin 的）
            # 这里简化处理：管理员看所有 feedback 类型消息
            conditions.append(Message.MSG_TYPE == "feedback")
        else:
            # 普通用户：只看发给自己的
            conditions.append(Message.TARGET_USERID == user_id)
            if types:
                conditions.append(Message.MSG_TYPE.in_(types))

        if unread_only:
            conditions.append(Message.READ_AT.is_(None))

        if read_only:
            conditions.append(Message.READ_AT.isnot(None))

        # 查询总数
        count_stmt = select(func.count()).select_from(Message).where(and_(*conditions)) if conditions else select(func.count()).select_from(Message)
        total_result = await self.db.execute(count_stmt)
        total = total_result.scalar() or 0

        # 查询列表
        stmt = select(Message).where(and_(*conditions)) if conditions else select(Message)
        stmt = stmt.order_by(Message.CREATED_AT.desc())
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)
        result = await self.db.execute(stmt)
        messages = result.scalars().all()

        # 转换为响应模型
        items = [self._to_message_item(m) for m in messages]

        # 查询未读数
        unread_count = await self.get_unread_count(user_id)

        return items, total, unread_count

    async def mark_as_read(self, message_id: int, user_id: str) -> bool:
        """标记消息为已读"""
        stmt = select(Message).where(
            and_(
                Message.ID == message_id,
                Message.TARGET_USERID == user_id,
            )
        )
        result = await self.db.execute(stmt)
        message = result.scalar_one_or_none()
        if not message:
            return False

        if message.READ_AT is None:
            message.READ_AT = db_now()
            self.db.add(message)
            await self.db.commit()

        return True

    async def mark_all_as_read(self, user_id: str) -> int:
        """标记所有消息为已读，返回标记数量"""
        stmt = select(Message).where(
            and_(
                Message.TARGET_USERID == user_id,
                Message.READ_AT.is_(None),
            )
        )
        result = await self.db.execute(stmt)
        messages = result.scalars().all()

        now = db_now()
        for m in messages:
            m.READ_AT = now
            self.db.add(m)

        await self.db.commit()
        return len(messages)

    async def create_feedback(
        self,
        user_id: str,
        username: str,
        feedback_type: str,
        title: str,
        content: str,
        attachment_ids: list[str],
    ) -> int:
        """
        创建反馈消息（扇出给所有管理员）
        :return: 消息ID
        """
        # 获取所有管理员
        from app.models.user_db import User
        admin_stmt = select(User).where(User.USERGRANT == "admin")
        admin_result = await self.db.execute(admin_stmt)
        admins = admin_result.scalars().all()

        if not admins:
            raise BusinessException(
                code=ErrorCode.SERVER_ERROR,
                message="系统暂无管理员，无法提交反馈",
                status_code=500,
            )

        # 解析附件
        attachments = await self._resolve_attachments(user_id, attachment_ids)

        # 类型标签
        type_labels = {"feature": "功能需求", "bug": "Bug报告", "other": "其他建议"}
        label = type_labels.get(feedback_type, "反馈")

        # 为每个管理员创建一条消息
        first_message_id = None
        for admin in admins:
            message = Message(
                MSG_TYPE="feedback",
                TARGET_USERID=admin.USERID.strip(),
                SENDER_USERID=user_id,
                SENDER_NAME=username,
                TITLE=f"【{label}】{title}",
                CONTENT=content,
                ATTACHMENTS=json.dumps([a.model_dump() for a in attachments], ensure_ascii=False) if attachments else None,
                STATUS="open",
                CREATED_AT=db_now(),
            )
            self.db.add(message)
            await self.db.flush()
            if first_message_id is None:
                first_message_id = message.ID

        await self.db.commit()
        return first_message_id

    async def update_feedback_status(
        self,
        message_id: int,
        admin_id: str,
        admin_name: str,
        new_status: str,
    ) -> bool:
        """
        更新反馈状态（管理员操作）
        同时生成 status_change 消息通知反馈人
        """
        # 查找原消息
        stmt = select(Message).where(Message.ID == message_id)
        result = await self.db.execute(stmt)
        message = result.scalar_one_or_none()

        if not message or message.MSG_TYPE != "feedback":
            return False

        # 更新状态
        old_status = message.STATUS
        message.STATUS = new_status
        message.UPDATED_AT = db_now()
        self.db.add(message)

        # 生成状态变更通知（发给反馈人）
        status_labels = {"processing": "正在处理", "resolved": "已完成"}
        new_label = status_labels.get(new_status, new_status)
        notify = Message(
            MSG_TYPE="status_change",
            TARGET_USERID=message.SENDER_USERID,
            SENDER_USERID=admin_id,
            SENDER_NAME=admin_name,
            TITLE=f"反馈状态更新：{message.TITLE}",
            CONTENT=f"管理员 {admin_name} 将反馈状态变更为「{new_label}」",
            REF_TYPE="feedback",
            REF_ID=str(message_id),
            STATUS="open",
            CREATED_AT=db_now(),
        )
        self.db.add(notify)
        await self.db.commit()

        return True

    async def reply_feedback(
        self,
        message_id: int,
        admin_id: str,
        admin_name: str,
        content: str,
        attachment_ids: list[str],
    ) -> bool:
        """
        回复反馈（管理员操作）
        生成 reply 消息通知反馈人
        """
        # 查找原消息
        stmt = select(Message).where(Message.ID == message_id)
        result = await self.db.execute(stmt)
        message = result.scalar_one_or_none()

        if not message or message.MSG_TYPE != "feedback":
            return False

        # 解析附件
        attachments = await self._resolve_attachments(admin_id, attachment_ids)

        # 创建回复消息（发给反馈人）
        reply = Message(
            MSG_TYPE="reply",
            TARGET_USERID=message.SENDER_USERID,
            SENDER_USERID=admin_id,
            SENDER_NAME=admin_name,
            TITLE=f"回复：{message.TITLE}",
            CONTENT=content,
            ATTACHMENTS=json.dumps([a.model_dump() for a in attachments], ensure_ascii=False) if attachments else None,
            REF_TYPE="feedback",
            REF_ID=str(message_id),
            STATUS="open",
            CREATED_AT=db_now(),
        )
        self.db.add(reply)
        await self.db.commit()

        return True

    async def save_attachment(self, user_id: str, upload: UploadFile) -> AttachmentInfo:
        """
        保存附件
        :raises BusinessException: 类型不在白名单 / 超出大小上限
        """
        filename = (upload.filename or "").strip() or "未命名"
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

        if ext not in _ATTACHMENT_WHITELIST:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"不支持的附件类型 .{ext}，仅支持图片、PDF、Office文档、文本文件",
                status_code=400,
            )

        attachment_id = uuid.uuid4().hex
        blob_path = MESSAGE_ATTACHMENTS_DIR / f"{attachment_id}.{ext}"

        max_bytes = settings.MESSAGE_ATTACHMENT_MAX_MB * 1024 * 1024
        size = 0
        try:
            with blob_path.open("wb") as out:
                while chunk := await upload.read(_CHUNK_SIZE):
                    size += len(chunk)
                    if size > max_bytes:
                        blob_path.unlink(missing_ok=True)
                        raise BusinessException(
                            code=ErrorCode.PARAM_ERROR,
                            message=f"附件超过大小上限 {settings.MESSAGE_ATTACHMENT_MAX_MB}MB",
                            status_code=400,
                        )
                    out.write(chunk)
        except BusinessException:
            raise
        except OSError as exc:
            blob_path.unlink(missing_ok=True)
            logger.exception(f"附件写盘失败: {exc}")
            raise BusinessException(
                code=ErrorCode.SERVER_ERROR, message="附件保存失败", status_code=500
            )

        mime = upload.content_type or "application/octet-stream"
        return AttachmentInfo(
            id=attachment_id,
            filename=filename[:120],
            mime=mime,
            size=size,
        )

    async def get_attachment(self, attachment_id: str, user_id: str, is_admin: bool) -> tuple[Path, str]:
        """
        获取附件路径
        :return: (文件路径, 文件名)
        :raises BusinessException: 附件不存在或无权限
        """
        if not _SAFE_ID.match(attachment_id):
            raise BusinessException(code=ErrorCode.NOT_FOUND, message="附件不存在", status_code=404)

        # 查找包含此附件的消息
        stmt = select(Message).where(Message.ATTACHMENTS.contains(attachment_id))
        result = await self.db.execute(stmt)
        messages = result.scalars().all()

        # 检查权限：发件人、收件人或管理员
        has_permission = is_admin
        filename = None
        for m in messages:
            if m.SENDER_USERID == user_id or m.TARGET_USERID == user_id:
                has_permission = True
                # 从附件列表中提取文件名
                if m.ATTACHMENTS:
                    attachments = json.loads(m.ATTACHMENTS)
                    for a in attachments:
                        if a.get("id") == attachment_id:
                            filename = a.get("filename")
                            break
                break

        if not has_permission:
            raise BusinessException(code=ErrorCode.USER_NOT_PERMISSION, message="无权限访问此附件", status_code=403)

        # 查找文件
        for ext in _ATTACHMENT_WHITELIST:
            path = MESSAGE_ATTACHMENTS_DIR / f"{attachment_id}.{ext}"
            if path.exists():
                return path, filename or f"attachment.{ext}"

        # Agent 产物存在聊天附件库（storage/agent/attachments/），不在消息附件目录；
        # 权限已由上面的消息归属校验覆盖，这里再按归属读一次并直接返回本体
        try:
            from app.services import attachment_service

            meta = attachment_service.get_owned(user_id, attachment_id)
            return attachment_service.blob_file(meta), filename or meta.get("filename") or "attachment"
        except BusinessException:
            pass

        raise BusinessException(code=ErrorCode.NOT_FOUND, message="附件不存在", status_code=404)

    async def _resolve_attachments(self, user_id: str, attachment_ids: list[str]) -> list[AttachmentInfo]:
        """解析附件ID列表，返回附件信息列表"""
        if not attachment_ids:
            return []

        if len(attachment_ids) > _ATTACHMENT_MAX_COUNT:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"附件数量超过上限 {_ATTACHMENT_MAX_COUNT} 个",
                status_code=400,
            )

        attachments = []
        for aid in attachment_ids:
            if not _SAFE_ID.match(aid):
                continue
            # 查找文件
            for ext in _ATTACHMENT_WHITELIST:
                path = MESSAGE_ATTACHMENTS_DIR / f"{aid}.{ext}"
                if path.exists():
                    # 从文件名推断信息（简化处理）
                    attachments.append(AttachmentInfo(
                        id=aid,
                        filename=f"attachment.{ext}",
                        mime=self._guess_mime(ext),
                        size=path.stat().st_size,
                    ))
                    break

        return attachments

    def _guess_mime(self, ext: str) -> str:
        """根据扩展名猜测 MIME 类型"""
        mime_map = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "webp": "image/webp",
            "pdf": "application/pdf",
            "doc": "application/msword",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xls": "application/vnd.ms-excel",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "txt": "text/plain",
            "log": "text/plain",
            "csv": "text/csv",
        }
        return mime_map.get(ext, "application/octet-stream")

    def _to_message_item(self, m: Message) -> MessageItem:
        """将 Message 模型转换为 MessageItem"""
        attachments = []
        if m.ATTACHMENTS:
            try:
                attachments = [AttachmentInfo(**a) for a in json.loads(m.ATTACHMENTS)]
            except (json.JSONDecodeError, TypeError):
                pass

        return MessageItem(
            id=m.ID,
            msg_type=m.MSG_TYPE,
            sender_userid=m.SENDER_USERID,
            sender_name=m.SENDER_NAME,
            title=m.TITLE,
            content=m.CONTENT,
            attachments=attachments,
            ref_type=m.REF_TYPE,
            ref_id=m.REF_ID,
            status=m.STATUS,
            created_at=m.CREATED_AT,
            updated_at=m.UPDATED_AT,
            read_at=m.READ_AT,
        )

    async def system_to_user(
        self,
        user_id: str,
        title: str,
        content: str,
        msg_type: str = "system",
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        attachments: Optional[list[dict]] = None,
    ) -> int:
        """以系统身份给单个用户发一条消息（后台任务完成/失败通知等）

        :param attachments: 内嵌附件元数据列表，只保留展示与下载所需字段
        """
        payload = None
        if attachments:
            items = [
                {k: a.get(k) for k in ("id", "filename", "mime", "size")}
                for a in attachments
                if a.get("id")
            ]
            if items:
                payload = json.dumps(items, ensure_ascii=False)
        message = Message(
            MSG_TYPE=msg_type,
            TARGET_USERID=user_id,
            SENDER_USERID=None,
            SENDER_NAME=None,
            TITLE=title[:100],
            CONTENT=content[:4000],
            ATTACHMENTS=payload,
            REF_TYPE=ref_type,
            REF_ID=ref_id,
            STATUS="open",
            CREATED_AT=db_now(),
        )
        self.db.add(message)
        await self.db.commit()
        return message.ID

    async def broadcast(self, admin_id: str, admin_name: str, title: str, content: str, is_pinned: bool = False) -> int:
        """
        广播公告（扇出给所有用户）
        :return: 第一条消息ID
        """
        # 获取所有用户
        from app.models.user_db import User
        user_stmt = select(User)
        user_result = await self.db.execute(user_stmt)
        users = user_result.scalars().all()

        if not users:
            raise BusinessException(
                code=ErrorCode.SERVER_ERROR,
                message="系统暂无用户，无法广播",
                status_code=500,
            )

        # 为每个用户创建一条消息
        first_message_id = None
        for user in users:
            message = Message(
                MSG_TYPE="announcement",
                TARGET_USERID=user.USERID.strip(),
                SENDER_USERID=admin_id,
                SENDER_NAME=admin_name,
                TITLE=title,
                CONTENT=content,
                STATUS="pinned" if is_pinned else "open",
                CREATED_AT=db_now(),
            )
            self.db.add(message)
            await self.db.flush()
            if first_message_id is None:
                first_message_id = message.ID

        await self.db.commit()
        return first_message_id
