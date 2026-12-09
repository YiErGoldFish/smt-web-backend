"""
反馈相关 Schema（前端"关于"页面 → 邮件通知管理员）
"""
from pydantic import BaseModel, Field
from typing import Literal


class FeedbackRequest(BaseModel):
    """反馈请求"""
    type: Literal["feature", "bug", "other"] = Field(
        ..., description="反馈类型：feature(功能需求)/bug(Bug报告)/other(其他建议)"
    )
    title: str = Field(..., max_length=50, description="反馈标题")
    content: str = Field(..., max_length=500, description="反馈内容")
