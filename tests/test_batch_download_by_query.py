"""一键全部下载（按查询条件打包）离线契约测试。

用 SQLite 内存库验证：
- InquireService.all_paths 与 search 同一套过滤条件，但不分页、去重去空白
- _stat_entries 失效文件跳过
- _dispatch_batch_download 空集合 404 / 小批量流式 / 超阈值 202 入队 / 活跃上限 400
不依赖 SQL Server；生产驱动行为（ODBC Driver 17 大文本绑定）需部署验证。
"""
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import settings  # noqa: E402
from app.dependencies.pagination import PaginationParams  # noqa: E402
from app.models.inquire_db import Inquire  # noqa: E402
from app.models.file_pack_job import FilePackJob  # noqa: E402
from app.routers.file_api import _dispatch_batch_download, _stat_entries  # noqa: E402
from app.schemas.exception import BusinessException  # noqa: E402
from app.services.inquire_service import InquireService  # noqa: E402
from app.services.file_pack_worker import _build_zip, unique_arcname  # noqa: E402

A_LOG = r"\\srv\share\a.log"
B_JPG = r"\\srv\share\b.jpg"
C_LOG = r"\\srv\share\c.log"


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            SQLModel.metadata.create_all,
            tables=[Inquire.__table__, FilePackJob.__table__],
        )
    # 与生产 get_db 一致：默认 expire_on_commit=True，
    # 覆盖 commit 后读过期属性触发 MissingGreenlet 的回归
    factory = async_sessionmaker(engine)
    async with factory() as session:
        rows = [
            Inquire(LOTID="A1", WORKDATE="20261108", WORKDATE_STD="20261108",
                    STATION="ICT", TYPE="LOG", NETPATH=A_LOG),
            # 同一文件挂在多条记录下：全量下载应去重
            Inquire(LOTID="A2", WORKDATE="20261109", WORKDATE_STD="20261109",
                    STATION="ICT", TYPE="LOG", NETPATH=A_LOG),
            # 定宽列尾随空格
            Inquire(LOTID="A3", WORKDATE="20261109", WORKDATE_STD="20261109",
                    STATION="FCT", TYPE="JPG", NETPATH=B_JPG + "   "),
            Inquire(LOTID="A4", WORKDATE="20261110", WORKDATE_STD="20261110",
                    STATION="ICT", TYPE="LOG", NETPATH=None),
            Inquire(LOTID="A5", WORKDATE="20261109", WORKDATE_STD="20261109",
                    STATION="ICT", TYPE="LOG", NETPATH="   "),
            Inquire(LOTID="A6", WORKDATE="20261107", WORKDATE_STD="20261107",
                    STATION="ICT", TYPE="LOG", NETPATH=C_LOG),
        ]
        session.add_all(rows)
        await session.commit()
        yield session
    await engine.dispose()


async def test_all_paths_no_filter_returns_full_deduped_set(db):
    paths = await InquireService(db).all_paths()
    assert paths == [A_LOG, B_JPG, C_LOG]


async def test_all_paths_station_filter(db):
    assert await InquireService(db).all_paths(station="FCT") == [B_JPG]


async def test_all_paths_date_normalization(db):
    paths = await InquireService(db).all_paths(btime="2026-11-09", etime="20261109")
    assert paths == [A_LOG, B_JPG]


async def test_all_paths_lotid_list(db):
    assert await InquireService(db).all_paths(query_id="A1,A6") == [A_LOG, C_LOG]


async def test_all_paths_independent_of_pagination(db):
    service = InquireService(db)
    page = await service.search(page=PaginationParams(1, 2, 0), station="ICT")
    assert len(page["items"]) == 2          # 页面只拿到一页
    assert page["total"] == 5
    paths = await service.all_paths(station="ICT")
    assert paths == [A_LOG, C_LOG]          # 下载拿到全部命中（去重后）


async def test_all_paths_invalid_date_raises(db):
    with pytest.raises(BusinessException):
        await InquireService(db).all_paths(btime="not-a-date")


def test_stat_entries_skips_missing_and_dirs(tmp_path):
    real = tmp_path / "a.txt"
    real.write_bytes(b"hello")
    folder = tmp_path / "sub"
    folder.mkdir()
    entries, total = _stat_entries([str(real), str(tmp_path / "gone.txt"), str(folder)])
    assert entries == [(real.resolve(), "a.txt")]
    assert total == 5


def test_stat_entries_dedupes_same_basename(tmp_path):
    d1, d2 = tmp_path / "s1", tmp_path / "s2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "same.csv").write_bytes(b"1")
    (d2 / "same.csv").write_bytes(b"22")
    entries, total = _stat_entries([str(d1 / "same.csv"), str(d2 / "same.csv")])
    assert [name for _, name in entries] == ["same.csv", "same (2).csv"]
    assert total == 3


def test_unique_arcname_no_extension():
    seen = {}
    assert unique_arcname("README", seen) == "README"
    assert unique_arcname("README", seen) == "README (2)"


def test_build_zip_renames_duplicates(tmp_path):
    d1, d2 = tmp_path / "s1", tmp_path / "s2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "same.csv").write_bytes(b"1")
    (d2 / "same.csv").write_bytes(b"22")
    dest = tmp_path / "out.zip"
    packed, skipped, _size = _build_zip(
        [str(d1 / "same.csv"), str(d2 / "same.csv")], dest, lambda p, s: None)
    assert (packed, skipped) == (2, 0)
    with zipfile.ZipFile(dest) as zf:
        assert zf.namelist() == ["same.csv", "same (2).csv"]
        assert zf.read("same (2).csv") == b"22"


async def test_dispatch_empty_404(db):
    user = SimpleNamespace(user_id="25003373")
    with pytest.raises(BusinessException) as exc:
        await _dispatch_batch_download([], 0, db, user)
    assert exc.value.status_code == 404


async def test_dispatch_small_streams(db, tmp_path):
    real = tmp_path / "a.txt"
    real.write_bytes(b"hello")
    user = SimpleNamespace(user_id="25003373")
    resp = await _dispatch_batch_download([(real, "a.txt")], 5, db, user)
    assert isinstance(resp, StreamingResponse)


async def test_dispatch_over_threshold_creates_job(db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BATCH_ASYNC_FILE_COUNT", 0)
    real = tmp_path / "a.txt"
    real.write_bytes(b"hello")
    user = SimpleNamespace(user_id="25003373")
    resp = await _dispatch_batch_download([(real, "a.txt")], 5, db, user)
    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 202
    body = json.loads(resp.body)
    job = await db.get(FilePackJob, body["data"]["job_id"])
    assert job.status == "pending"
    assert job.user_id == "25003373"
    assert job.total_files == 1
    assert job.total_bytes == 5
    assert json.loads(job.paths_json) == [str(real)]


async def test_dispatch_active_limit_400(db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BATCH_ASYNC_FILE_COUNT", 0)
    monkeypatch.setattr(settings, "PACK_JOB_MAX_ACTIVE", 0)
    real = tmp_path / "a.txt"
    real.write_bytes(b"hello")
    user = SimpleNamespace(user_id="25003373")
    with pytest.raises(BusinessException) as exc:
        await _dispatch_batch_download([(real, "a.txt")], 5, db, user)
    assert exc.value.status_code == 400