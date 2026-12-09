"""
日常点检资源路由（/api/v1/inspection*）
=======================================
RESTful 约定（旧项目 11 个接口收敛为 10 个端点、4 个资源）：
- /inspections          点检记录列表（Web 端，旧 /line/pointcheck/getlist）
- /inspection-records   提交点检结果（旧 /api/inspection/submit）
- /inspection-items     检查项资源：APP 端与管理端合并，角色靠管理员依赖区分
- /inspection-steps     检查步骤资源（全局唯一定位，独立于检查项路径）

权限设计：读接口与提交记录不要求登录（与旧 APP 契约一致），
检查项/步骤的写操作统一挂 require_admin 管理员依赖。
"""
from fastapi import APIRouter, Depends

from app.core.response import success
from app.dependencies import CurrentUser, require_admin
from app.schemas.inspection import (
    InspectionItemCreate,
    InspectionItemUpdate,
    InspectionRecordSubmit,
    InspectionStepCreate,
    InspectionStepUpdate,
)
from app.services.inspection_service import InspectionService

# ---------- 点检记录 ----------

inspections_api = APIRouter(prefix="/api/v1/inspections", tags=["Inspections"])
inspection_records_api = APIRouter(prefix="/api/v1/inspection-records", tags=["Inspections"])

# ---------- 检查项与步骤 ----------

inspection_items_api = APIRouter(prefix="/api/v1/inspection-items", tags=["Inspections"])
inspection_steps_api = APIRouter(prefix="/api/v1/inspection-steps", tags=["Inspections"])


@inspections_api.get("")
async def list_records(service: InspectionService = Depends()):
    """Web 端点检记录列表（替代旧 /line/pointcheck/getlist）"""
    data = await service.list_records()
    return success(data=data)


@inspection_records_api.post("")
async def submit_record(
    payload: InspectionRecordSubmit,
    service: InspectionService = Depends(),
):
    """
    提交点检结果（替代旧 /api/inspection/submit）
    - body：{item_id, employee_id, results:[{step_id, ...}]}
    """
    data = await service.submit_record(payload)
    return success(data=data, message="提交成功")


# ---------- 检查项（读：全员；写：管理员） ----------

@inspection_items_api.get("")
async def list_items(service: InspectionService = Depends()):
    """
    所有检查项含步骤（合并旧 APP 端 items 与管理端 admin/items）
    返回 {total, items}
    """
    data = await service.list_items()
    return success(data=data)


@inspection_items_api.get("/{item_id}/steps")
async def get_steps(item_id: str, service: InspectionService = Depends()):
    """检查项步骤（替代旧 /api/inspection/items/<id>/steps），不存在返回 404"""
    data = await service.get_steps(item_id)
    return success(data=data)


@inspection_items_api.post("")
async def create_item(
    payload: InspectionItemCreate,
    admin: CurrentUser = Depends(require_admin),
    service: InspectionService = Depends(),
):
    """创建检查项（替代旧 /api/inspection/admin/item，管理员）"""
    data = await service.create_item(payload)
    return success(data=data, message="创建成功")


@inspection_items_api.put("/{item_id}")
async def update_item(
    item_id: str,
    payload: InspectionItemUpdate,
    admin: CurrentUser = Depends(require_admin),
    service: InspectionService = Depends(),
):
    """更新检查项（替代旧 PUT /api/inspection/admin/item/<id>，管理员）"""
    data = await service.update_item(item_id, payload)
    return success(data=data, message="更新成功")


@inspection_items_api.delete("/{item_id}")
async def delete_item(
    item_id: str,
    admin: CurrentUser = Depends(require_admin),
    service: InspectionService = Depends(),
):
    """删除检查项及关联步骤（替代旧 DELETE /api/inspection/admin/item/<id>，管理员）"""
    await service.delete_item(item_id)
    return success(message="删除成功")


@inspection_items_api.post("/{item_id}/steps")
async def add_step(
    item_id: str,
    payload: InspectionStepCreate,
    admin: CurrentUser = Depends(require_admin),
    service: InspectionService = Depends(),
):
    """添加步骤（替代旧 /api/inspection/admin/item/<id>/step，管理员）"""
    data = await service.add_step(item_id, payload)
    return success(data=data, message="步骤添加成功")


# ---------- 检查步骤（写：管理员） ----------

@inspection_steps_api.put("/{step_id}")
async def update_step(
    step_id: str,
    payload: InspectionStepUpdate,
    admin: CurrentUser = Depends(require_admin),
    service: InspectionService = Depends(),
):
    """更新步骤（替代旧 PUT /api/inspection/admin/step/<id>，管理员）"""
    data = await service.update_step(step_id, payload)
    return success(data=data, message="更新成功")


@inspection_steps_api.delete("/{step_id}")
async def delete_step(
    step_id: str,
    admin: CurrentUser = Depends(require_admin),
    service: InspectionService = Depends(),
):
    """删除步骤（替代旧 DELETE /api/inspection/admin/step/<id>，管理员）"""
    await service.delete_step(step_id)
    return success(message="删除成功")
