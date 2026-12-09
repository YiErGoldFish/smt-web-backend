"""Generate at Shanghai 07:00/19:00 and on startup; clean images independently."""
import asyncio
import time
import traceback
from datetime import timedelta

from loguru import logger
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.check_schedule import as_utc, next_generation_at, utc_now
from app.services.check_service import CheckService

_worker = None


async def _generate_tasks(service, now):
    while True:
        started = as_utc(now())
        timer = time.perf_counter()
        logger.info("Check generation started | started_at_utc={:%Y-%m-%dT%H:%M:%SZ}", started)
        try:
            result = await service.generate()
        except asyncio.CancelledError:
            logger.info("Check generation cancelled | duration={:.4f}s", time.perf_counter() - timer)
            raise
        except Exception as exc:
            generate_after = as_utc(now()) + timedelta(minutes=5)
            # 数据库异常原文可能包含 SQL 和参数，只保留类型及调用位置。
            stack = " > ".join(f"{frame.filename}:{frame.lineno}:{frame.name}" for frame in traceback.extract_tb(exc.__traceback__))
            logger.error("Check generation failed | duration={:.4f}s | error_type={} | retry_in=300s | next_run_utc={:%Y-%m-%dT%H:%M:%SZ} | stack={}",
                         time.perf_counter() - timer, type(exc).__name__, generate_after, stack)
        else:
            generate_after = next_generation_at(started)
            logger.info("Check generation finished | duration={:.4f}s | created_count={} | generation_checked_through={} | next_run_utc={:%Y-%m-%dT%H:%M:%SZ}",
                        time.perf_counter() - timer, result["created_count"], result["generation_checked_through"], generate_after)
            # 事务已提交后再投递开班提醒；失败只记日志，不影响生成节奏
            groups = result.get("new_tasks") or []
            factory = getattr(service, "session_factory", None)
            if groups and factory is not None:
                try:
                    from app.services.notification_service import notify_check_digest
                    await notify_check_digest(factory, groups)
                except Exception as exc:
                    logger.warning("Check digest notification failed | error_type={}", type(exc).__name__)
        await asyncio.sleep(max(0, (generate_after - as_utc(now())).total_seconds()))


async def _cleanup_images(service, interval):
    while True:
        timer = time.perf_counter()
        logger.info("Check image cleanup started")
        try:
            await service.cleanup_images()
        except asyncio.CancelledError:
            logger.info("Check image cleanup cancelled | duration={:.4f}s", time.perf_counter() - timer)
            raise
        except Exception as exc:
            stack = " > ".join(f"{frame.filename}:{frame.lineno}:{frame.name}" for frame in traceback.extract_tb(exc.__traceback__))
            logger.error("Check image cleanup failed | duration={:.4f}s | error_type={} | retry_in=300s | stack={}",
                         time.perf_counter() - timer, type(exc).__name__, stack)
            delay = 300
        else:
            delay = interval
            logger.info("Check image cleanup finished | duration={:.4f}s | next_run_in={}s", time.perf_counter() - timer, delay)
        await asyncio.sleep(delay)


async def run_worker(session_factory, *, cleanup_interval_seconds=24 * 3600, service_factory=CheckService, now=utc_now):
    service = service_factory(session_factory=session_factory)
    logger.info("Check worker started | timezone=Asia/Shanghai | batches=07:00,19:00 | cleanup_interval={}s", cleanup_interval_seconds)
    # 不用 asyncio.TaskGroup：部署机是 Python 3.10，TaskGroup 3.11 才有
    tasks = [
        asyncio.create_task(_generate_tasks(service, now), name="check-generation"),
        asyncio.create_task(_cleanup_images(service, cleanup_interval_seconds), name="check-image-cleanup"),
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("Check worker stopped")


def start_check_worker():
    global _worker
    if _worker is None or _worker.done():
        from app.core.config import settings
        from app.core.database import engine
        factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        _worker = asyncio.create_task(
            run_worker(factory, cleanup_interval_seconds=settings.CHECK_IMAGE_CLEANUP_INTERVAL_HOURS * 3600,
                       service_factory=lambda **kwargs: CheckService(
                           retention_days=settings.CHECK_IMAGE_RETENTION_DAYS, **kwargs)),
            name="check-task-generator")


async def stop_check_worker():
    global _worker
    if _worker is not None:
        _worker.cancel()
        await asyncio.gather(_worker, return_exceptions=True)
        _worker = None
