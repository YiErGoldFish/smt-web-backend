"""worker 生命周期回归：部署机为 Python 3.10，没有 asyncio.TaskGroup（3.11+），
曾导致 run_worker 启动即死、File_PackJob 永远 pending。
这里验证两个 worker 启动后持续存活、停止后干净收尾。
"""
import asyncio

import pytest

from app.services import check_worker, file_pack_worker


@pytest.fixture
def no_db(monkeypatch):
    async def _no_claim(*args):
        await asyncio.sleep(3600)

    async def _no_cleanup(*args):
        await asyncio.sleep(3600)

    monkeypatch.setattr(file_pack_worker, "_claim_next", _no_claim)
    monkeypatch.setattr(file_pack_worker, "_cleanup_once", _no_cleanup)
    monkeypatch.setattr(check_worker, "_generate_tasks", _no_claim)
    monkeypatch.setattr(check_worker, "_cleanup_images", _no_cleanup)


async def test_file_pack_worker_stays_alive(no_db):
    file_pack_worker.start_file_pack_worker()
    await asyncio.sleep(0.2)
    assert file_pack_worker._worker is not None
    assert not file_pack_worker._worker.done(), "worker 启动即死（检查是否用了 3.11+ 的 TaskGroup）"
    await file_pack_worker.stop_file_pack_worker()
    assert file_pack_worker._worker is None


async def test_check_worker_stays_alive(no_db):
    check_worker.start_check_worker()
    await asyncio.sleep(0.2)
    assert check_worker._worker is not None
    assert not check_worker._worker.done(), "worker 启动即死（检查是否用了 3.11+ 的 TaskGroup）"
    await check_worker.stop_check_worker()
    assert check_worker._worker is None