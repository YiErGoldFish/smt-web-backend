"""
玻璃资源路由（/api/v1/glasses）
===============================
RESTful 约定（旧项目 11 个接口的收敛结果）：
- GET    /glasses              列表（旧 getlist，type 区分前端视图）
- POST   /glasses              登记（旧 write）
- GET    /glasses/statistics   各状态玻璃数量统计（新增）
- GET    /glasses/warehouses   仓库信息（旧 gethouse）
- GET    /glasses/template     导入模板（旧 excel）
- POST   /glasses/import       Excel 批量登记（旧 upload）
- GET    /glasses/{codeId}     单条详情
- PATCH  /glasses/{codeId}     状态流转（合并旧 apply/scrap/pass/in/out 五个 GET 动词）
- DELETE /glasses/{codeId}     删除（旧 GET delete，动词归位）

存储：SQL Server 表 GLASS_STORAGE_DATA（见 app/models/glass_db.py）。
认证：需要登录，按 GLASSGRANT 档位放行（1 查看，2 登记/申请/出入库，
3 审核/报废，4 删除）；管理员隐含最高档。
注意：固定路径端点必须注册在 /{code_id} 之前，避免被路径参数吞掉。
"""
from fastapi import APIRouter, Depends, Query, UploadFile, File, Form
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from app.core.response import success
from app.dependencies import CurrentUser, get_current_user_info, get_db
from app.dependencies.pagination import PaginationParams, get_page_params
from app.dependencies.permissions import require_module
from app.services.permission_service import enforce_level
from app.services.glass_service import GlassService
from app.schemas.glass import GlassAction, GlassCreate, GlassTransition
from app.schemas.exception import BusinessException, ErrorCode

glass_api = APIRouter(
    prefix="/api/v1/glasses",
    tags=["Glasses"],
)


@glass_api.get("")
async def list_glasses(
    page: PaginationParams = Depends(get_page_params),
    type: Optional[str] = Query(None, description="视图过滤：all=除报废外全部（默认），review=审核中（审核员视图），scrap=报废（报废管理视图），0~5=状态码精确过滤"),
    user: CurrentUser = Depends(require_module("glass", 1)),
    service: GlassService = Depends(),
):
    """
    玻璃列表（替代旧 /tower/glass/getlist），附分页
    """
    data = await service.list_glasses(page, glass_type=type)
    return success(data=data)


@glass_api.post("")
async def register_glass(
    payload: GlassCreate,
    user: CurrentUser = Depends(require_module("glass", 2)),
    service: GlassService = Depends(),
):
    """
    玻璃登记（替代旧 /tower/glass/write）
    """
    data = await service.register(payload)
    return success(data=data, message="登记成功")


@glass_api.get("/statistics")
async def get_statistics(
    user: CurrentUser = Depends(require_module("glass", 1)),
    service: GlassService = Depends(),
):
    """
    各状态玻璃数量统计（新增，按状态汇总而非储位）
    含前端三视图待办数：view_all（除报废）/ view_review（待审核）/ view_scrap（报废）
    """
    data = await service.get_statistics()
    return success(data=data)


@glass_api.get("/warehouses")
async def get_warehouses(
    user: CurrentUser = Depends(require_module("glass", 1)),
    service: GlassService = Depends(),
):
    """
    获取仓库信息（替代旧 /tower/glass/gethouse）
    """
    data = await service.get_warehouses()
    return success(data=data)


@glass_api.get("/template")
async def get_template(
    user: CurrentUser = Depends(require_module("glass", 1)),
):
    """
    下载导入模板（替代旧 /tower/glass/excel）
    列：玻璃条码 | 机种 | 料号ID | 料号描述 | 储位号 | 玻璃数量 | 状态
    导入按表头列名映射解析，列序无关、未知列忽略
    """
    path = GlassService.template_path()
    if not path.is_file():
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message="模板文件不存在，请联系管理员",
            status_code=404,
        )
    return FileResponse(path, filename="glass-template.xlsx")


@glass_api.post("/import")
async def import_glasses(
    file: UploadFile = File(..., description="Excel 文件（按模板列顺序）"),
    user: str = Form(..., description="操作人工号"),
    operator: CurrentUser = Depends(require_module("glass", 2)),
    service: GlassService = Depends(),
):
    """
    Excel 批量登记（替代旧 /tower/glass/upload）
    - 空行自动跳过；已存在条码跳过并在响应中汇总
    """
    file_bytes = await file.read()
    data = await service.bulk_import(file_bytes, user)
    return success(data=data, message="导入成功")


@glass_api.get("/{code_id}")
async def get_glass(
    code_id: str,
    user: CurrentUser = Depends(require_module("glass", 1)),
    service: GlassService = Depends(),
):
    """
    按编码获取单条玻璃记录
    """
    data = await service.get_by_code(code_id)
    return success(data=data)


@glass_api.patch("/{code_id}")
async def transition_glass(
    code_id: str,
    payload: GlassTransition,
    user: CurrentUser = Depends(get_current_user_info),
    db: AsyncSession = Depends(get_db),
    service: GlassService = Depends(),
):
    """
    玻璃状态流转（合并旧 apply/scrap/pass/in/out 五个 GET 接口）
    - action: apply=申请 / scrap=报废 / approve=审核通过 /
              reject=审核驳回 / check_in=入库 / check_out=出库
    - 审核与报废属于管理动作，需要 3 档；申请与出入库 2 档
    """
    required = 3 if payload.action in (GlassAction.APPROVE, GlassAction.REJECT, GlassAction.SCRAP) else 2
    await enforce_level(db, user.user_id, "glass", required)
    data = await service.transition(code_id, payload)
    return success(data=data, message="操作成功")


@glass_api.delete("/{code_id}")
async def delete_glass(
    code_id: str,
    user: CurrentUser = Depends(require_module("glass", 4)),
    service: GlassService = Depends(),
):
    """
    删除玻璃（替代旧 GET /tower/glass/delete，动词归位为 DELETE）
    """
    await service.delete(code_id)
    return success(message="删除成功")
