"""
料架报错清理 API（RESTful 风格）
==================================
提供料架红灯状态查询、清除，Pangu 错误查询、清除等接口。

资源路径约定：
- /api/v1/rack-error-clean/rack-errors          - 料架红灯资源集合
- /api/v1/rack-error-clean/rack-errors/{loc}    - 单个料架红灯资源
- /api/v1/rack-error-clean/pangu-errors         - Pangu 错误资源集合
- /api/v1/rack-error-clean/pangu-errors/{id}    - 单个 Pangu 错误资源
- /api/v1/rack-error-clean/logs                 - 操作日志资源
"""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from typing import Optional
from app.core.response import ApiResponse
from app.services.mes_service import MesService


rack_error_clean_api = APIRouter(
    prefix="/api/v1/rack-error-clean",
    tags=["Rack Error Clean"],
)


# --- Request Schemas ---

class ClearRackErrorRequest(BaseModel):
    """清除料架红灯请求体"""
    userId: Optional[str] = Field("system", description="操作用户ID")


class ClearPanguErrorRequest(BaseModel):
    """清除 Pangu 错误请求体"""
    userId: str = Field(..., description="操作用户ID")
    dbType: Optional[str] = Field("oracle", description="数据库类型: oracle/mysql")


class LogUserActionRequest(BaseModel):
    """记录用户操作日志请求体"""
    userId: str = Field(..., description="用户ID")
    action: str = Field(..., description="操作类型")
    details: str = Field(..., description="操作详情")
    dbType: Optional[str] = Field("mysql", description="数据库类型: mysql/oracle")


# --- Endpoints ---

@rack_error_clean_api.get("/rack-errors")
async def get_rack_errors(service: MesService = Depends()):
    """
    获取所有红灯状态的储位信息
    
    返回 basic_loc 表中 lampRed='1' 的所有记录
    """
    data = await service.get_rack_errors()
    return ApiResponse(code=200, message="成功获取红灯储位信息", data=data)


@rack_error_clean_api.delete("/rack-errors/{loc_barcode}")
async def clear_rack_error(
    loc_barcode: str,
    req: ClearRackErrorRequest,
    service: MesService = Depends(),
):
    """
    清除指定储位的红灯状态
    
    将指定储位的所有状态字段重置为初始值
    """
    success = await service.clear_rack_error(loc_barcode, req.userId)
    if success:
        return ApiResponse(code=200, message="红灯状态已清除")
    else:
        return ApiResponse(code=404, message="未找到指定储位或储位无红灯")


@rack_error_clean_api.get("/pangu-errors")
async def get_pangu_errors(
    rack_no: str = Query(..., description="料架号"),
    db_type: str = Query("oracle", description="数据库类型: oracle/mysql"),
    service: MesService = Depends(),
):
    """
    获取 PanguCall 错误信息
    
    查询 TB_ERROR_RACK 表中 TYPE=1 且 STATUS=1 的错误记录
    """
    data = await service.get_pangu_errors(rack_no, db_type)
    return ApiResponse(code=200, message="成功获取 Pangu 错误信息", data=data)


@rack_error_clean_api.delete("/pangu-errors/{error_id}")
async def clear_pangu_error(
    error_id: str,
    req: ClearPanguErrorRequest,
    service: MesService = Depends(),
):
    """
    清除 PanguCall 错误
    
    三步操作：
    1. 查询错误详情（获取 rack_no 和 position_code）
    2. 调用 Pangu API 通知硬件清除
    3. 删除数据库中的错误记录
    """
    success = await service.clear_pangu_error(error_id, req.userId, req.dbType)
    if success:
        return ApiResponse(code=200, message="错误已清除")
    else:
        return ApiResponse(code=404, message="错误记录已被删除")


@rack_error_clean_api.post("/logs")
async def log_user_action(
    req: LogUserActionRequest,
    service: MesService = Depends(),
):
    """
    记录用户操作日志
    
    将用户操作记录写入 user_action_logs 表
    """
    data = await service.log_user_action(req.userId, req.action, req.details, req.dbType)
    return ApiResponse(code=200, message=data["message"])
