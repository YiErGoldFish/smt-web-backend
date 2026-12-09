"""
一键查询服务层
==============
提供 /api/v1/inquiries 资源的查询逻辑。
旧项目的 query（按ID）与 querynoid（条件查询）合并为一个 search 入口，
仅参数不同，符合 RESTful "同一资源集合 + 过滤参数" 的设计。
时间区间过滤基于库端计算列 WORKDATE_STD（YYYYMMDD），
避免 WORKDATE 存在 8 位 / 26_08_19 两种格式时字符串比较漏数据。
id 入参支持一行一个 ID 的批量写法，多个 ID 汇总在同一个结果列表中返回。
批量 ID 超过 INQUIRY_ID_CHUNK_SIZE 时按批 IN 查询再合并（SQL Server 单语句
绑定参数上限 2100），保证大批量结果不丢、分页与单次查询语义一致。
"""
import re
from typing import List, Optional

from fastapi import Depends
from sqlalchemy import select, func, case, cast, String
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db
from app.dependencies.pagination import PaginationParams
from app.models.inquire_db import Inquire
from app.schemas.exception import BusinessException, ErrorCode
from app.core.config import settings

_DATE_SEPARATORS = re.compile(r"[-/.\s]")
# LOTID 分隔符：一键查询的 ID 输入框是一行一个 ID，同时兼容逗号/分号/空格分隔的粘贴写法
_ID_SEPARATORS = re.compile(r"[,;\r\n\t ]+")
# ID 文本文件编码：先按 UTF-8（含 BOM）解码，失败再按 GBK 超集 GB18030，
# 覆盖记事本另存的 Unicode / ANSI 两种常见格式
_ID_FILE_ENCODINGS = ("utf-8-sig", "gb18030")
# HistoryWork_Search 无主键无唯一索引，LOTID 可重复，但模型把 LOTID 声明成了逻辑主键。
# select(Inquire) 走身份映射，同一 LOTID 的多行会全部返回同一个对象引用（值都取自第一行），
# 页面即表现为 N 条一模一样的重复数据；故查询一律按列 select 自行组装 dict 绕开身份映射。
_QUERY_COLUMNS = (
    Inquire.LOTID,
    Inquire.WORKDATE,
    Inquire.WORKDATE_STD,
    Inquire.STATION,
    Inquire.TYPE,
    Inquire.NETPATH,
)


def parse_lotids(value: Optional[str]) -> List[str]:
    """
    将 ID 入参拆分为 LOTID 列表（去空白、去重且保持输入顺序）
    :return: 空入参返回空列表
    """
    if not value:
        return []
    ids: List[str] = []
    for part in _ID_SEPARATORS.split(value.strip()):
        if part and part not in ids:
            ids.append(part)
    return ids


def ensure_id_limit(ids: List[str]) -> None:
    """
    ID 数量上限保护：跨批合并要把命中记录全量读入内存再排序分页，
    没有上限时一次传十万个 ID 可能拖垮进程。
    :raises BusinessException: 超过 INQUIRY_MAX_IDS 时抛出 400
    """
    limit = settings.INQUIRY_MAX_IDS
    if len(ids) > limit:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"一次最多支持 {limit} 个 ID（当前 {len(ids)} 个），请分批查询",
            status_code=400,
        )


def parse_id_file_bytes(data: bytes) -> List[str]:
    """
    解析 ID 文本文件（UTF-8/GBK 自动识别），复用输入框的拆分/去重规则。
    :raises BusinessException: 编码无法识别、无有效 ID 或超过 ID 上限时抛出 400
    """
    text = None
    for encoding in _ID_FILE_ENCODINGS:
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="无法识别文件编码，请将文件另存为 UTF-8 或 GBK 后重试",
            status_code=400,
        )
    ids = parse_lotids(text)
    if not ids:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="文件中未解析到有效 ID",
            status_code=400,
        )
    ensure_id_limit(ids)
    return ids


def _chunked(values: List[str], size: int):
    """按固定大小切分 LOTID 列表"""
    for start in range(0, len(values), size):
        yield values[start:start + size]


def sort_items(items: list) -> list:
    """
    与 SQL 排序等价（跨批合并时使用）：WORKDATE_STD 降序、NULL 排最后、LOTID 升序。
    对 row_to_item 产出的 dict 排序（行对象在合并前已丢弃，降低大批量内存占用）。
    两趟稳定排序：先按 LOTID 升序，再按日期降序（空值映射为空串，降序时自然排最后），
    日期相同的行保留上一趟的 LOTID 顺序。
    """
    items.sort(key=lambda i: i["LOTID"] or "")
    items.sort(key=lambda i: (i["WORKDATE_STD"] or "").strip(), reverse=True)
    return items


def row_to_item(row) -> dict:
    """
    行对象 → 返回给前端的记录，并去除字符串值的尾随空格。

    HistoryWork_Search 整表都是定宽 varchar/nvarchar 列，尾随空格会一路带到前端：
    路径末段因此判成 "jpg   "，预览类型识别失败让点击直接变成下载；
    下载建议文件名以空格结尾时，浏览器会把它替换成一串分隔符。
    """
    return {k: (v.strip() if isinstance(v, str) else v) for k, v in row._mapping.items()}


def normalize_work_date(value: Optional[str]) -> Optional[str]:
    """
    将日期入参归一化为 YYYYMMDD，与 WORKDATE_STD 计算列的格式对齐。
    支持 20260819 / 2026-08-19 / 2026/08/19 / 2026.08.19 等写法。
    :raises BusinessException: 格式非法时抛出 400 参数错误
    """
    if not value:
        return None
    cleaned = _DATE_SEPARATORS.sub("", value.strip())
    if len(cleaned) != 8 or not cleaned.isdigit():
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"日期格式非法: {value}，应为 YYYYMMDD（如 20260819）",
            status_code=400,
        )
    return cleaned


class InquireService:
    """
    一键查询服务，通过依赖注入获取数据库会话
    """

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    def _apply_filters(
        self,
        stmt,
        lotids: Optional[List[str]] = None,
        btime: Optional[str] = None,
        etime: Optional[str] = None,
        station: Optional[str] = None,
        file_type: Optional[str] = None,
    ):
        """动态叠加过滤条件（任一为空则不过滤），search 与全量路径查询共用"""
        if lotids:
            stmt = stmt.where(Inquire.LOTID.in_(lotids))
        # 时间区间基于归一化后的 WORKDATE_STD 比较，兼容两种原始日期格式
        btime_std = normalize_work_date(btime)
        etime_std = normalize_work_date(etime)
        if btime_std:
            stmt = stmt.where(Inquire.WORKDATE_STD >= cast(btime_std, String(8)))
        if etime_std:
            stmt = stmt.where(Inquire.WORKDATE_STD <= cast(etime_std, String(8)))
        if station:
            stmt = stmt.where(Inquire.STATION == station)
        if file_type:
            stmt = stmt.where(Inquire.TYPE == file_type)
        return stmt

    async def search(
        self,
        page: PaginationParams,
        query_id: Optional[str] = None,
        btime: Optional[str] = None,
        etime: Optional[str] = None,
        station: Optional[str] = None,
        file_type: Optional[str] = None,
    ) -> dict:
        """
        条件查询（合并自旧项目 query / querynoid）
        :return: {"total", "page_number", "page_size", "items"}
        """
        lotids = parse_lotids(query_id)
        ensure_id_limit(lotids)
        if len(lotids) > settings.INQUIRY_ID_CHUNK_SIZE:
            # 分批查询无法在库端做全局分页：取全量命中行在内存中按同一排序规则
            # 排序后切页，保证 total 与任意一页的数据都与单次查询结果一致
            items: list = []
            for chunk in _chunked(lotids, settings.INQUIRY_ID_CHUNK_SIZE):
                stmt = self._apply_filters(
                    select(*_QUERY_COLUMNS), chunk, btime, etime, station, file_type)
                rows = (await self.db.execute(stmt)).all()
                items.extend(row_to_item(row) for row in rows)
            items = sort_items(items)
            return {
                "total": len(items),
                "page_number": page.page_number,
                "page_size": page.page_size,
                "items": items[page.offset:page.offset + page.page_size],
            }

        stmt = self._apply_filters(
            select(*_QUERY_COLUMNS), lotids, btime, etime, station, file_type)
        count_stmt = self._apply_filters(
            select(func.count()).select_from(Inquire), lotids, btime, etime, station, file_type)

        total = (await self.db.execute(count_stmt)).scalar() or 0

        # 归一化日期降序，无法解析的记录（NULL）排在最后（SQL Server 不支持 NULLS LAST，用 CASE 实现）
        stmt = stmt.order_by(
            case((Inquire.WORKDATE_STD.is_(None), 1), else_=0),
            Inquire.WORKDATE_STD.desc(),
            Inquire.LOTID,
        ).offset(page.offset).limit(page.page_size)
        result = await self.db.execute(stmt)

        return {
            "total": total,
            "page_number": page.page_number,
            "page_size": page.page_size,
            "items": [row_to_item(row) for row in result.all()],
        }

    async def all_paths(
        self,
        query_id: Optional[str] = None,
        btime: Optional[str] = None,
        etime: Optional[str] = None,
        station: Optional[str] = None,
        file_type: Optional[str] = None,
    ) -> List[str]:
        """
        按查询条件取全部命中记录的 NETPATH（不分页，供一键全部下载）。
        与 search 同一套过滤逻辑；去尾随空格、跳过空值、按首次出现顺序去重
        （同一文件可能挂在多条记录下，重复打包没有意义）。
        """
        lotids = parse_lotids(query_id)
        ensure_id_limit(lotids)
        if len(lotids) > settings.INQUIRY_ID_CHUNK_SIZE:
            candidates = []
            for chunk in _chunked(lotids, settings.INQUIRY_ID_CHUNK_SIZE):
                stmt = self._apply_filters(
                    select(Inquire.NETPATH), chunk, btime, etime, station, file_type)
                candidates.extend((await self.db.execute(stmt)).scalars().all())
        else:
            stmt = self._apply_filters(
                select(Inquire.NETPATH), lotids, btime, etime, station, file_type)
            candidates = (await self.db.execute(stmt)).scalars().all()

        paths: List[str] = []
        seen = set()
        for value in candidates:
            if not value:
                continue
            path = value.strip()
            if path and path not in seen:
                seen.add(path)
                paths.append(path)
        return paths

    async def get_by_lotid(self, query_id: str) -> List[dict]:
        """
        按 LOTID 查询记录（表无唯一约束，同一 LOTID 可能多条）
        :return: 记录字典列表；无匹配时为空列表
        """
        stmt = (
            select(*_QUERY_COLUMNS)
            .where(Inquire.LOTID == query_id)
            .order_by(
                case((Inquire.WORKDATE_STD.is_(None), 1), else_=0),
                Inquire.WORKDATE_STD.desc(),
            )
        )
        result = await self.db.execute(stmt)
        return [row_to_item(row) for row in result.all()]

    async def get_filters(self) -> dict:
        """
        获取筛选项（从配置文件读取，避免每次查询数据库）
        :return: {"file_types": [...], "site_types": [...]}
        """
        # 从配置中解析筛选项（逗号分隔 -> 列表）
        file_types = [
            t.strip() for t in settings.INQUIRY_FILE_TYPES.split(",")
            if t.strip()
        ]
        site_types = [
            s.strip() for s in settings.INQUIRY_SITE_TYPES.split(",")
            if s.strip()
        ]

        return {
            "file_types": sorted(file_types),
            "site_types": sorted(site_types),
        }
