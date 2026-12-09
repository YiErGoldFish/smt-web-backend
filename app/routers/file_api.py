"""
文件资源路由（/api/v1/files）
=============================
RESTful 约定：
- 文件访问/下载从旧项目 /line/inquire/file 独立为 files 资源
- 批量下载是对文件集合的导出动作，用 POST /files/batch-download 表达
- markdown 内容读取（旧 /common/file/get_markdown）归入 files 资源
"""
import asyncio
import json
import mimetypes
import queue
import stat
import threading
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from sqlalchemy import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.response import ApiResponse, success
from app.core.storage import FILE_JOBS_DIR, MARKDOWN_DIR
from app.dependencies.auth import CurrentUser
from app.dependencies.db import get_db
from app.dependencies.permissions import require_module
from app.models.file_pack_job import FilePackJob
from app.models.message_db import db_now
from app.schemas.inquire import BatchDownloadRequest, BatchDownloadByQueryRequest, PackJobStatus
from app.schemas.exception import BusinessException, ErrorCode
from app.services.inquire_service import InquireService
from app.services.file_pack_worker import unique_arcname

file_api = APIRouter(
    prefix="/api/v1/files",
    tags=["Files"],
)


def _resolve_download_path(path: str) -> Path:
    file_path = Path(path).resolve()
    check_dir = (Path(__file__).resolve().parents[2] / "storage" / "check").resolve()
    # Check 私有资源必须经鉴权接口访问。
    if file_path.is_relative_to(check_dir):
        raise BusinessException(
            code=ErrorCode.FORBIDDEN,
            message="禁止通过通用文件接口访问 Check 私有资源",
            status_code=403,
        )
    return file_path


@file_api.get("")
async def get_file(
    path: str = Query(..., description="网络文件路径（支持 UNC 路径）"),
    download: bool = Query(True, description="true=附件下载，false=在线预览"),
    user: CurrentUser = Depends(require_module("inquire", 1)),
):
    """
    访问/下载单个文件（替代旧项目 /line/inquire/file）
    - 自动检测 MIME 类型；download=true 时以附件形式返回
    - 文件名使用 RFC 5987 编码，支持中文及特殊字符
    """
    file_path = _resolve_download_path(path)
    if not file_path.is_file():
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"文件不存在: {path}",
            status_code=404,
        )
    # 定宽列带来的尾随空格不能进文件名：NTFS 不接受以空格结尾的文件名，
    # 浏览器会逐个替换成分隔符，下载下来就是一长串横线。真实路径仍用 file_path 原样读取。
    filename = file_path.name.strip()
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if download:
        # 只保留 RFC 5987 的 filename*：NETPATH 是 nvarchar，中文文件名直接拼进
        # filename="..." 会让 Starlette 按 latin-1 编码响应头时抛 UnicodeEncodeError（整个响应 500，
        # 而预览分支不带这个头所以看不出问题）。quote 后是纯 ASCII，各浏览器都认 filename*。
        encoded_name = quote(filename)
        return FileResponse(
            file_path,
            media_type=media_type,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            },
        )
    return FileResponse(file_path, media_type=media_type)


class _ZipStreamSink:
    """zipfile 的流式输出槽：把写出的分块推入队列供响应迭代器消费。

    故意不实现 tell/seek：zipfile 探测到输出不可寻址后会自动切换到
    data-descriptor 模式（流式写），不会回 seek 补写本地文件头，
    因此可以边压缩边下发，无需把整个 ZIP 缓冲在内存里。
    """

    def __init__(self, q: "queue.Queue"):
        self._q = q

    def write(self, data):
        self._q.put(bytes(data))
        return len(data)

    def flush(self):
        pass

    def close(self):
        pass


def _iter_zip_chunks(entries):
    """后台线程打包、响应迭代器取块，实现"边打包边下发"。

    :param entries: (源文件 Path, zip 内 arcname) 列表
    """
    q: "queue.Queue" = queue.Queue(maxsize=32)

    def build():
        sink = _ZipStreamSink(q)
        try:
            with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as zf:
                for path, arcname in entries:
                    zf.write(path, arcname=arcname)
        except Exception as exc:  # 打包中途失败：把异常传给消费端
            q.put(exc)
        finally:
            q.put(None)  # 结束哨兵，保证消费端一定能退出

    threading.Thread(target=build, daemon=True).start()
    while True:
        item = q.get()
        if item is None:
            break
        if isinstance(item, Exception):
            raise item
        yield item


def _stat_entries(paths: list[str]) -> tuple[list, int]:
    """stat 校验源路径：单个文件失效跳过不中断，与旧项目行为一致。
    :return: (有效 (Path, arcname) 列表, 源文件总字节数)
    """
    entries = []
    total_bytes = 0
    seen: dict = {}
    for raw_path in paths:
        try:
            file_path = _resolve_download_path(raw_path)
            st = file_path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        entries.append((file_path, unique_arcname(file_path.name.strip(), seen)))
        total_bytes += st.st_size
    return entries, total_bytes


async def _dispatch_batch_download(entries: list, total_bytes: int, db: AsyncSession, user):
    """校验通过的下载集合 → 小批量流式 ZIP / 超阈值转后台打包任务。
    打包一旦开始就无法再改状态码，空集合必须在流开始前 404。
    """
    if not entries:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message="没有可下载的文件",
            status_code=404,
        )
    filename = f"batch_files_{datetime.now().strftime('%Y%m%d%H%M%S')}.zip"

    if (len(entries) > settings.BATCH_ASYNC_FILE_COUNT
            or total_bytes > settings.BATCH_ASYNC_TOTAL_MB * 1024 * 1024):
        active = (await db.execute(
            select(func.count()).select_from(FilePackJob).where(
                FilePackJob.user_id == user.user_id,
                FilePackJob.status.in_(["pending", "packing"]),
            )
        )).scalar() or 0
        if active >= settings.PACK_JOB_MAX_ACTIVE:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="您已有打包任务正在进行，请等待完成后再试",
                status_code=400,
            )
        job = FilePackJob(
            id=uuid.uuid4().hex,
            user_id=user.user_id,
            status="pending",
            paths_json=json.dumps([str(p) for p, _ in entries], ensure_ascii=False),
            total_files=len(entries),
            total_bytes=total_bytes,
            zip_name=filename,
            created_at=db_now(),
        )
        db.add(job)
        # commit 后实例属性过期，异步会话里再读会触发同步懒加载（MissingGreenlet），
        # 响应所需值必须在 commit 前取出
        job_id, job_files, job_bytes = job.id, job.total_files, job.total_bytes
        await db.commit()
        return JSONResponse(
            status_code=202,
            content={
                "code": 202,
                "message": "已转后台打包，完成后将在消息中心通知您下载",
                "data": {"job_id": job_id, "total_files": job_files, "total_bytes": job_bytes},
            },
        )

    return StreamingResponse(
        _iter_zip_chunks(entries),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@file_api.post("/batch-download")
async def batch_download(
    req: BatchDownloadRequest,
    user: CurrentUser = Depends(require_module("inquire", 2)),
    db: AsyncSession = Depends(get_db),
):
    """
    批量下载（替代旧项目 /line/inquire/batch-download）
    - 小批量：增量流式返回 ZIP，边压缩边下发，不在内存中缓冲整包
    - 超阈值（文件数/总大小）：转后台打包任务，202 返回 job_id，
      完成后消息中心通知，产物经 /files/jobs/{id}/download 获取
    - 单个文件失败跳过不中断
    """
    # UNC stat 可能很慢（千级文件可达数十秒），放线程里避免阻塞事件循环
    entries, total_bytes = await asyncio.to_thread(_stat_entries, req.paths)
    return await _dispatch_batch_download(entries, total_bytes, db, user)


@file_api.post("/batch-download-by-query")
async def batch_download_by_query(
    req: BatchDownloadByQueryRequest,
    user: CurrentUser = Depends(require_module("inquire", 2)),
    db: AsyncSession = Depends(get_db),
    service: InquireService = Depends(),
):
    """
    一键全部下载：按查询条件打包全部命中记录的文件（不分页）。
    条件与 GET /inquiries 完全一致，后端一次查全量路径，
    下载范围与查询结果严格一致，不受前端当前页/每页条数影响。
    后续流程与 batch-download 相同：小批量流式、超阈值转后台任务。
    """
    paths = await service.all_paths(
        query_id=req.id, btime=req.btime, etime=req.etime,
        station=req.station, file_type=req.type,
    )
    entries, total_bytes = await asyncio.to_thread(_stat_entries, paths)
    return await _dispatch_batch_download(entries, total_bytes, db, user)


async def _get_owned_job(db: AsyncSession, job_id: str, user: CurrentUser) -> FilePackJob:
    """按 ID 取任务并校验归属。非本人任务一律 404，不泄露任务存在性。"""
    job = await db.get(FilePackJob, job_id) if len(job_id) == 32 else None
    if job is None or job.user_id != user.user_id:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message="打包任务不存在",
            status_code=404,
        )
    return job


@file_api.get("/jobs/{job_id}", response_model=ApiResponse[PackJobStatus])
async def get_pack_job(
    job_id: str,
    user: CurrentUser = Depends(require_module("inquire", 1)),
    db: AsyncSession = Depends(get_db),
):
    """查询打包任务状态与进度（仅发起人）"""
    job = await _get_owned_job(db, job_id, user)
    return success(data=PackJobStatus(
        job_id=job.id,
        status=job.status,
        total_files=job.total_files,
        packed_files=job.packed_files,
        skipped_files=job.skipped_files,
        total_bytes=job.total_bytes,
        zip_name=job.zip_name,
        zip_size=job.zip_size,
        error=job.error,
        created_at=job.created_at,
        ready_at=job.ready_at,
        expires_at=job.expires_at,
    ))


@file_api.get("/jobs/{job_id}/download")
async def download_pack_job(
    job_id: str,
    user: CurrentUser = Depends(require_module("inquire", 2)),
    db: AsyncSession = Depends(get_db),
):
    """
    下载打包产物（仅发起人，ID 不可猜）。
    产物保留至 TTL 到期，期间可重复下载（中断后可续载），不随下载删除。
    """
    job = await _get_owned_job(db, job_id, user)
    if job.status in ("pending", "packing"):
        raise BusinessException(code=409, message="打包尚未完成，请稍候再试", status_code=409)
    if job.status == "failed":
        raise BusinessException(code=410, message=f"打包失败：{job.error or '未知错误'}", status_code=410)
    zip_path = FILE_JOBS_DIR / f"{job.id}.zip"
    if not zip_path.is_file():
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message="打包文件已过期清理，请重新发起下载",
            status_code=404,
        )
    return FileResponse(zip_path, media_type="application/zip", filename=job.zip_name)


@file_api.get("/markdown/{name}")
async def get_markdown(name: str):
    """
    读取 Markdown 内容（替代旧 GET /common/file/get_markdown/<filename>）
    - name 不含 .md 后缀；读取 static/markdown/{name}.md
    - 仅允许简单文件名，防止路径穿越
    """
    if not name.replace("-", "").replace("_", "").isalnum():
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="非法文件名",
            status_code=400,
        )
    md_path = MARKDOWN_DIR / f"{name}.md"
    if not md_path.is_file():
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"文档不存在: {name}",
            status_code=404,
        )
    return success(data=md_path.read_text(encoding="utf-8"))
