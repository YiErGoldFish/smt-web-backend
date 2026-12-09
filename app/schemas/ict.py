"""
ICT 资源 Schema
===============
定义 /api/v1/ict 资源的请求结构。
"""
from typing import Optional

from pydantic import BaseModel, Field


class IctNotifyRequest(BaseModel):
    """ICT 数据变动邮件通知请求体"""
    operator: str = Field(..., description="操作人工号")
    model: str = Field(..., description="机种（多个用逗号分隔）")
    station: str = Field(..., description="站点（多个用逗号分隔）")
    action: str = Field(..., description="变动类型（如：数据更新、数据删除）")
    details: Optional[str] = Field(None, description="变动详情描述")
