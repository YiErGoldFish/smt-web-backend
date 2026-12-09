"""Private image filesystem operations; never remove files before DB deletion commit."""
import asyncio
import logging
from datetime import timedelta, timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

from app.schemas.exception import BusinessException

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000
FORMATS = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png"), "WEBP": ("image/webp", ".webp")}
logger = logging.getLogger(__name__)


def image_error(status, message):
    key = "IMAGE_TOO_LARGE" if status == 413 else "VALIDATION_ERROR"
    raise BusinessException(status, message, data={"error_key": key}, status_code=status)


def decode_image(path):
    try:
        with Image.open(path) as image:
            if image.format not in FORMATS:
                image_error(400, "仅允许真实 JPEG、PNG、WebP 图片")
            width, height = image.size
            if width * height > MAX_PIXELS:
                image_error(413, "解码后图片不能超过 4000 万像素")
            if getattr(image, "n_frames", 1) != 1:
                image_error(400, "请上传单帧静态图片")
            content_type, extension = FORMATS[image.format]
            image.verify()
        # verify() alone does not fully decompress pixel data.
        with Image.open(path) as image:
            image.load()
        return width, height, content_type, extension
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        image_error(413, "图片像素超过上限")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        image_error(400, "图片无法完整解码")


async def receive_image(upload, root: Path):
    root.mkdir(parents=True, exist_ok=True)
    identifier = "img_" + uuid4().hex
    temp = root / (".upload_" + uuid4().hex + ".part")
    final = None
    try:
        total = 0
        # UploadFile.read is asynchronous; each bounded write is at most 256 KiB.
        # No DB session/transaction is held while receiving or decoding.
        with temp.open("xb") as output:
            while True:
                chunk = await upload.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    image_error(413, "图片文件不能超过 10 MiB")
                output.write(chunk)
        if not total:
            image_error(400, "图片文件为空")
        decode_task = asyncio.create_task(asyncio.to_thread(decode_image, temp))
        try:
            width, height, content_type, extension = await asyncio.shield(decode_task)
        except asyncio.CancelledError:
            # Windows cannot remove an open file: finish the decoder before cleanup.
            try:
                await decode_task
            except Exception:
                pass
            raise
        final = root / (identifier + extension)
        temp.replace(final)
        filename = (upload.filename or "image").replace("\\", "/").rsplit("/", 1)[-1].strip()[:255] or "image"
        return {"id": identifier, "storage_name": final.name, "filename": filename,
                "content_type": content_type, "size_bytes": total, "width": width, "height": height}
    except BaseException:
        temp.unlink(missing_ok=True)
        if final:
            final.unlink(missing_ok=True)
        raise


async def unlink_file(path: Path):
    try:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    except OSError:
        # The committed deleting state remains non-readable/non-referenceable.
        logger.warning("Check image file cleanup deferred: %s", path.name)


async def cleanup_orphans(root: Path, registered: set[str], now, retention_days: int):
    def clean():
        if not root.exists():
            return
        cutoff = (now.replace(tzinfo=timezone.utc) - timedelta(days=retention_days)).timestamp()
        for path in root.iterdir():
            if (path.name.startswith(".upload_") or path.name.startswith("img_")) and path.name not in registered:
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Check orphan cleanup deferred: %s", path.name)
    await asyncio.to_thread(clean)
