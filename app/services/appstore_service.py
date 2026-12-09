"""
应用商店服务层
==============
提供 /api/v1/appstore 资源的业务逻辑。

存储方案：
- 元数据：SQL Server 表 AppStore_Information（主表）+ AppStore_Versions（从表）
- 文件实体：{APPSTORE_STORAGE_DIR}/apps/{appId}/{versionId}_{name}_{version}.ext
  磁盘文件名包含版本号与应用名（ASCII 化），方便运维直接在磁盘上识别

版本号比较：x.y.z 格式，逐段数值比较；新版本必须严格大于当前最新版本。
文件格式白名单：.exe / .apk / .zip / .7z。
"""
import asyncio
import re
import shutil
from datetime import datetime
from typing import Optional

from fastapi import Depends
from sqlalchemy import delete as sa_delete, update as sa_update
from sqlalchemy import func, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.datastructures import UploadFile

from app.core.storage import APPSTORE_APPS_DIR, APPSTORE_TEMP_DIR
from app.core.config import settings
from app.dependencies.db import get_db
from app.models.appstore_db import AppStoreInformation, AppStoreVersions
from app.schemas.appstore import AppChunkCompleteRequest, VersionChunkCompleteRequest
from app.schemas.exception import BusinessException, ErrorCode
from app.services.knowledge_service import format_file_size

# 允许的文件格式白名单
_ALLOWED_EXTENSIONS = {"exe", "apk", "zip", "7z"}

# 版本号正则（x.y.z，各段为非负整数）
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _parse_version(v: str) -> tuple:
    """解析版本号为元组 (x, y, z)，用于数值比较"""
    return tuple(int(p) for p in v.split("."))


def _validate_extension(filename: str) -> str:
    """校验文件格式，返回小写扩展名；非法格式抛 400"""
    if not filename or "." not in filename:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="文件格式不支持：缺少扩展名",
            status_code=400,
        )
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"文件格式不支持：.{ext}（仅允许 .exe/.apk/.zip/.7z）",
            status_code=400,
        )
    return ext


def _validate_version(version: str) -> None:
    """校验版本号格式（x.y.z）"""
    if not _VERSION_RE.match(version):
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"版本号格式非法：{version}（要求 x.y.z，如 1.0.0）",
            status_code=400,
        )


def _sanitize_name(name: str) -> str:
    """将应用名称转为磁盘安全的 ASCII 标识（中文→拼音首字母不可控，直接去非 ASCII）
    规则：去非 ASCII → 非字母数字替换为 _ → 连续 _ 合并 → 截断 20 字符 → 小写"""
    ascii_only = ''.join(c for c in name if ord(c) < 128)
    safe = re.sub(r'[^a-zA-Z0-9]', '_', ascii_only)
    safe = re.sub(r'_+', '_', safe).strip('_').lower()
    return safe[:20] or 'app'


def _make_filename(version_id: int, name: str, version: str, ext: str) -> str:
    """生成磁盘文件名：{versionId}_{sanitizedName}_{version}.ext"""
    tag = _sanitize_name(name)
    return f"{version_id}_{tag}_{version}.{ext}"


def _resolve_version_file(app_dir: 'Path', version_id: int):
    """在应用目录下按 versionId 前缀查找文件（兼容新旧命名）
    新命名：{versionId}_{name}_{version}.ext
    旧命名：{versionId}（纯数字）
    返回匹配的文件 Path，找不到返回 None"""
    from pathlib import Path
    if not app_dir.exists():
        return None
    # 先查新命名模式（glob 匹配 {versionId}_*）
    matches = list(app_dir.glob(f"{version_id}_*"))
    if matches:
        return matches[0]
    # 兼容旧命名（纯数字文件名）
    legacy = app_dir / str(version_id)
    if legacy.exists():
        return legacy
    return None


def _validate_name(name: str) -> None:
    """校验应用名称"""
    if not name or not name.strip():
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="应用名称不能为空",
            status_code=400,
        )
    invalid_chars = set('/\\:*?"<>|')
    if any(c in invalid_chars for c in name):
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="应用名称包含非法字符（/\\:*?\"<>|）",
            status_code=400,
        )


def _stream_save_sync(file, dest_path) -> int:
    """同步流式写入文件（在线程池中执行），返回实际字节数
    注意：Starlette UploadFile.read(n) 对磁盘暂存文件是同步阻塞 IO，
    必须通过 asyncio.to_thread 放到线程池，否则会阻塞事件循环并
    破坏 aioodbc 的 greenlet 上下文（触发 MissingGreenlet）"""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    max_bytes = settings.APPSTORE_MAX_UPLOAD_MB * 1024 * 1024
    size = 0
    with open(dest_path, "wb") as f:
        while chunk := file.file.read(1024 * 1024):  # 1MB 块
            size += len(chunk)
            if size > max_bytes:
                f.close()
                dest_path.unlink(missing_ok=True)
                raise BusinessException(
                    code=ErrorCode.PARAM_ERROR,
                    message=f"文件超过大小上限 {settings.APPSTORE_MAX_UPLOAD_MB}MB",
                    status_code=400,
                )
            f.write(chunk)
    return size


def _move_file_sync(src_path, dest_path) -> None:
    """同步移动文件（供 asyncio.to_thread 调用），确保目标目录存在；
    temp 与 apps 同卷，replace 为原子移动"""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src_path.replace(dest_path)


def _merge_chunks_sync(file_id: str, total_chunks: int) -> tuple:
    """同步流式合并分片（供 asyncio.to_thread 调用），返回 (合并文件 Path, 总字节数)
    分片缺失抛 404/400；超 APPSTORE_MAX_UPLOAD_MB 上限抛 400"""
    chunk_dir = APPSTORE_TEMP_DIR / file_id
    if not chunk_dir.exists():
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"分片不存在: {file_id}",
            status_code=404,
        )
    parts = {int(p.stem): p for p in chunk_dir.glob("*.part")}
    missing = [i for i in range(total_chunks) if i not in parts]
    if missing:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"分片不完整，缺失序号: {missing}",
            status_code=400,
        )

    max_bytes = settings.APPSTORE_MAX_UPLOAD_MB * 1024 * 1024
    tmp_path = APPSTORE_TEMP_DIR / f"{file_id}.merged"
    total = 0
    with open(tmp_path, "wb") as out:
        for i in range(total_chunks):
            with open(parts[i], "rb") as chunk_file:
                while chunk := chunk_file.read(1024 * 1024):  # 1MB 块
                    total += len(chunk)
                    if total > max_bytes:
                        out.close()
                        tmp_path.unlink(missing_ok=True)
                        raise BusinessException(
                            code=ErrorCode.PARAM_ERROR,
                            message=f"文件超过大小上限 {settings.APPSTORE_MAX_UPLOAD_MB}MB",
                            status_code=400,
                        )
                    out.write(chunk)
    return tmp_path, total


class AppStoreService:
    """应用商店：应用列表/上传/版本管理/下载/检查更新/删除"""

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    # ---------- 内部工具 ----------

    async def _get_app_or_404(self, app_id: int) -> AppStoreInformation:
        row = await self.db.get(AppStoreInformation, app_id)
        if row is None:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"应用不存在: {app_id}",
                status_code=404,
            )
        return row

    async def _get_version_or_404(self, app_id: int, version_id: int) -> AppStoreVersions:
        row = await self.db.get(AppStoreVersions, version_id)
        if row is None or row.AppID != app_id:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"版本不存在: {version_id}",
                status_code=404,
            )
        return row

    def _app_to_dict(self, row: AppStoreInformation) -> dict:
        """应用元数据 → 列表响应结构"""
        return {
            "app_id": row.ID,
            "name": row.Name,
            "description": row.Description,
            "filetype": row.FileType,
            "latest_version": row.LatestVersion,
            "latest_version_info": row.LatestVersionInfo,
            "latest_version_id": row.LatestVersionID,
            "size": row.Size,
            "version_count": row.VersionCount,
            "download_count": row.DownloadCount,
            "user": row.USERID,
            "username": row.USERNAME,
            "section": row.SECTION,
            "upload_time": row.UploadTime.strftime("%Y-%m-%d %H:%M:%S") if row.UploadTime else None,
            "update_time": row.UpdateTime.strftime("%Y-%m-%d %H:%M:%S") if row.UpdateTime else None,
        }

    def _version_to_dict(self, row: AppStoreVersions) -> dict:
        """版本记录 → 响应结构"""
        return {
            "version_id": row.ID,
            "version": row.Version,
            "version_info": row.VersionInfo,
            "size": row.Size,
            "download_count": row.DownloadCount,
            "user": row.USERID,
            "username": row.USERNAME,
            "upload_time": row.UploadTime.strftime("%Y-%m-%d %H:%M:%S") if row.UploadTime else None,
        }

    async def _stream_save(self, file: UploadFile, dest_path) -> int:
        """流式写入文件（线程池执行，避免阻塞事件循环破坏异步 DB 会话）"""
        return await asyncio.to_thread(_stream_save_sync, file, dest_path)

    async def _move_file(self, src_path, dest_path) -> None:
        """移动文件（线程池执行，避免同步磁盘 IO 阻塞事件循环）"""
        await asyncio.to_thread(_move_file_sync, src_path, dest_path)

    async def _merge_chunks(self, file_id: str, total_chunks: int) -> tuple:
        """校验分片完整性并流式合并（线程池执行），返回 (合并文件 Path, 总字节数)"""
        return await asyncio.to_thread(_merge_chunks_sync, file_id, total_chunks)

    # ---------- 元数据登记与回滚（整体上传与分片合并共用） ----------

    async def _register_app_meta(self, name: str, version: str, version_info: Optional[str],
                                 description: Optional[str], ext: str,
                                 user: str, username: Optional[str], section: Optional[str]):
        """重名检查并创建应用+首个版本记录，返回 (app_id, version_id, app, ver)"""
        # 应用重名检查
        existing = await self.db.execute(
            select(AppStoreInformation).where(AppStoreInformation.Name == name)
        )
        if existing.scalar_one_or_none():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"应用名称 '{name}' 已存在",
                status_code=400,
            )

        # 创建应用记录（先插入拿 ID）
        app = AppStoreInformation(
            Name=name[:30],
            Description=(description or "")[:200] or None,
            FileType=ext,
            LatestVersion=version,
            LatestVersionInfo=(version_info or "")[:500] or None,
            USERID=user[:8],
            USERNAME=(username or "")[:10] or None,
            SECTION=(section or "")[:8] or None,
            UploadTime=datetime.now(),
            UpdateTime=datetime.now(),
        )
        self.db.add(app)
        await self.db.commit()
        await self.db.refresh(app)
        # commit 默认 expire_on_commit 会使实例过期，此后同步读属性会触发
        # 懒加载并在异步会话中抛 MissingGreenlet，因此立即把 ID 取到局部变量
        app_id = app.ID

        # 创建版本记录
        ver = AppStoreVersions(
            AppID=app_id,
            Version=version,
            VersionInfo=(version_info or "")[:500] or None,
            FileType=ext,
            USERID=user[:8],
            USERNAME=(username or "")[:10] or None,
            UploadTime=datetime.now(),
        )
        self.db.add(ver)
        await self.db.commit()
        await self.db.refresh(ver)
        version_id = ver.ID
        return app_id, version_id, app, ver

    async def _rollback_app_meta(self, app_id: int, version_id: int) -> None:
        """落盘失败时清理已提交的应用/版本记录，避免孤儿元数据（名称被占但无文件）"""
        await self.db.execute(
            sa_delete(AppStoreVersions).where(AppStoreVersions.ID == version_id)
        )
        await self.db.execute(
            sa_delete(AppStoreInformation).where(AppStoreInformation.ID == app_id)
        )
        await self.db.commit()

    async def _register_version_meta(self, app_id: int, version: str, version_info: Optional[str],
                                     ext: str, user: str, username: Optional[str]):
        """版本号递增校验/查重并创建版本记录，返回 (version_id, ver, app, app_name, 上一版本数)"""
        app = await self._get_app_or_404(app_id)

        # 版本号必须大于当前最新
        new_v = _parse_version(version)
        cur_v = _parse_version(app.LatestVersion)
        if new_v <= cur_v:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"版本号 {version} 必须大于当前最新版本 {app.LatestVersion}",
                status_code=400,
            )

        # 版本号重复检查
        dup = await self.db.execute(
            select(AppStoreVersions).where(
                AppStoreVersions.AppID == app_id,
                AppStoreVersions.Version == version,
            )
        )
        if dup.scalar_one_or_none():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"版本号 {version} 已存在",
                status_code=400,
            )

        # 创建版本记录（commit 会使 app 过期，先取需要的属性到局部变量，
        # 避免之后同步读属性触发懒加载抛 MissingGreenlet）
        app_name = app.Name
        prev_version_count = app.VersionCount
        ver = AppStoreVersions(
            AppID=app_id,
            Version=version,
            VersionInfo=(version_info or "")[:500] or None,
            FileType=ext,
            USERID=user[:8],
            USERNAME=(username or "")[:10] or None,
            UploadTime=datetime.now(),
        )
        self.db.add(ver)
        await self.db.commit()
        await self.db.refresh(ver)
        version_id = ver.ID
        return version_id, ver, app, app_name, prev_version_count

    async def _rollback_version_meta(self, version_id: int) -> None:
        """落盘失败时清理已提交的版本记录（应用主表尚未更新，无需回滚）"""
        await self.db.execute(
            sa_delete(AppStoreVersions).where(AppStoreVersions.ID == version_id)
        )
        await self.db.commit()

    async def _finalize_new_app(self, app, ver, app_id: int, version_id: int, name: str,
                                version: str, user: str, size: int) -> str:
        """回写文件大小与版本 ID（只写不读，过期实例直接赋值安全），返回格式化大小"""
        size_str = format_file_size(size)
        app.LatestVersionID = version_id
        app.Size = size_str
        app.VersionCount = 1
        ver.Size = size_str
        await self.db.commit()
        await self._notify_publish(app_id, name, version, user, is_new_app=True)
        return size_str

    async def _finalize_new_version(self, app, ver, app_id: int, name: str, version: str,
                                    version_info: Optional[str], version_id: int, ext: str,
                                    prev_version_count: int, size: int, user: str) -> str:
        """更新应用主表并回写版本大小（只写不读），返回格式化大小"""
        size_str = format_file_size(size)
        ver.Size = size_str
        app.LatestVersion = version
        app.LatestVersionID = version_id
        app.LatestVersionInfo = (version_info or "")[:500] or None
        app.FileType = ext
        app.Size = size_str
        app.VersionCount = prev_version_count + 1
        app.UpdateTime = datetime.now()
        await self.db.commit()
        await self._notify_publish(app_id, name, version, user, is_new_app=False)
        return size_str

    async def _notify_publish(self, app_id: int, name: str, version: str, user: str, *, is_new_app: bool) -> None:
        from app.services.notification_service import notify_appstore_publish

        await notify_appstore_publish(
            self.db, app_id=app_id, name=name, version=version,
            uploader_id=(user or "").strip(), is_new_app=is_new_app)

    # ---------- 应用列表 ----------

    async def list_apps(self, view_type: str, user_id: str,
                        page_number: int, page_size: int, keyword: Optional[str] = None) -> dict:
        """应用列表（聚合最新版本信息），按最新版本上传时间倒序"""
        stmt = select(AppStoreInformation)
        if view_type == "personal":
            stmt = stmt.where(AppStoreInformation.USERID == user_id)
        elif view_type != "all":
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"type 参数无效：{view_type}（可选 all/personal）",
                status_code=400,
            )

        kw = (keyword or "").strip()
        if kw:
            like = f"%{kw}%"
            stmt = stmt.where(or_(
                AppStoreInformation.Name.like(like),
                AppStoreInformation.Description.like(like),
                AppStoreInformation.USERNAME.like(like),
                AppStoreInformation.USERID.like(like),
            ))

        total = (await self.db.execute(
            select(func.count()).select_from(stmt.subquery())
        )).scalar() or 0

        stmt = stmt.order_by(AppStoreInformation.UpdateTime.desc())
        stmt = stmt.offset((page_number - 1) * page_size).limit(page_size)
        rows = (await self.db.execute(stmt)).scalars().all()
        return {"total": total, "items": [self._app_to_dict(r) for r in rows]}

    # ---------- 上传新应用 ----------

    async def upload_app(self, file: UploadFile, name: str, version: str,
                         version_info: Optional[str], description: Optional[str],
                         user: str, username: Optional[str], section: Optional[str]) -> dict:
        """上传新应用（含首个版本），整体上传（流式写入）"""
        _validate_name(name)
        _validate_version(version)
        ext = _validate_extension(file.filename or "")

        app_id, version_id, app, ver = await self._register_app_meta(
            name, version, version_info, description, ext, user, username, section)

        # 流式写入文件（磁盘文件名含应用名+版本号，方便识别）
        file_path = APPSTORE_APPS_DIR / str(app_id) / _make_filename(version_id, name, version, ext)
        try:
            size = await self._stream_save(file, file_path)
        except Exception:
            # 落盘失败：清理已提交的元数据，避免产生孤儿记录（名称被占但无文件）
            file_path.unlink(missing_ok=True)
            await self._rollback_app_meta(app_id, version_id)
            raise

        await self._finalize_new_app(app, ver, app_id, version_id, name, version, user, size)
        return {"app_id": app_id, "name": name, "version": version}

    # ---------- 上传新应用（分片） ----------

    async def upload_app_chunk(self, chunk_bytes: bytes, file_id: str,
                               chunk_index: int, total_chunks: int) -> dict:
        """保存新应用的单个分片；file_id 为前端生成的临时 UUID（与知识库 upload_chunk 同构）"""
        if not (0 <= chunk_index < total_chunks):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"分片序号越界: {chunk_index}/{total_chunks}",
                status_code=400,
            )
        chunk_dir = APPSTORE_TEMP_DIR / file_id
        chunk_dir.mkdir(parents=True, exist_ok=True)
        (chunk_dir / f"{chunk_index}.part").write_bytes(chunk_bytes)
        return {"file_id": file_id, "chunk_index": chunk_index, "total_chunks": total_chunks}

    async def complete_app_chunks(self, file_id: str, payload: AppChunkCompleteRequest,
                                  user: str, username: Optional[str],
                                  section: Optional[str]) -> dict:
        """
        合并分片并创建新应用（含首个版本）
        按序合并 → 登记元数据 → 成品移动到 apps/{appId}/ → 清理分片目录
        上传人（user/username）由路由层从 Token 提取后传入
        """
        _validate_name(payload.name)
        _validate_version(payload.version)
        ext = _validate_extension(payload.filename)

        # 流式合并分片（线程池执行，避免同步磁盘 IO 阻塞事件循环）
        tmp_path, size = await self._merge_chunks(file_id, payload.total_chunks)

        try:
            app_id, version_id, app, ver = await self._register_app_meta(
                payload.name, payload.version, payload.version_info,
                payload.description, ext, user, username, section)

            # 移动合并成品到最终位置（temp 与 apps 同卷，replace 原子移动）
            file_path = APPSTORE_APPS_DIR / str(app_id) / _make_filename(
                version_id, payload.name, payload.version, ext)
            try:
                await self._move_file(tmp_path, file_path)
            except Exception:
                # 落盘失败：清理已提交的元数据，避免产生孤儿记录（名称被占但无文件）
                await self._rollback_app_meta(app_id, version_id)
                raise

            await self._finalize_new_app(app, ver, app_id, version_id, payload.name,
                                         payload.version, user, size)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        shutil.rmtree(APPSTORE_TEMP_DIR / file_id, ignore_errors=True)
        return {"app_id": app_id, "name": payload.name, "version": payload.version}

    # ---------- 上传新版本 ----------

    async def upload_version(self, app_id: int, file: UploadFile,
                             version: str, version_info: Optional[str],
                             user: str, username: Optional[str]) -> dict:
        """上传新版本（版本号必须大于当前最新版本），整体上传（流式写入）"""
        _validate_version(version)
        ext = _validate_extension(file.filename or "")

        version_id, ver, app, app_name, prev_count = await self._register_version_meta(
            app_id, version, version_info, ext, user, username)

        # 流式写入文件（磁盘文件名含应用名+版本号，方便识别）
        file_path = APPSTORE_APPS_DIR / str(app_id) / _make_filename(version_id, app_name, version, ext)
        try:
            size = await self._stream_save(file, file_path)
        except Exception:
            # 落盘失败：清理版本记录（应用主表尚未更新，无需回滚）
            file_path.unlink(missing_ok=True)
            await self._rollback_version_meta(version_id)
            raise

        size_str = await self._finalize_new_version(
            app, ver, app_id, app_name, version, version_info, version_id, ext, prev_count, size, user)
        return {"app_id": app_id, "version": version, "size": size_str}

    # ---------- 上传新版本（分片） ----------

    async def upload_version_chunk(self, app_id: int, chunk_bytes: bytes, file_id: str,
                                   chunk_index: int, total_chunks: int) -> dict:
        """保存新版本的单个分片；先确认应用存在（快速失败），再存片"""
        await self._get_app_or_404(app_id)
        return await self.upload_app_chunk(chunk_bytes, file_id, chunk_index, total_chunks)

    async def complete_version_chunks(self, app_id: int, file_id: str,
                                       payload: VersionChunkCompleteRequest,
                                       user: str, username: Optional[str]) -> dict:
        """
        合并分片并创建新版本
        按序合并 → 登记版本元数据 → 成品移动到 apps/{appId}/ → 更新应用主表 → 清理分片目录
        上传人（user/username）由路由层从 Token 提取后传入
        """
        _validate_version(payload.version)
        ext = _validate_extension(payload.filename)

        # 流式合并分片（线程池执行，避免同步磁盘 IO 阻塞事件循环）
        tmp_path, size = await self._merge_chunks(file_id, payload.total_chunks)

        try:
            version_id, ver, app, app_name, prev_count = await self._register_version_meta(
                app_id, payload.version, payload.version_info, ext, user, username)

            # 移动合并成品到最终位置（temp 与 apps 同卷，replace 原子移动）
            file_path = APPSTORE_APPS_DIR / str(app_id) / _make_filename(
                version_id, app_name, payload.version, ext)
            try:
                await self._move_file(tmp_path, file_path)
            except Exception:
                # 落盘失败：清理版本记录（应用主表尚未更新，无需回滚）
                await self._rollback_version_meta(version_id)
                raise

            size_str = await self._finalize_new_version(
                app, ver, app_id, app_name, payload.version, payload.version_info,
                version_id, ext, prev_count, size, user)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        shutil.rmtree(APPSTORE_TEMP_DIR / file_id, ignore_errors=True)
        return {"app_id": app_id, "version": payload.version, "size": size_str}

    # ---------- 版本迭代历史 ----------

    async def list_versions(self, app_id: int, page_number: int, page_size: int) -> dict:
        """版本迭代历史（分页），按上传时间倒序"""
        await self._get_app_or_404(app_id)  # 确保应用存在

        stmt = select(AppStoreVersions).where(AppStoreVersions.AppID == app_id)
        total = (await self.db.execute(
            select(func.count()).select_from(stmt.subquery())
        )).scalar() or 0

        stmt = stmt.order_by(AppStoreVersions.UploadTime.desc())
        stmt = stmt.offset((page_number - 1) * page_size).limit(page_size)
        rows = (await self.db.execute(stmt)).scalars().all()
        return {"total": total, "items": [self._version_to_dict(r) for r in rows]}

    # ---------- 下载 ----------

    async def get_download_path(self, app_id: int, version: Optional[str]) -> tuple:
        """返回 (文件路径, 原始文件名)；version 缺省取最新版本"""
        app = await self._get_app_or_404(app_id)

        if version:
            # 指定版本
            ver_row = await self.db.execute(
                select(AppStoreVersions).where(
                    AppStoreVersions.AppID == app_id,
                    AppStoreVersions.Version == version,
                )
            )
            ver = ver_row.scalar_one_or_none()
            if ver is None:
                raise BusinessException(
                    code=ErrorCode.NOT_FOUND,
                    message=f"版本不存在: {version}",
                    status_code=404,
                )
        else:
            # 最新版本
            if app.LatestVersionID is None:
                raise BusinessException(
                    code=ErrorCode.NOT_FOUND,
                    message="应用尚无版本",
                    status_code=404,
                )
            ver = await self.db.get(AppStoreVersions, app.LatestVersionID)
            if ver is None:
                raise BusinessException(
                    code=ErrorCode.NOT_FOUND,
                    message="最新版本记录不存在",
                    status_code=404,
                )

        # 在应用目录下查找匹配 versionId 前缀的文件（兼容旧命名）
        app_dir = APPSTORE_APPS_DIR / str(app_id)
        file_path = _resolve_version_file(app_dir, ver.ID)
        if file_path is None or not file_path.exists():
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message="文件实体丢失，请联系管理员",
                status_code=404,
            )

        # 构造原始文件名：应用名_版本号.扩展名
        filename = f"{app.Name}_{ver.Version}.{ver.FileType}"

        # 累加下载计数
        ver.DownloadCount += 1
        app.DownloadCount += 1
        await self.db.commit()

        return file_path, filename

    # ---------- 检查更新（免登录） ----------

    async def check_update(self, app_id: int) -> dict:
        """检查更新（供客户端软件调用，免登录）"""
        app = await self._get_app_or_404(app_id)
        return {
            "app_id": app.ID,
            "name": app.Name,
            "latest_version": app.LatestVersion,
            "version_info": app.LatestVersionInfo,
            "size": app.Size,
            "download_url": f"/api/v1/appstore/apps/{app.ID}/download",
            "upload_time": app.UpdateTime.strftime("%Y-%m-%d %H:%M:%S") if app.UpdateTime else None,
        }

    # ---------- 删除 ----------

    async def delete_app(self, app_id: int, operator: str, can_manage: bool = False) -> None:
        """删除应用及全部版本（上传人本人，或具备应用商店 3 档的人）"""
        app = await self._get_app_or_404(app_id)
        if not can_manage and app.USERID != operator:
            raise BusinessException(
                code=ErrorCode.USER_NOT_PERMISSION,
                message="仅上传人本人或具备应用商店管理权限的人可删除该应用",
                status_code=403,
            )

        # 删除所有版本记录
        await self.db.execute(
            sa_delete(AppStoreVersions).where(AppStoreVersions.AppID == app_id)
        )
        await self.db.execute(
            sa_delete(AppStoreInformation).where(AppStoreInformation.ID == app_id)
        )
        await self.db.commit()

        # 删除文件目录
        app_dir = APPSTORE_APPS_DIR / str(app_id)
        shutil.rmtree(app_dir, ignore_errors=True)

    async def delete_version(self, app_id: int, version_id: int,
                             operator: str, can_manage: bool = False) -> None:
        """删除单个版本（上传人本人，或具备应用商店 3 档的人）"""
        app = await self._get_app_or_404(app_id)
        if not can_manage and app.USERID != operator:
            raise BusinessException(
                code=ErrorCode.USER_NOT_PERMISSION,
                message="仅上传人本人或具备应用商店管理权限的人可删除该版本",
                status_code=403,
            )

        ver = await self._get_version_or_404(app_id, version_id)

        # 不允许删除最新版本（避免应用失去可用版本）
        if app.LatestVersionID == version_id:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="不能删除最新版本，请先上传更高版本或删除整个应用",
                status_code=400,
            )

        await self.db.execute(
            sa_delete(AppStoreVersions).where(AppStoreVersions.ID == version_id)
        )
        app.VersionCount = max(0, app.VersionCount - 1)
        await self.db.commit()

        # 删除文件（按 versionId 前缀匹配）
        app_dir = APPSTORE_APPS_DIR / str(app_id)
        target = _resolve_version_file(app_dir, version_id)
        if target:
            target.unlink(missing_ok=True)
