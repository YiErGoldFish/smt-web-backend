"""一键查询批量 ID 能力离线测试。

用 SQLite 内存库验证：
- 超过 INQUIRY_ID_CHUNK_SIZE 的 ID 分批查询后，合并排序/分页与单次查询完全一致
- all_paths（一键全部下载）跨批去重
- INQUIRY_MAX_IDS 上限保护
- ID 文件解析的编码识别（UTF-8 BOM / GBK）、分隔符、去重与端点级校验
不依赖 SQL Server；SQL Server 2100 参数上限的规避由分批逻辑保证。
"""
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from starlette.datastructures import UploadFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import settings  # noqa: E402
from app.dependencies.pagination import PaginationParams  # noqa: E402
from app.models.inquire_db import Inquire  # noqa: E402
from app.routers.inquire_api import parse_ids_file, search_inquiries_post  # noqa: E402
from app.schemas.exception import BusinessException  # noqa: E402
from app.schemas.inquire import InquirySearchRequest  # noqa: E402
from app.services.inquire_service import (  # noqa: E402
    InquireService,
    parse_id_file_bytes,
)

A_LOG = r"\\srv\share\a.log"
B_JPG = r"\\srv\share\b.jpg"
C_LOG = r"\\srv\share\c.log"
D_LOG = r"\\srv\share\d.log"
E_LOG = r"\\srv\share\e.log"


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            SQLModel.metadata.create_all, tables=[Inquire.__table__])
    factory = async_sessionmaker(engine)
    async with factory() as session:
        rows = [
            Inquire(LOTID="A1", WORKDATE="20261108", WORKDATE_STD="20261108",
                    STATION="ICT", TYPE="LOG", NETPATH=A_LOG),
            Inquire(LOTID="A2", WORKDATE="20261109", WORKDATE_STD="20261109",
                    STATION="ICT", TYPE="LOG", NETPATH=A_LOG),
            Inquire(LOTID="A3", WORKDATE="20261109", WORKDATE_STD="20261109",
                    STATION="FCT", TYPE="JPG", NETPATH=B_JPG),
            Inquire(LOTID="A4", WORKDATE="20261110", WORKDATE_STD="20261110",
                    STATION="ICT", TYPE="LOG", NETPATH=C_LOG),
            Inquire(LOTID="A5", WORKDATE="20261109", WORKDATE_STD="20261109",
                    STATION="ICT", TYPE="LOG", NETPATH=None),
            Inquire(LOTID="A6", WORKDATE="20261107", WORKDATE_STD="20261107",
                    STATION="ICT", TYPE="LOG", NETPATH=D_LOG),
            # WORKDATE_STD 为 NULL：排序时必须排在最后
            Inquire(LOTID="A7", WORKDATE="BAD", WORKDATE_STD=None,
                    STATION="ICT", TYPE="LOG", NETPATH=E_LOG),
        ]
        session.add_all(rows)
        await session.commit()
        yield session
    await engine.dispose()


ALL_IDS = "A1,A2,A3,A4,A5,A6,A7"


async def _pages(service: InquireService, page_size: int):
    """逐页取全量结果（页数按 7 条记录估算）"""
    out = []
    for number in range(1, 5):
        page = PaginationParams(number, page_size, (number - 1) * page_size)
        data = await service.search(page=page, query_id=ALL_IDS)
        out.append((data["total"], [i["LOTID"] for i in data["items"]]))
    return out


async def test_chunked_search_matches_single_query(db, monkeypatch):
    single = await _pages(InquireService(db), page_size=2)

    monkeypatch.setattr(settings, "INQUIRY_ID_CHUNK_SIZE", 2)
    chunked = await _pages(InquireService(db), page_size=2)

    assert chunked == single
    # 日期降序、NULL 最后、同日 LOTID 升序
    assert single[0] == (7, ["A4", "A2"])
    assert single[1] == (7, ["A3", "A5"])
    assert single[2] == (7, ["A1", "A6"])
    assert single[3] == (7, ["A7"])


async def test_chunked_search_keeps_other_filters(db, monkeypatch):
    monkeypatch.setattr(settings, "INQUIRY_ID_CHUNK_SIZE", 2)
    page = PaginationParams(1, 50, 0)
    data = await InquireService(db).search(page=page, query_id=ALL_IDS, station="ICT")
    assert [i["LOTID"] for i in data["items"]] == ["A4", "A2", "A5", "A1", "A6", "A7"]


async def test_chunked_all_paths_dedupes(db, monkeypatch):
    monkeypatch.setattr(settings, "INQUIRY_ID_CHUNK_SIZE", 1)
    paths = await InquireService(db).all_paths(query_id="A1,A2,A3,A4")
    assert paths == [A_LOG, B_JPG, C_LOG]


async def test_id_limit_raises_400(db, monkeypatch):
    monkeypatch.setattr(settings, "INQUIRY_MAX_IDS", 2)
    with pytest.raises(BusinessException) as exc:
        await InquireService(db).search(
            page=PaginationParams(1, 50, 0), query_id="A1,A2,A3")
    assert exc.value.status_code == 400


async def test_all_paths_id_limit_raises_400(db, monkeypatch):
    monkeypatch.setattr(settings, "INQUIRY_MAX_IDS", 2)
    with pytest.raises(BusinessException) as exc:
        await InquireService(db).all_paths(query_id="A1,A2,A3")
    assert exc.value.status_code == 400


def test_parse_file_utf8_with_bom():
    data = "\ufeffA1\r\nA2\r\n".encode("utf-8")
    assert parse_id_file_bytes(data) == ["A1", "A2"]


def test_parse_file_gbk():
    data = "批次A1\r\n批次A2\r\n".encode("gbk")
    assert parse_id_file_bytes(data) == ["批次A1", "批次A2"]


def test_parse_file_separators_and_dedupe():
    data = b"A1;A2 A3\nA4,A1\n\n"
    assert parse_id_file_bytes(data) == ["A1", "A2", "A3", "A4"]


def test_parse_file_empty_raises_400():
    with pytest.raises(BusinessException) as exc:
        parse_id_file_bytes(b"  \r\n , ;\t")
    assert exc.value.status_code == 400


def test_parse_file_id_limit_raises_400(monkeypatch):
    monkeypatch.setattr(settings, "INQUIRY_MAX_IDS", 2)
    with pytest.raises(BusinessException) as exc:
        parse_id_file_bytes(b"A1\nA2\nA3\n")
    assert exc.value.status_code == 400


def _upload(name: str, data: bytes) -> UploadFile:
    return UploadFile(file=BytesIO(data), filename=name)


async def test_parse_endpoint_rejects_bad_suffix():
    with pytest.raises(BusinessException) as exc:
        await parse_ids_file(
            file=_upload("ids.xlsx", b"A1"), user=SimpleNamespace())
    assert exc.value.status_code == 400


async def test_parse_endpoint_rejects_oversize(monkeypatch):
    monkeypatch.setattr(settings, "INQUIRY_ID_FILE_MAX_MB", 0)
    with pytest.raises(BusinessException) as exc:
        await parse_ids_file(
            file=_upload("ids.txt", b"A1"), user=SimpleNamespace())
    assert exc.value.status_code == 400


async def test_parse_endpoint_returns_ids():
    resp = await parse_ids_file(
        file=_upload("ids.txt", b"A1\nA2\nA1\n"), user=SimpleNamespace())
    assert resp.code == 200
    assert resp.data.ids == ["A1", "A2"]
    assert resp.data.count == 2


async def test_post_search_uses_body_pagination(db):
    resp = await search_inquiries_post(
        req=InquirySearchRequest(id=ALL_IDS, page_number=2, page_size=2),
        user=SimpleNamespace(),
        service=InquireService(db),
    )
    assert resp.data["total"] == 7
    assert [i["LOTID"] for i in resp.data["items"]] == ["A3", "A5"]
