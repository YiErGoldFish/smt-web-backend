"""
ICT 资源路由（/api/v1/ict）
===========================
数据源：SQL Server 表 ICT_Cal（见 app/models/ict_db.py）

RESTful 约定：
- GET    /ict/standards                    分页查询标准信息（model/station 可选）
- GET    /ict/standards/export             导出 Excel（model/station 可选）
- POST   /ict/standards                    上传 DCL/TXT 或 Excel（自动发邮件通知）
- DELETE /ict/standards/{model}/{station}  删除指定机种+站点（自动发邮件通知）
- GET    /ict/models                       现存机种列表（从数据库去重）
- GET    /ict/stations                     现存站点列表（从数据库去重）
- GET    /ict/filters                      筛选项配置（站点从 .env 读取）

鉴权：所有端点均需登录，并按 ICTADDGRANT 档位放行
（1 查询/导出，2 上传，3 删除）；管理员隐含最高档。
邮件通知：上传/删除操作完成后自动发送给 ICT_NOTIFY_RECIPIENTS 配置的人员。
"""
from typing import Optional

from fastapi import APIRouter, Depends, Form, Query, UploadFile, File

from app.core.response import success
from app.dependencies.auth import CurrentUser
from app.dependencies.pagination import PaginationParams, get_page_params
from app.dependencies.permissions import require_module
from app.services.ict_service import IctService

ict_api = APIRouter(
    prefix="/api/v1/ict",
    tags=["ICT"],
)


@ict_api.get("/standards")
async def search_standards(
    model: Optional[str] = Query(None, description="机种（可选）"),
    station: Optional[str] = Query(None, description="站点（可选）"),
    page: PaginationParams = Depends(get_page_params),
    user: CurrentUser = Depends(require_module("ict", 1)),
    service: IctService = Depends(),
):
    """分页查询 ICT 标准信息（model/station 均可选，不传则不过滤）"""
    data = await service.search(model, station, page.offset, page.page_size)
    return success(data=data)


@ict_api.get("/standards/export")
async def export_standards(
    model: Optional[str] = Query(None, description="机种（可选）"),
    station: Optional[str] = Query(None, description="站点（可选）"),
    user: CurrentUser = Depends(require_module("ict", 1)),
    service: IctService = Depends(),
):
    """导出 ICT 标准信息为 Excel（model/station 可选，无数据返回 404）"""
    from fastapi.responses import StreamingResponse
    buffer, filename = await service.export(model, station)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@ict_api.post("/standards")
async def upload_standards(
    file: UploadFile = File(..., description="ICT 标准文件（.dcl / .txt / .xlsx）"),
    user: str = Form(..., description="操作人工号"),
    cover: bool = Form(False, description="true=覆盖该 model+station 的旧数据"),
    model: str = Form("", description="机种（DCL 文件头可自动提取，Excel 必填）"),
    station: str = Form(..., description="站点"),
    operator: CurrentUser = Depends(require_module("ict", 2)),
    service: IctService = Depends(),
):
    """
    上传 ICT 标准信息（支持 DCL/TXT 文本及 Excel）

    DCL/TXT 格式：
    - 第 1 行为 header（逗号分隔），自动提取 MODEL
    - 第 2 行起为数据行（21 列逗号分隔），按位置映射到 ICT_Cal 字段
    - 自动检测文件编码（Big5 / GBK / UTF-8）

    上传完成后自动发送邮件通知给 ICT_NOTIFY_RECIPIENTS 配置的人员。
    """
    file_bytes = await file.read()
    data = await service.upload(
        file_bytes, file.filename or "", user, cover, model, station,
        operator_id=operator.user_id, operator_name=operator.username,
    )
    return success(data=data, message="导入成功")


@ict_api.delete("/standards/{model}/{station}")
async def delete_standards(
    model: str,
    station: str,
    user: str = Query("", description="操作人工号"),
    operator: CurrentUser = Depends(require_module("ict", 3)),
    service: IctService = Depends(),
):
    """删除指定机种+站点的全部标准数据，完成后自动发送邮件通知"""
    removed = await service.delete(model, station, operator=user)
    return success(data={"removed": removed})


@ict_api.get("/models")
async def list_models(
    user: CurrentUser = Depends(require_module("ict", 1)),
    service: IctService = Depends(),
):
    """现存机种列表（去重排序的字符串数组）"""
    data = await service.list_models()
    return success(data=data)


@ict_api.get("/stations")
async def list_stations(
    user: CurrentUser = Depends(require_module("ict", 1)),
    service: IctService = Depends(),
):
    """现存站点列表（去重排序的字符串数组）"""
    data = await service.list_stations()
    return success(data=data)


@ict_api.get("/filters")
async def get_filters(
    user: CurrentUser = Depends(require_module("ict", 1)),
    service: IctService = Depends(),
):
    """
    获取筛选项（站点从 .env 配置读取）
    - 返回 stations 列表
    """
    data = await service.get_filters()
    return success(data=data)
