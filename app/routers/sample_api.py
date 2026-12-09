"""
点检资源路由（/api/v1/samples）
===============================
RESTful 约定（旧项目 8 个接口的收敛结果）：
- GET    /samples           列表（旧 table，section 作为查询参数）
- GET    /samples/{id}      单条详情（旧 detail）
- POST   /samples           追加（旧 append）
- PATCH  /samples/{id}      更新（旧 GET update，动词归位）
- DELETE /samples/{id}      删除（旧 GET delete，动词归位）
- POST   /samples/import    Excel 批量导入（旧 excelup，第二批实现）
- GET    /samples/export    导出 Excel（旧 downloaddata，第二批实现）
- GET    /samples/template  下载导入模板（旧 excel，第二批实现）
- GET    /samples/expiring  到期提醒（前端“到期提醒”界面数据源，新增）
"""
from fastapi import APIRouter, Depends, Query, UploadFile, File, Form
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal, Optional

from app.core import excel
from app.core.response import success
from app.dependencies import CurrentUser, get_db
from app.dependencies.permissions import require_module
from app.services.permission_service import enforce_level
from app.services.sample_service import SampleService
from app.schemas.sample import SampleCreate, SampleUpdate
from app.schemas.exception import BusinessException, ErrorCode

sample_api = APIRouter(
    prefix="/api/v1/samples",
    tags=["Samples"],
)


async def _enforce_cross_section(
    db: AsyncSession,
    user: CurrentUser,
    requested: Optional[str],
    *,
    all_sections: bool = False,
) -> None:
    """查看本课之外的数据需要 4 档（跨课别查看）"""
    target = (requested or "").strip()
    own = (user.section or "").strip()
    if all_sections or (target and target != own):
        await enforce_level(db, user.user_id, "sample", 4)


@sample_api.get("")
async def list_samples(
    section: Optional[str] = Query(None, description="课别；缺省时使用当前登录用户的课别"),
    user: CurrentUser = Depends(require_module("sample", 1)),
    db: AsyncSession = Depends(get_db),
    service: SampleService = Depends(),
):
    """
    获取点检信息列表（替代旧 /line/sample/table）
    """
    await _enforce_cross_section(db, user, section)
    # async 服务方法必须 await，否则协程不会执行
    data = await service.get_sample(section or user.section)
    return success(data=[service.dump_record(item) for item in data])


@sample_api.post("")
async def create_sample(
    payload: SampleCreate,
    user: CurrentUser = Depends(require_module("sample", 2)),
    service: SampleService = Depends(),
):
    """
    追加点检记录（替代旧 /line/sample/append）
    """
    # 未显式指定课别/添加人时，用当前登录用户信息补全
    if payload.section is None:
        payload.section = user.section
    if payload.adder is None:
        payload.adder = user.user_id

    record = await service.create(payload)
    return success(data=service.dump_record(record), message="数据添加成功")


@sample_api.post("/import")
async def import_samples(
    file: UploadFile = File(..., description="Excel 文件"),
    user: str = Form(..., description="操作人工号"),
    section: str = Form(..., description="课别"),
    operator: CurrentUser = Depends(require_module("sample", 2)),
    service: SampleService = Depends(),
):
    """
    Excel 批量导入（替代旧 /line/sample/excelup）
    - 按模板列顺序解析，空行自动跳过
    """
    file_bytes = await file.read()
    data = await service.bulk_import(file_bytes, user, section)
    return success(data=data, message="导入成功")


@sample_api.get("/export")
async def export_samples(
    section: Optional[str] = Query(None, description="课别；缺省时使用当前登录用户的课别"),
    user: CurrentUser = Depends(require_module("sample", 1)),
    db: AsyncSession = Depends(get_db),
    service: SampleService = Depends(),
):
    """
    导出点检数据为 Excel（替代旧 /line/sample/downloaddata）
    """
    await _enforce_cross_section(db, user, section)
    from datetime import datetime
    headers, rows = await service.export_rows(section or user.section)
    buffer = excel.build_workbook_bytes(headers, rows)
    filename = f"sample_data_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@sample_api.get("/template")
async def get_template(
    user: CurrentUser = Depends(require_module("sample", 1)),
):
    """
    下载导入模板（替代旧 /line/sample/excel）
    """
    path = SampleService.template_path()
    if not path.is_file():
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message="模板文件不存在，请联系管理员",
            status_code=404,
        )
    return FileResponse(path, filename="sample-template.xlsx")


@sample_api.get("/expiring")
async def list_expiring_samples(
    type: Literal["all", "section", "warning"] = Query(
        "warning",
        description="视图类型：all=全部课别全部记录；section=本课全部记录；warning=仅告警记录（已过期+即将到期）",
    ),
    section: Optional[str] = Query(None, description="课别；缺省时使用当前登录用户的课别（type=all 时忽略）"),
    days: int = Query(30, ge=0, le=3650, description="全局默认提醒阈值（天），仅对未设置 WARNINGTIME 的记录生效"),
    user: CurrentUser = Depends(require_module("sample", 1)),
    db: AsyncSession = Depends(get_db),
    service: SampleService = Depends(),
):
    """
    到期提醒列表（前端“到期提醒”界面数据源）
    - type=all：全部课别的全部记录（忽略 section 参数）
    - type=section：本课全部记录（含正常/未设置）
    - type=warning（默认）：仅告警记录，按剩余天数升序
    """
    await _enforce_cross_section(db, user, section, all_sections=(type == "all"))
    data = await service.get_expiring(section or user.section, days, type)
    return success(data={
        "expired_count": data["expired_count"],
        "expiring_count": data["expiring_count"],
        "items": [item.model_dump() for item in data["items"]],
    })


@sample_api.get("/{sample_id}")
async def get_sample(
    sample_id: int,
    user: CurrentUser = Depends(require_module("sample", 1)),
    service: SampleService = Depends(),
):
    """
    获取单条点检详情（替代旧 /line/sample/detail）
    """
    record = await service.get_by_id(sample_id)
    if record is None:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"点检记录不存在: {sample_id}",
            status_code=404,
        )
    return success(data=service.dump_record(record))


@sample_api.patch("/{sample_id}")
async def update_sample(
    sample_id: int,
    payload: SampleUpdate,
    user: CurrentUser = Depends(require_module("sample", 2)),
    service: SampleService = Depends(),
):
    """
    更新点检记录（替代旧 GET /line/sample/update，动词归位为 PATCH）
    - 只更新请求体中传入的字段
    """
    existing = await service.get_by_id(sample_id)
    if existing is None:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"点检记录不存在: {sample_id}",
            status_code=404,
        )

    await service.update(sample_id, payload)
    return success(message="数据更新成功")


@sample_api.delete("/{sample_id}")
async def delete_sample(
    sample_id: int,
    user: CurrentUser = Depends(require_module("sample", 3)),
    service: SampleService = Depends(),
):
    """
    删除点检记录（替代旧 GET /line/sample/delete，动词归位为 DELETE）
    """
    deleted = await service.delete(sample_id)
    if not deleted:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"点检记录不存在: {sample_id}",
            status_code=404,
        )
    return success(message="数据删除成功")
