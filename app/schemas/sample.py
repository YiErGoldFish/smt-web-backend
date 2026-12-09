"""
点检（Sample）资源 Schema
=========================
RESTful 契约层：定义 /api/v1/samples 资源的请求/响应结构。
字段命名面向 API 使用者（小写语义名），由服务层映射到数据库列。
"""
from pydantic import BaseModel, Field
from typing import Optional


class SampleCreate(BaseModel):
    """创建点检记录（POST /api/v1/samples）"""
    model: Optional[str] = Field(None, max_length=20, description="Sample 机种名称")
    sn: Optional[str] = Field(None, max_length=20, description="Sample SN")
    station: Optional[str] = Field(None, max_length=20, description="站点")
    result: Optional[str] = Field(None, max_length=20, description="点检结果")
    btime: Optional[str] = Field(None, max_length=10, description="开始使用时间（存库统一为 yyyyMMdd）")
    etime: Optional[str] = Field(None, max_length=10, description="使用有效期/到期日（存库统一为 yyyyMMdd）")
    owner: Optional[str] = Field(None, max_length=20, description="负责人")
    state: Optional[str] = Field(None, max_length=40, description="状态")
    adder: Optional[str] = Field(None, max_length=20, description="添加人")
    warningtime: Optional[int] = Field(None, description="逾期提醒天数")
    vtime: Optional[str] = Field(None, max_length=10, description="点检时间（存库统一为 yyyyMMdd）")
    section: Optional[str] = Field(None, max_length=8, description="课别")


class SampleUpdate(BaseModel):
    """更新点检记录（PATCH /api/v1/samples/{id}），全部可选，只更新传入字段"""
    btime: Optional[str] = Field(None, max_length=10, description="开始使用时间（存库统一为 yyyyMMdd）")
    etime: Optional[str] = Field(None, max_length=10, description="使用有效期/到期日（存库统一为 yyyyMMdd）")
    owner: Optional[str] = Field(None, max_length=20, description="负责人")
    state: Optional[str] = Field(None, max_length=40, description="状态")
    warningtime: Optional[int] = Field(None, description="逾期提醒天数")
    vtime: Optional[str] = Field(None, max_length=10, description="点检时间（yyyyMMdd）；更新 etime 时由后端自动写为当天")


class SampleExpiringItem(BaseModel):
    """到期提醒条目（GET /api/v1/samples/expiring 的列表元素）"""
    id: int = Field(..., description="记录 ID")
    model: Optional[str] = Field(None, description="Sample 机种名称")
    sn: Optional[str] = Field(None, description="Sample SN")
    station: Optional[str] = Field(None, description="站点")
    btime: Optional[str] = Field(None, description="开始使用时间（yyyyMMdd）")
    etime: Optional[str] = Field(None, description="使用有效期/到期日（yyyyMMdd）")
    owner: Optional[str] = Field(None, description="负责人")
    state: Optional[str] = Field(None, description="状态")
    vtime: Optional[str] = Field(None, description="点检时间/最近一次维护延长有效期日期（yyyyMMdd）")
    warningtime: Optional[int] = Field(None, description="逾期提醒天数（记录自身设置值，未设置时为 null）")
    remaining_days: Optional[int] = Field(None, description="距到期剩余天数，负数表示已过期；未设置有效期时为 null")
    status: str = Field(..., description="提醒状态：已过期 / 即将到期 / 正常 / 未设置")
