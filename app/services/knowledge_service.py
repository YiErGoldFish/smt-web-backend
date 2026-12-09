"""
知识库服务层
============
提供 /api/v1/knowledge 资源的业务逻辑。

存储方案：
- 元数据：SQL Server 表 Knowledge_Information（旧项目沿用，见 app/models/knowledge_db.py）
- 文件实体：storage/knowledge/files/{ID}_{原始文件名}（含原始文件名，方便磁盘识别）
  兼容旧命名：纯 {ID} 文件仍可正常下载/删除
- 上传分片：storage/knowledge/temp/{fileId}/N.part（fileId 为前端生成的临时 UUID）

表 ID 为非自增主键，写入时取 MAX(ID)+1，并用进程内锁串行化分配
（单进程部署；并发写冲突由数据库主键约束兜底）。
"""
import asyncio
import shutil
import uuid
from datetime import datetime
from typing import Optional

from fastapi import Depends
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.datastructures import UploadFile

from app.core.logging import logger
from app.core.storage import KNOWLEDGE_FILES_DIR, KNOWLEDGE_TEMP_DIR
from app.dependencies.db import get_db
from app.models.knowledge_db import KnowledgeInformation
from app.schemas.exception import BusinessException, ErrorCode
from app.schemas.knowledge import ChunkCompleteRequest

# 表 ID 分配互斥锁（MAX(ID)+1 非自增，串行化避免并发取到同一 ID）
_id_lock = asyncio.Lock()

# 后台任务跟踪集合（用于应用关闭时清理）
_background_tasks: set[asyncio.Task] = set()

# 表字段长度上限（与 Knowledge_Information 建表脚本一致）
_FILENAME_MAX = 30
_SECTION_MAX = 8
_USERNAME_MAX = 10
_CLASS_MAX = 30


def format_file_size(size: int) -> str:
    """文件大小格式化为 ≤6 字符的展示字符串（沿用旧表 FileSize nvarchar(6) 契约）
    支持 GB/MB/KB/B；100 以上自动去掉小数位，保证单位不被截断（"1000MB" 而非 "1000.0"）"""
    if size >= 1024 * 1024 * 1024:
        return _fit_size(size / 1024 / 1024 / 1024, "GB")
    if size >= 1024 * 1024:
        return _fit_size(size / 1024 / 1024, "MB")
    if size >= 1024:
        return f"{size / 1024:.0f}KB"
    return f"{size}B"


def _fit_size(value: float, unit: str) -> str:
    """一位小数优先，超出 6 字符则取整（如 1000.0MB → 1000MB）"""
    text = f"{value:.1f}{unit}"
    return text if len(text) <= 6 else f"{value:.0f}{unit}"


def _filetype(filename: str) -> str:
    """从文件名提取后缀（旧表 FileType 语义：知识文件后缀）"""
    return filename.rsplit(".", 1)[-1].lower()[:10] if "." in filename else ""


def _make_filename(file_id: int, filename: str) -> str:
    """生成磁盘文件名：{ID}_{原始文件名}"""
    return f"{file_id}_{filename}"


def _resolve_file(file_id: int) -> 'Path | None':
    """按 file_id 查找知识文件（兼容新旧命名）
    新命名：{ID}_{filename}  旧命名：{ID}（纯数字）
    返回匹配的文件 Path，找不到返回 None"""
    if not KNOWLEDGE_FILES_DIR.exists():
        return None
    # 先查新命名模式（glob 匹配 {ID}_*）
    matches = list(KNOWLEDGE_FILES_DIR.glob(f"{file_id}_*"))
    if matches:
        return matches[0]
    # 兼容旧命名（纯数字文件名）
    legacy = KNOWLEDGE_FILES_DIR / str(file_id)
    if legacy.exists():
        return legacy
    return None


class KnowledgeService:
    """知识库文件管理：列表/上传/分片合并/下载/删除/用量统计（元数据读写 Knowledge_Information 表）"""

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    async def _delayed_delete(self, target, file_id: int):
        """后台延迟删除：等待文件句柄释放后重试删除
        
        Args:
            target: 文件路径 (Path 对象)
            file_id: 文件 ID（用于日志记录）
        """
        import logging
        logger = logging.getLogger(__name__)
        
        try:
            # 等待 5 秒让浏览器完全释放文件句柄
            await asyncio.wait_for(asyncio.sleep(5), timeout=6.0)
            
            max_retries = 5
            for attempt in range(max_retries):
                try:
                    if target.exists():
                        target.unlink()
                        logger.info(f"后台删除成功: {target} (file_id={file_id})")
                    return
                except PermissionError:
                    if attempt < max_retries - 1:
                        # 使用 wait_for 包装 sleep，支持取消
                        try:
                            await asyncio.wait_for(asyncio.sleep(2), timeout=2.5)
                        except asyncio.CancelledError:
                            logger.warning(f"后台删除任务被取消: {target} (file_id={file_id})")
                            raise
                    else:
                        logger.error(f"后台删除失败（已重试 {max_retries} 次）: {target} (file_id={file_id})")
                        return
                except FileNotFoundError:
                    # 文件已被删除，无需处理
                    return
        except asyncio.CancelledError:
            logger.warning(f"后台删除任务被取消: {target} (file_id={file_id})")
            raise
        except Exception as e:
            logger.error(f"后台删除异常: {target} (file_id={file_id}), error={e}")

    # ---------- 内部工具 ----------

    async def _validate_filename(self, filename: str, user: str) -> None:
        """校验文件名：非空、长度、非法字符、重复"""
        if not filename or not filename.strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="文件名不能为空",
                status_code=400,
            )
        if len(filename) > _FILENAME_MAX:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"文件名过长（上限 {_FILENAME_MAX} 字符）",
                status_code=400,
            )
        # Windows 文件名非法字符
        invalid_chars = set('/\\:*?"<>|')
        if any(c in invalid_chars for c in filename):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="文件名包含非法字符（/\\:*?\"<>|）",
                status_code=400,
            )
        # 重复检查：同一用户不允许上传同名文件
        existing = await self.db.execute(
            select(KnowledgeInformation).where(
                KnowledgeInformation.FileName == filename,
                KnowledgeInformation.USERID == user,
            )
        )
        if existing.scalar_one_or_none():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"文件名 '{filename}' 已存在（同一用户不允许重复上传同名文件）",
                status_code=400,
            )

    @staticmethod
    def _to_dict(row: KnowledgeInformation) -> dict:
        """表行 → 列表/详情响应结构（字段名沿用旧契约）"""
        return {
            "file_id": row.ID,
            "filename": row.FileName,
            "filetype": row.FileType,
            "user": row.USERID,
            "username": row.USERNAME,
            "section": row.SECTION,
            "file_class": row.CLASS,
            "size": row.FileSize,
            "upload_time": row.Date.strftime("%Y-%m-%d %H:%M:%S") if row.Date else None,
        }

    async def _get_or_404(self, file_id: int) -> KnowledgeInformation:
        row = await self.db.get(KnowledgeInformation, file_id)
        if row is None:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"知识文件不存在: {file_id}",
                status_code=404,
            )
        return row

    async def _insert_meta(self, filename: str, user: str, username: Optional[str],
                           section: Optional[str], file_class: Optional[str], size: int) -> int:
        """登记元数据并返回新分配的表 ID（MAX(ID)+1）"""
        async with _id_lock:
            result = await self.db.execute(select(func.max(KnowledgeInformation.ID)))
            next_id = (result.scalar() or 0) + 1
            row = KnowledgeInformation(
                ID=next_id,
                FileName=filename,
                FileType=_filetype(filename),
                USERID=user[:8],
                SECTION=(section or "")[:_SECTION_MAX] or None,
                Date=datetime.now(),
                FileSize=format_file_size(size),
                USERNAME=(username or "")[:_USERNAME_MAX] or None,
                CLASS=(file_class or "")[:_CLASS_MAX] or None,
            )
            self.db.add(row)
            await self.db.commit()
        return next_id

    async def _notify_uploaded(self, *, enabled: bool, file_id: int, filename: str,
                               section: Optional[str], user: str,
                               username: Optional[str], file_class: Optional[str]) -> None:
        """上传完成后的全科提醒（best-effort，失败只记日志）"""
        if not enabled or not section:
            return
        try:
            from app.services.notification_service import notify_knowledge_uploaded

            await notify_knowledge_uploaded(
                self.db,
                file_id=file_id,
                filename=filename,
                section=section,
                uploader_id=user,
                uploader_name=username,
                file_class=file_class,
            )
        except Exception as exc:
            logger.warning(f"知识库全科提醒写入失败: {type(exc).__name__}")

    # ---------- 列表与用量 ----------

    async def list_files(self, view_type: str, user_id: Optional[str], user_section: Optional[str],
                         page_number: int, page_size: int, keyword: Optional[str] = None) -> dict:
        """文件列表（替代旧 /tower/knowledge/getlist），附分页
        view_type 为查看视角（沿用旧系统契约）：
        - all      全部知识（不过滤）
        - section  本课知识（按登录用户课别过滤）
        - personal 个人上传知识（按登录用户工号过滤）
        keyword 按文件名模糊过滤（LIKE 通配符已转义，按字面匹配）
        """
        stmt = select(KnowledgeInformation)
        if view_type == "section":
            stmt = stmt.where(KnowledgeInformation.SECTION == user_section)
        elif view_type == "personal":
            stmt = stmt.where(KnowledgeInformation.USERID == user_id)
        elif view_type != "all":
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"type 参数无效：{view_type}（可选 all/section/personal）",
                status_code=400,
            )

        kw = (keyword or "").strip()
        if kw:
            stmt = stmt.where(KnowledgeInformation.FileName.contains(kw, autoescape=True))

        total = (await self.db.execute(
            select(func.count()).select_from(stmt.subquery())
        )).scalar() or 0

        stmt = stmt.order_by(KnowledgeInformation.Date.desc())
        stmt = stmt.offset((page_number - 1) * page_size).limit(page_size)
        rows = (await self.db.execute(stmt)).scalars().all()
        return {"total": total, "items": [self._to_dict(r) for r in rows]}

    async def get_usage(self, user: str) -> dict:
        """个人使用信息（替代旧 /tower/knowledge/getuserinformation）
        旧表 FileSize 为格式化字符串，无法精确累加，仅返回文件数"""
        count = (await self.db.execute(
            select(func.count(KnowledgeInformation.ID))
            .where(KnowledgeInformation.USERID == user)
        )).scalar() or 0
        return {"user": user, "file_count": count}

    # ---------- 上传 ----------

    async def upload_whole(self, file: UploadFile, user: str, username: Optional[str],
                           section: Optional[str], file_class: Optional[str],
                           notify_section: bool = False) -> dict:
        """整体上传（流式写入，支持最大 2GB 文件）"""
        filename = file.filename or "unnamed"
        await self._validate_filename(filename, user)

        # 先流式写入临时文件，获取实际大小（避免大文件占满内存）
        # 磁盘读写放线程池：UploadFile 暂存文件的 read 是同步阻塞 IO，
        # 直接在事件循环里跑会破坏 aioodbc 的 greenlet 上下文（MissingGreenlet）
        tmp_path = KNOWLEDGE_TEMP_DIR / f"upload-{uuid.uuid4().hex}"
        try:
            size = await asyncio.to_thread(self._dump_to_disk_sync, file, tmp_path)

            # 登记元数据，获取表 ID
            file_id = await self._insert_meta(filename, user, username, section, file_class, size)

            # 移动到最终位置（{ID}_{原始文件名}，方便磁盘识别）
            tmp_path.replace(KNOWLEDGE_FILES_DIR / _make_filename(file_id, filename))
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        await self._notify_uploaded(
            enabled=notify_section, file_id=file_id, filename=filename,
            section=section, user=user, username=username, file_class=file_class,
        )
        return {"file_id": file_id, "filename": filename, "size": format_file_size(size)}

    @staticmethod
    def _dump_to_disk_sync(file: UploadFile, dest_path) -> int:
        """同步流式写入磁盘（供 asyncio.to_thread 调用），返回字节数"""
        from app.core.config import settings
        max_bytes = settings.KNOWLEDGE_MAX_UPLOAD_MB * 1024 * 1024
        size = 0
        with open(dest_path, "wb") as f:
            while chunk := file.file.read(1024 * 1024):  # 1MB 块
                size += len(chunk)
                if size > max_bytes:
                    f.close()
                    dest_path.unlink(missing_ok=True)
                    raise BusinessException(
                        code=ErrorCode.PARAM_ERROR,
                        message=f"文件超过大小上限 {settings.KNOWLEDGE_MAX_UPLOAD_MB}MB",
                        status_code=400,
                    )
                f.write(chunk)
        return size

    async def upload_chunk(self, chunk_bytes: bytes, file_id: str,
                           chunk_index: int, total_chunks: int) -> dict:
        """保存单个分片（替代旧 /tower/knowledge/upload/chunk）；file_id 为前端生成的临时 UUID"""
        if not (0 <= chunk_index < total_chunks):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"分片序号越界: {chunk_index}/{total_chunks}",
                status_code=400,
            )
        chunk_dir = KNOWLEDGE_TEMP_DIR / file_id
        chunk_dir.mkdir(parents=True, exist_ok=True)
        (chunk_dir / f"{chunk_index}.part").write_bytes(chunk_bytes)
        return {"file_id": file_id, "chunk_index": chunk_index, "total_chunks": total_chunks}

    async def complete_chunks(self, file_id: str, payload: ChunkCompleteRequest,
                              user: str, username: Optional[str],
                              user_section: Optional[str] = None) -> dict:
        """
        合并分片并入库（替代旧 /tower/knowledge/merge）
        按序合并 → 登记元数据拿表 ID → 成品以 ID 命名落盘 → 清理临时分片
        上传人（user/username）由路由层从 Token 提取后传入
        """
        await self._validate_filename(payload.filename, user)
        chunk_dir = KNOWLEDGE_TEMP_DIR / file_id
        if not chunk_dir.exists():
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"分片不存在: {file_id}",
                status_code=404,
            )
        parts = {int(p.stem): p for p in chunk_dir.glob("*.part")}
        missing = [i for i in range(payload.total_chunks) if i not in parts]
        if missing:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"分片不完整，缺失序号: {missing}",
                status_code=400,
            )

        # 流式合并分片（线程池执行，避免同步磁盘 IO 阻塞事件循环）
        tmp_path = KNOWLEDGE_TEMP_DIR / f"{file_id}.merged"

        def _merge_sync() -> int:
            from app.core.config import settings
            max_bytes = settings.KNOWLEDGE_MAX_UPLOAD_MB * 1024 * 1024
            total = 0
            with open(tmp_path, "wb") as out:
                for i in range(payload.total_chunks):
                    with open(parts[i], "rb") as chunk_file:
                        while chunk := chunk_file.read(1024 * 1024):  # 1MB 块
                            total += len(chunk)
                            if total > max_bytes:
                                out.close()
                                tmp_path.unlink(missing_ok=True)
                                raise BusinessException(
                                    code=ErrorCode.PARAM_ERROR,
                                    message=f"文件超过大小上限 {settings.KNOWLEDGE_MAX_UPLOAD_MB}MB",
                                    status_code=400,
                                )
                            out.write(chunk)
            return total

        size = await asyncio.to_thread(_merge_sync)

        section = payload.section or user_section
        try:
            new_id = await self._insert_meta(payload.filename, user, username,
                                             section, payload.file_class, size)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        tmp_path.replace(KNOWLEDGE_FILES_DIR / _make_filename(new_id, payload.filename))
        shutil.rmtree(chunk_dir, ignore_errors=True)
        await self._notify_uploaded(
            enabled=payload.notify_section, file_id=new_id, filename=payload.filename,
            section=section, user=user, username=username, file_class=payload.file_class,
        )
        return {"file_id": new_id, "filename": payload.filename, "size": format_file_size(size)}

    # ---------- 下载与删除 ----------

    async def get_content_path(self, file_id: int) -> tuple:
        """返回 (文件路径, 原始文件名)，供路由层 FileResponse 输出（替代旧 /tower/knowledge/open）"""
        row = await self._get_or_404(file_id)
        path = _resolve_file(file_id)
        if path is None or not path.exists():
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message="文件实体丢失，请联系管理员",
                status_code=404,
            )
        return path, row.FileName

    async def delete(self, file_id: int, operator: str, can_manage: bool = False) -> None:
        """
        删除知识文件（替代旧 GET /tower/knowledge/delete，动词归位）
        权限：上传人本人可删自己的文件；删除他人文件需要知识库 3 档或管理员，否则抛 403
        
        注意：先删除文件实体，再删除数据库记录，确保两者状态一致
        """
        row = await self._get_or_404(file_id)
        if not can_manage and row.USERID != operator:
            raise BusinessException(
                code=ErrorCode.USER_NOT_PERMISSION,
                message="仅上传人本人或具备知识库管理权限的人可删除该文件",
                status_code=403,
            )
        uploader_id = (row.USERID or "").strip()
        filename = row.FileName or f"#{file_id}"
        
        # 第一步：删除文件实体（带重试机制）
        target = _resolve_file(file_id)
        file_deleted = False
        if target:
            import time
            max_retries = 5
            retry_delay = 0.5  # 每次重试间隔 0.5 秒
            
            for attempt in range(max_retries):
                try:
                    target.unlink(missing_ok=True)
                    file_deleted = True
                    break  # 删除成功，退出循环
                except PermissionError as e:
                    if attempt < max_retries - 1:
                        # 文件被占用，等待后重试
                        await asyncio.sleep(retry_delay)
                    else:
                        # 最后一次尝试失败，记录警告但不抛出异常
                        import logging
                        logger = logging.getLogger(__name__)
                        logger.warning(f"文件删除失败（文件可能被占用）: {target}，将在后台重试")
                        # 启动后台任务延迟删除，并加入跟踪集合
                        task = asyncio.create_task(self._delayed_delete(target, file_id))
                        _background_tasks.add(task)
                        task.add_done_callback(_background_tasks.discard)
                        # 标记为已处理，继续删除数据库记录
                        file_deleted = True
                        break
        
        # 第二步：删除数据库记录（无论文件是否成功删除）
        await self.db.execute(
            sa_delete(KnowledgeInformation).where(KnowledgeInformation.ID == file_id)
        )
        await self.db.commit()

        if can_manage and uploader_id and uploader_id != operator:
            from app.models.user_db import User
            from app.services.notification_service import notify_knowledge_deleted

            operator_name = (
                await self.db.execute(select(User.USERNAME).where(User.USERID == operator))
            ).scalar_one_or_none()
            await notify_knowledge_deleted(
                self.db, file_id=file_id, filename=filename, uploader_id=uploader_id,
                operator_id=operator, operator_name=(operator_name or "").strip() or None)
