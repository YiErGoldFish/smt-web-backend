"""
批量打包后台 worker
==================
消费 File_PackJob 队列：原子抢占 pending 任务 → 线程内打包 ZIP 落盘 →
条件回写 ready/failed → 消息中心通知发起人。同时挂 TTL 清理循环。

多进程安全（uvicorn 多 worker 各自运行一份）：
- 抢占靠 UPDATE TOP(1) ... WHERE status='pending' 的单语句原子性；
- 每次抢占生成 worker_token，进度/完成回写都带 token 条件，
  心跳超时被回收的旧 worker 无法覆盖新 worker 的结果；
- 临时文件按 {job_id}.{token前8位}.part 命名，回收/重打包互不踩踏。
"""
import asyncio
import json
import os
import time
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.core.storage import FILE_JOBS_DIR
from app.models.file_pack_job import FilePackJob
from app.models.message_db import db_now
from app.services.message_service import MessageService

_POLL_SECONDS = 10         # 队列空转轮询间隔
_CLEANUP_SECONDS = 600     # TTL 清理周期
_STALE_MINUTES = 60        # packing 心跳超过该时长视为 worker 已死，回收重排
_PROGRESS_SECONDS = 2.0    # 打包线程进度回写节流
_ORPHAN_HOURS = 2          # 无主产物文件的清理门槛


def _remove_job_files(job_id: str):
    """删除某任务的全部产物（成品与临时文件）。Windows 下被下载占用的
    文件删除会失败，留给孤儿清扫下轮重试。"""
    for f in FILE_JOBS_DIR.glob(f"{job_id}.*"):
        try:
            f.unlink()
        except OSError:
            pass


def unique_arcname(name: str, seen: dict) -> str:
    """不同目录下的源文件可能同名，zip 内重名条目解压时会互相覆盖，
    第 2 个起追加序号：a.csv → a (2).csv。流式与后台打包共用。"""
    count = seen.get(name, 0) + 1
    seen[name] = count
    if count == 1:
        return name
    stem, dot, ext = name.rpartition(".")
    return f"{stem} ({count}){dot}{ext}" if dot else f"{name} ({count})"


def _unlink_quietly(path: Path):
    """Windows 下文件可能被占用（如进程正被热重载杀死），删不掉就留给孤儿清扫，
    不能让清理失败挡住任务状态回写。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _build_zip(paths: list[str], dest: Path, progress) -> tuple[int, int, int]:
    """同步打包（跑在线程里）。单个文件失效跳过不中断，与流式接口行为一致。
    :return: (packed, skipped, zip_size)
    """
    packed = skipped = 0
    seen: dict = {}
    last_report = time.monotonic()
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for raw in paths:
            try:
                p = Path(raw)
                if p.is_file():
                    zf.write(p, arcname=unique_arcname(p.name.strip(), seen))
                    packed += 1
                else:
                    skipped += 1
            except OSError:
                skipped += 1
            now = time.monotonic()
            if now - last_report >= _PROGRESS_SECONDS:
                progress(packed, skipped)
                last_report = now
    if packed == 0:
        raise ValueError("没有可下载的文件（源文件可能已被删除）")
    return packed, skipped, dest.stat().st_size


async def _claim_next(factory) -> tuple[str, str] | None:
    """原子抢占一个 pending 任务，返回 (job_id, worker_token)。"""
    token = uuid.uuid4().hex
    now = db_now()
    async with factory() as db:
        result = await db.execute(
            update(FilePackJob)
            .prefix_with("TOP (1)")
            .where(FilePackJob.status == "pending")
            .values(status="packing", worker_token=token, started_at=now, heartbeat_at=now)
        )
        await db.commit()
        if result.rowcount == 0:
            return None
        job_id = (await db.execute(
            select(FilePackJob.id).where(FilePackJob.worker_token == token)
        )).scalar_one()
        return job_id, token


async def _update_progress(factory, job_id: str, token: str, packed: int, skipped: int):
    try:
        async with factory() as db:
            await db.execute(
                update(FilePackJob)
                .where(FilePackJob.id == job_id, FilePackJob.worker_token == token,
                       FilePackJob.status == "packing")
                .values(packed_files=packed, skipped_files=skipped, heartbeat_at=db_now())
            )
            await db.commit()
    except Exception as exc:
        logger.warning(f"打包进度回写失败（不影响打包）: {type(exc).__name__}: {exc}")


async def _notify(factory, user_id: str, title: str, content: str, job_id: str | None):
    """完成/失败通知。失败只记日志：任务状态已落库，轮询仍能看到结果。"""
    try:
        async with factory() as db:
            await MessageService(db).system_to_user(
                user_id=user_id,
                title=title,
                content=content,
                msg_type="file_pack",
                ref_type="file_pack" if job_id else None,
                ref_id=job_id,
            )
    except Exception as exc:
        logger.error(f"打包结果通知写入失败: {type(exc).__name__}: {exc}")


async def _process_job(factory, job_id: str, token: str):
    async with factory() as db:
        job = await db.get(FilePackJob, job_id)
        if job is None or job.worker_token != token or job.status != "packing":
            return
        user_id = job.user_id
        zip_name = job.zip_name
        total_files = job.total_files
        paths = json.loads(job.paths_json)

    part_path = FILE_JOBS_DIR / f"{job_id}.{token[:8]}.part"
    final_path = FILE_JOBS_DIR / f"{job_id}.zip"
    loop = asyncio.get_running_loop()

    def progress(packed: int, skipped: int):
        # 线程 → 事件循环的fire-and-forget，协程内部自捕获异常
        asyncio.run_coroutine_threadsafe(
            _update_progress(factory, job_id, token, packed, skipped), loop)

    ttl = timedelta(hours=settings.PACK_JOB_TTL_HOURS)
    try:
        packed, skipped, zip_size = await asyncio.to_thread(_build_zip, paths, part_path, progress)
        os.replace(part_path, final_path)
    except asyncio.CancelledError:
        _unlink_quietly(part_path)
        raise
    except Exception as exc:
        _unlink_quietly(part_path)
        error = f"{type(exc).__name__}: {exc}"[:500]
        logger.error(f"打包任务失败 | job_id={job_id} | {error}")
        async with factory() as db:
            await db.execute(
                update(FilePackJob)
                .where(FilePackJob.id == job_id, FilePackJob.worker_token == token)
                .values(status="failed", error=error, expires_at=db_now() + ttl)
            )
            await db.commit()
        await _notify(factory, user_id, "批量打包失败",
                      f"您发起的批量下载打包失败：{error}\n请重新发起下载，若反复失败请联系管理员。", None)
        return

    now = db_now()
    async with factory() as db:
        result = await db.execute(
            update(FilePackJob)
            .where(FilePackJob.id == job_id, FilePackJob.worker_token == token,
                   FilePackJob.status == "packing")
            .values(status="ready", packed_files=packed, skipped_files=skipped,
                    zip_size=zip_size, ready_at=now, expires_at=now + ttl, heartbeat_at=now)
        )
        await db.commit()
        if result.rowcount == 0:
            # 任务已被回收/清理（如心跳超时重排），丢弃本次产物
            _unlink_quietly(final_path)
            return

    size_mb = zip_size / (1024 * 1024)
    skipped_note = f"，{skipped} 个已失效跳过" if skipped else ""
    await _notify(
        factory, user_id, "批量打包完成",
        f"您发起的批量下载已打包完成：请求 {total_files} 个文件，成功 {packed} 个{skipped_note}，"
        f"压缩包 {size_mb:.1f} MB。\n点击下方「下载打包文件」获取，文件保留 {settings.PACK_JOB_TTL_HOURS} 小时，过期自动清理。",
        job_id,
    )
    logger.info(f"打包任务完成 | job_id={job_id} | packed={packed} | skipped={skipped} | zip_size={zip_size}")


async def _pack_loop(factory):
    while True:
        try:
            claimed = await _claim_next(factory)
            if claimed:
                await _process_job(factory, *claimed)
                continue  # 队列有积压时不空转，尽快消费
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(f"打包 worker 轮询异常: {type(exc).__name__}: {exc}")
        await asyncio.sleep(_POLL_SECONDS)


async def _cleanup_once(factory):
    now = db_now()
    ttl = timedelta(hours=settings.PACK_JOB_TTL_HOURS)
    async with factory() as db:
        # 到期产物（ready/failed 都写了 expires_at）与滞留的排队任务
        expired = (await db.execute(select(FilePackJob).where(or_(
            and_(FilePackJob.expires_at.is_not(None), FilePackJob.expires_at < now),
            and_(FilePackJob.status.in_(["pending", "packing"]), FilePackJob.created_at < now - ttl),
        )))).scalars().all()
        for job in expired:
            _remove_job_files(job.id)
            await db.delete(job)
        if expired:
            logger.info(f"打包任务 TTL 清理 | removed={len(expired)}")

        # 心跳超时的 packing 任务：worker 可能已崩溃，回收重排
        stale = (await db.execute(select(FilePackJob).where(
            FilePackJob.status == "packing",
            FilePackJob.heartbeat_at < now - timedelta(minutes=_STALE_MINUTES),
        ))).scalars().all()
        for job in stale:
            _remove_job_files(job.id)
            job.status = "pending"
            job.worker_token = None
            job.packed_files = 0
            job.skipped_files = 0
            job.started_at = None
            db.add(job)
        if stale:
            logger.info(f"打包任务心跳超时回收 | requeued={len(stale)}")
        await db.commit()

        # 孤儿产物清扫：文件还在但任务行已没了（如清理时文件被下载占用）
        live_ids = set((await db.execute(select(FilePackJob.id))).scalars().all())

    def sweep():
        cutoff = time.time() - _ORPHAN_HOURS * 3600
        for f in FILE_JOBS_DIR.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < cutoff and f.name.split(".")[0] not in live_ids:
                    f.unlink()
            except OSError:
                pass

    await asyncio.to_thread(sweep)


async def _cleanup_loop(factory):
    while True:
        try:
            await _cleanup_once(factory)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(f"打包清理循环异常: {type(exc).__name__}: {exc}")
        await asyncio.sleep(_CLEANUP_SECONDS)


async def run_worker(session_factory):
    logger.info("File pack worker started | poll={}s | cleanup={}s | ttl={}h",
                _POLL_SECONDS, _CLEANUP_SECONDS, settings.PACK_JOB_TTL_HOURS)
    # 不用 asyncio.TaskGroup：部署机是 Python 3.10，TaskGroup 3.11 才有，
    # 之前导致 worker 启动即死、任务永远 pending
    tasks = [
        asyncio.create_task(_pack_loop(session_factory), name="file-pack"),
        asyncio.create_task(_cleanup_loop(session_factory), name="file-pack-cleanup"),
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("File pack worker stopped")


_worker = None


def start_file_pack_worker():
    global _worker
    if _worker is None or _worker.done():
        from app.core.database import engine
        factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        _worker = asyncio.create_task(run_worker(factory), name="file-pack-worker")


async def stop_file_pack_worker():
    global _worker
    if _worker is not None:
        _worker.cancel()
        await asyncio.gather(_worker, return_exceptions=True)
        _worker = None