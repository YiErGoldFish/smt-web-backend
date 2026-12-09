"""
生产分析（Production）资源 Schema
=================================
RESTful 契约层：定义 /api/v1/production 资源的请求结构。
旧项目 zdhtarget/sdxtarget 的 get/set 四个接口合并为 targets 的 GET/PUT，
用 line_type 查询参数区分线体类型。
"""
from enum import Enum
from typing import Any, List

from pydantic import BaseModel, Field


class LineType(str, Enum):
    """线体类型（对应旧项目 ZDH 自动线 / SDX 手动线）"""
    ZDH = "zdh"
    SDX = "sdx"


class TargetUpdate(BaseModel):
    """更新目标值配置（PUT /api/v1/production/targets?line_type=）"""
    rows: List[List[Any]] = Field(..., min_length=1, description="数据行（不含表头），列结构与现有配置表一致")
