"""
日常点检（Inspection）资源 Schema
=================================
RESTful 契约层：定义检查项 / 步骤 / 点检记录三类资源的请求结构。
旧项目 APP 端与管理端接口已合并为同一资源，角色区分靠管理员权限依赖。
字段命名沿用旧 APP 契约的语义（snake_case 化）。
"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ---------- 检查项 ----------

class InspectionItemCreate(BaseModel):
    """创建检查项（POST /api/v1/inspection-items，管理员）"""
    name: str = Field(..., description="检查项名称")
    description: Optional[str] = Field(None, description="检查项描述")
    sort_order: Optional[int] = Field(0, description="排序值")


class InspectionItemUpdate(BaseModel):
    """更新检查项（PUT /api/v1/inspection-items/{itemId}，管理员），全部可选"""
    name: Optional[str] = Field(None, description="检查项名称")
    description: Optional[str] = Field(None, description="检查项描述")
    sort_order: Optional[int] = Field(None, description="排序值")
    status: Optional[int] = Field(None, description="启用状态：1=启用，0=禁用")


# ---------- 检查步骤 ----------

class InspectionStepCreate(BaseModel):
    """添加步骤（POST /api/v1/inspection-items/{itemId}/steps，管理员）"""
    step_name: str = Field(..., description="步骤名称")
    step_order: Optional[int] = Field(0, description="步骤排序值")
    sample_image_url: Optional[str] = Field(None, description="示例图片地址")
    key_points: Optional[str] = Field(None, description="检查要点")
    check_standard: Optional[str] = Field(None, description="检查标准")


class InspectionStepUpdate(BaseModel):
    """更新步骤（PUT /api/v1/inspection-steps/{stepId}，管理员），全部可选"""
    step_name: Optional[str] = Field(None, description="步骤名称")
    step_order: Optional[int] = Field(None, description="步骤排序值")
    sample_image_url: Optional[str] = Field(None, description="示例图片地址")
    key_points: Optional[str] = Field(None, description="检查要点")
    check_standard: Optional[str] = Field(None, description="检查标准")


# ---------- 点检记录 ----------

class InspectionRecordSubmit(BaseModel):
    """提交点检结果（POST /api/v1/inspection-records）"""
    item_id: str = Field(..., description="检查项ID")
    employee_id: str = Field(..., description="员工工号")
    results: List[Dict[str, Any]] = Field(..., min_length=1, description="各步骤结果，每项必须含 step_id")
