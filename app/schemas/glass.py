"""
玻璃（Glass）资源 Schema
========================
RESTful 契约层：定义 /api/v1/glasses 资源的请求结构。
旧项目的 apply/scrap/pass/in/out 六个 GET 动词接口，
统一收敛为 PATCH 状态流转（GlassTransition）。
"""
from pydantic import BaseModel, Field
from typing import Optional
from enum import Enum


class GlassAction(str, Enum):
    """玻璃状态流转动作（对应旧项目的六个业务动词）"""
    APPLY = "apply"            # 申请玻璃
    SCRAP = "scrap"            # 报废
    APPROVE = "approve"        # 审核通过
    REJECT = "reject"          # 审核驳回
    CHECK_IN = "check_in"      # 入库
    CHECK_OUT = "check_out"    # 出库


class GlassCreate(BaseModel):
    """玻璃登记（POST /api/v1/glasses）
    字段长度与 GLASS_STORAGE_DATA 建表脚本一致
    code_id 作为条码前缀，后端自动按前缀+5位序号生成完整条码
    state 可选：缺省 0（待入库），可指定 1（在库）等直接入库"""
    code_id: str = Field(..., max_length=8, description="条码前缀（≤8 字符，后端按前缀+5位序号生成完整条码）")
    model: Optional[str] = Field(None, max_length=15, description="机种")
    panel_id: Optional[str] = Field(None, max_length=15, description="料号ID")
    panel_describe: Optional[str] = Field(None, max_length=13, description="料号描述")
    storage: Optional[str] = Field(None, max_length=6, description="储位")
    number: Optional[int] = Field(1, ge=1, le=99999, description="登记数量；后端按前缀+5位自增序号生成多条")
    state: Optional[int] = Field(0, ge=0, le=5, description="初始状态（0待入库/1在库/2出库/3报废/4审核中/5过审核），缺省 0")
    user_id: Optional[str] = Field(None, max_length=8, description="操作人工号")
    section: Optional[str] = Field(None, max_length=8, description="课别")


class GlassTransition(BaseModel):
    """玻璃状态流转（PATCH /api/v1/glasses/{codeId}）"""
    action: GlassAction = Field(..., description="状态流转动作")
    user_id: Optional[str] = Field(None, description="操作人工号（apply/check_in/check_out 需要）")
    choice: Optional[str] = Field(None, description="审核附加意见（approve/reject 可选）")
