"""
一键查询资源路由（/api/v1/inquiries）
=====================================
RESTful 约定：
- 旧项目 query（按ID）与 querynoid（条件查询）合并为集合端点 GET /inquiries，
  id 与 btime/etime/station/type 全部作为查询参数
- GET 的 id 走 URL，大批量 ID 会触达 URL 长度上限；POST /inquiries/search 用请求体承载，
  过滤与分页语义与 GET 完全一致
- 旧项目 sitekind / typekind 合并为 GET /inquiries/filters，一次返回两类筛选项
- POST /inquiries/ids/parse 解析 ID 文本文件（.txt/.csv），供大批量查询/下载使用
- 文件访问/下载独立为 /api/v1/files 资源（见 file_api.py）
"""
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile

from app.core.config import settings
from app.core.response import success
from app.dependencies.auth import CurrentUser
from app.dependencies.pagination import PaginationParams, get_page_params
from app.dependencies.permissions import require_module
from app.services.inquire_service import InquireService, parse_id_file_bytes
from app.schemas.inquire import InquirySearchRequest, ParsedIdList
from app.schemas.exception import BusinessException, ErrorCode

inquire_api = APIRouter(
    prefix="/api/v1/inquiries",
    tags=["Inquiries"],
)

# ID 文本文件允许的扩展名（内容按行/逗号解析，csv 同样适用）
_ID_FILE_SUFFIXES = (".txt", ".csv")


@inquire_api.get("")
async def search_inquiries(
    page: PaginationParams = Depends(get_page_params),
    id: Optional[str] = Query(None, description="按 LOTID 过滤；支持多个 ID，用换行或逗号分隔（合并自旧 query 接口）"),
    btime: Optional[str] = Query(None, description="开始日期 YYYYMMDD（支持 2026-08-19 等写法，按归一化后的 WORKDATE_STD 过滤）"),
    etime: Optional[str] = Query(None, description="结束日期 YYYYMMDD（支持 2026-08-19 等写法，按归一化后的 WORKDATE_STD 过滤）"),
    station: Optional[str] = Query(None, description="站点"),
    type: Optional[str] = Query(None, description="文件类型"),
    user: CurrentUser = Depends(require_module("inquire", 1)),
    service: InquireService = Depends(),
):
    """
    一键查询（合并自旧项目 query / querynoid 两个接口）
    - 只传 id：按 LOTID 过滤，多个 ID（换行/逗号分隔）汇总返回全部命中记录
    - 传 btime/etime/station/type：条件查询
    - 仅填一个时间时按单边过滤处理
    """
    data = await service.search(
        page=page,
        query_id=id,
        btime=btime,
        etime=etime,
        station=station,
        file_type=type,
    )
    return success(data=data)


@inquire_api.post("/search")
async def search_inquiries_post(
    req: InquirySearchRequest,
    user: CurrentUser = Depends(require_module("inquire", 1)),
    service: InquireService = Depends(),
):
    """
    一键查询（POST 变体，供大批量 ID 使用）
    - GET 的 id 拼接在 URL 上，几十个 ID 就会触达 URL 长度上限，导致截断或 414
    - 本端点用请求体承载 ID，过滤条件与分页语义和 GET /inquiries 完全一致
    - 超过 INQUIRY_ID_CHUNK_SIZE 的 ID 会分批查询后合并，结果与总数为全量命中
    """
    page = PaginationParams(
        page_number=req.page_number,
        page_size=req.page_size,
        offset=(req.page_number - 1) * req.page_size,
    )
    data = await service.search(
        page=page,
        query_id=req.id,
        btime=req.btime,
        etime=req.etime,
        station=req.station,
        file_type=req.type,
    )
    return success(data=data)


@inquire_api.post("/ids/parse")
async def parse_ids_file(
    file: UploadFile = File(..., description="ID 文本文件（.txt/.csv），一行一个 ID，也兼容逗号/空格分隔"),
    user: CurrentUser = Depends(require_module("inquire", 1)),
):
    """
    解析 ID 文本文件：返回去重后的 ID 列表，前端填入查询框后再调用 POST /inquiries/search。
    自动识别 UTF-8（含 BOM）与 GBK 编码；换行/逗号/分号/空格均可作为分隔符。
    """
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in _ID_FILE_SUFFIXES:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="仅支持 .txt / .csv 文件",
            status_code=400,
        )
    max_bytes = settings.INQUIRY_ID_FILE_MAX_MB * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"文件超过 {settings.INQUIRY_ID_FILE_MAX_MB}MB 上限",
            status_code=400,
        )
    ids = parse_id_file_bytes(data)
    return success(data=ParsedIdList(ids=ids, count=len(ids)))


@inquire_api.get("/filters")
async def get_filters(
    user: CurrentUser = Depends(require_module("inquire", 1)),
    service: InquireService = Depends(),
):
    """
    获取筛选项（合并自旧项目 sitekind + typekind）
    - 一次返回 file_types 与 site_types 两个列表
    """
    data = await service.get_filters()
    return success(data=data)


@inquire_api.get("/{query_id}")
async def get_inquiry(
    query_id: str,
    user: CurrentUser = Depends(require_module("inquire", 1)),
    service: InquireService = Depends(),
):
    """
    按 LOTID 获取查询记录（表无唯一约束，同一 LOTID 可能多条，返回列表）
    """
    data = await service.get_by_lotid(query_id)
    if not data:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"查询记录不存在: {query_id}",
            status_code=404,
        )
    return success(data=data)
