"""
站内消息中心路由（/api/v1/messages）
===================================
消息列表、未读数、标记已读、状态流转、回复、附件上传下载
"""
from fastapi import APIRouter, Depends, UploadFile, File, Query
from fastapi.responses import FileResponse
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.response import ApiResponse, success
from app.dependencies.auth import CurrentUser, get_current_user_info, require_admin
from app.dependencies.db import get_db
from app.schemas.message import (
    MessageListResponse,
    UnreadCountResponse,
    MessageReplyRequest,
    MessageStatusUpdateRequest,
    AttachmentInfo,
    BroadcastRequest,
)
from app.services.message_service import MessageService

message_api = APIRouter(
    prefix="/api/v1/messages",
    tags=["Messages"],
)


@message_api.get("/unread-count", response_model=ApiResponse[UnreadCountResponse])
async def get_unread_count(
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户未读消息数"""
    service = MessageService(db)
    count = await service.get_unread_count(user.user_id)
    return success(data={"count": count})


@message_api.get("", response_model=ApiResponse[MessageListResponse])
async def get_messages(
    msg_type: str = Query(None, description="消息类型筛选，支持逗号分隔多个：feedback/reply/status_change/expiry/file_pack/agent/check/check_ng/sample/glass/knowledge/appstore/ict/security"),
    unread_only: bool = Query(False, description="是否只看未读"),
    read_only: bool = Query(False, description="是否只看已读"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
):
    """获取消息列表"""
    service = MessageService(db)
    items, total, unread_count = await service.get_messages(
        user_id=user.user_id,
        is_admin=user.is_admin,
        msg_type=msg_type,
        unread_only=unread_only,
        read_only=read_only,
        page=page,
        page_size=page_size,
    )
    return success(data={
        "items": items,
        "total": total,
        "unread_count": unread_count,
    })


@message_api.post("/{message_id}/read")
async def mark_as_read(
    message_id: int,
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
):
    """标记消息为已读"""
    service = MessageService(db)
    ok = await service.mark_as_read(message_id, user.user_id)
    if not ok:
        return success(message="消息不存在")
    return success(message="已标记为已读")


@message_api.post("/read-all")
async def mark_all_as_read(
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
):
    """标记所有消息为已读"""
    service = MessageService(db)
    count = await service.mark_all_as_read(user.user_id)
    return success(data={"count": count}, message=f"已标记 {count} 条消息为已读")


@message_api.post("/{message_id}/status")
async def update_status(
    message_id: int,
    req: MessageStatusUpdateRequest,
    user: CurrentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """更新反馈状态（管理员操作）"""
    service = MessageService(db)
    ok = await service.update_feedback_status(
        message_id=message_id,
        admin_id=user.user_id,
        admin_name=user.username,
        new_status=req.status,
    )
    if not ok:
        return success(message="消息不存在或不是反馈类型")
    return success(message="状态已更新")


@message_api.post("/{message_id}/reply")
async def reply_feedback(
    message_id: int,
    req: MessageReplyRequest,
    user: CurrentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """回复反馈（管理员操作）"""
    service = MessageService(db)
    ok = await service.reply_feedback(
        message_id=message_id,
        admin_id=user.user_id,
        admin_name=user.username,
        content=req.content,
        attachment_ids=req.attachment_ids,
    )
    if not ok:
        return success(message="消息不存在或不是反馈类型")
    return success(message="回复已发送")


@message_api.post("/attachments", response_model=ApiResponse[AttachmentInfo])
async def upload_attachment(
    file: UploadFile = File(...),
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
):
    """上传附件"""
    service = MessageService(db)
    info = await service.save_attachment(user.user_id, file)
    return success(data=info)


@message_api.get("/attachments/{attachment_id}")
async def download_attachment(
    attachment_id: str,
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
):
    """下载附件"""
    service = MessageService(db)
    path, filename = await service.get_attachment(attachment_id, user.user_id, user.is_admin)
    return FileResponse(
        path=path,
        filename=filename,
        media_type="application/octet-stream",
    )


@message_api.post("/broadcast")
async def broadcast(
    req: BroadcastRequest,
    user: CurrentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """广播公告（仅管理员）"""
    service = MessageService(db)
    message_id = await service.broadcast(
        admin_id=user.user_id,
        admin_name=user.username,
        title=req.title,
        content=req.content,
        is_pinned=req.is_pinned,
    )
    return success(data={"message_id": message_id}, message="公告已发布")
