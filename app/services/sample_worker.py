"""Daily sample-expiry digest, run once at startup and then at the configured Shanghai hour.

Startup execution plus per-day dedupe in the notification layer makes restarts safe.
"""
import asyncio
import time
from datetime import timedelta

from loguru import logger
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.check_schedule import SHANGHAI, UTC, as_utc, utc_now
from app.services.notification_service import run_sample_expiry_digest

_worker = None


def next_daily_at(now, hour):
    local = as_utc(now).replace(tzinfo=UTC).astimezone(SHANGHAI)
    target = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=1)
    return as_utc(target)


async def _daily_digest(session_factory, hour, now):
    while True:
        # 启动即执行一次，之后每天固定时刻；dedupe 保证同一天最多一条
        timer = time.perf_counter()
        logger.info("Sample expiry digest started")
        failed = False
        try:
            sent = await run_sample_expiry_digest(session_factory)
        except asyncio.CancelledError:
            logger.info("Sample expiry digest cancelled | duration={:.4f}s", time.perf_counter() - timer)
            raise
        except Exception as exc:
            failed = True
            logger.error("Sample expiry digest failed | duration={:.4f}s | error_type={}",
                         time.perf_counter() - timer, type(exc).__name__)
        else:
            logger.info("Sample expiry digest finished | duration={:.4f}s | messages={}",
                        time.perf_counter() - timer, sent)
        # 失败时 5 分钟后重试，避免数据库短暂不可用导致当天提醒丢失
        target = next_daily_at(now(), hour)
        delay = 300 if failed else max(0, (target - as_utc(now())).total_seconds())
        await asyncio.sleep(delay)


async def run_worker(session_factory, *, hour=8, now=utc_now):
    logger.info("Sample expiry worker started | hour=Asia/Shanghai {:02d}:00", hour)
    await _daily_digest(session_factory, hour, now)
    logger.info("Sample expiry worker stopped")


def start_sample_worker():
    global _worker
    if _worker is None or _worker.done():
        from app.core.config import settings
        from app.core.database import engine
        factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        _worker = asyncio.create_task(
            run_worker(factory, hour=settings.SAMPLE_EXPIRY_NOTIFY_HOUR),
            name="sample-expiry-digest")


async def stop_sample_worker():
    global _worker
    if _worker is not None:
        _worker.cancel()
        await asyncio.gather(_worker, return_exceptions=True)
        _worker = None
