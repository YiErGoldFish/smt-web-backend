"""
站内消息中心 Schema
"""
from pydantic import BaseModel, Field
from typing import Optional, Literal
from datetime import datetime


class AttachmentInfo(BaseModel):
    """附件信息（消息内嵌）"""
    id: str
    filename: str
    mime: str
    size: int


class MessageItem(BaseModel):
    """消息列表项"""
    id: int
    msg_type: str
    sender_userid: Optional[str]
    sender_name: Optional[str]
    title: str
    content: Optional[str]
    attachments: list[AttachmentInfo]
    ref_type: Optional[str]
    ref_id: Optional[str]
    status: str
    created_at: datetime
    updated_at: Optional[datetime]
    read_at: Optional[datetime]


class MessageListResponse(BaseModel):
    """消息列表响应"""
    items: list[MessageItem]
    total: int
    unread_count: int


class UnreadCountResponse(BaseModel):
    """未读数响应"""
    count: int


class FeedbackSubmitRequest(BaseModel):
    """反馈提交请求（改造后）"""
    type: Literal["feature", "bug", "other"] = Field(..., description="反馈类型")
    title: str = Field(..., max_length=100, description="反馈标题")
    content: str = Field(..., max_length=2000, description="反馈内容")
    attachment_ids: list[str] = Field(default_factory=list, description="附件ID列表")


class MessageReplyRequest(BaseModel):
    """消息回复请求"""
    content: str = Field(..., max_length=2000, description="回复内容")
    attachment_ids: list[str] = Field(default_factory=list, description="附件ID列表")


class MessageStatusUpdateRequest(BaseModel):
    """消息状态更新请求"""
    status: Literal["processing", "resolved"] = Field(..., description="目标状态")


class BroadcastRequest(BaseModel):
    """广播公告请求"""
    title: str = Field(..., max_length=100, description="公告标题")
    content: str = Field(..., max_length=2000, description="公告内容")
    is_pinned: bool = Field(default=False, description="是否置顶")
