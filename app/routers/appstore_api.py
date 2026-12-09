"""
应用商店资源路由（/api/v1/appstore）
=====================================
RESTful 约定（12 个端点）：
- GET    /appstore/apps                              应用列表（聚合最新版本）
- POST   /appstore/apps                              上传新应用（含首个版本，整体上传）
- POST   /appstore/apps/chunks                       上传新应用分片
- POST   /appstore/apps/chunks/{fileId}/complete     合并分片并创建新应用
- POST   /appstore/apps/{appId}/versions              上传新版本（整体上传）
- POST   /appstore/apps/{appId}/versions/chunks       上传新版本分片
- POST   /appstore/apps/{appId}/versions/chunks/{fileId}/complete  合并分片并创建新版本
- GET    /appstore/apps/{appId}/versions              版本迭代历史（分页）
- GET    /appstore/apps/{appId}/download              下载指定版本（缺省最新，免登录）
- GET    /appstore/apps/{appId}/latest                检查更新（免登录）
- DELETE /appstore/apps/{appId}                       删除应用及全部版本
- DELETE /appstore/apps/{appId}/versions/{versionId}  删除单个版本

存储：元数据读写 SQL Server 表 AppStore_Information + AppStore_Versions，
文件实体存本地 {APPSTORE_STORAGE_DIR}/apps/{appId}/{versionId}，
上传分片暂存 {APPSTORE_STORAGE_DIR}/temp（与知识库分片方案同构）。

权限设计：
- 列表/上传/删除需登录，并按 APPSTOREGRANT 档位放行（1 查看，2 上传/发版，3 删除他人应用）
- 上传人删自己的应用不受档位限制；管理员隐含最高档
- 检查更新与下载两个端点免登录，供客户端软件直接调用

注意：/apps/chunks 为固定路径，必须注册在 /apps/{app_id} 系列之前。
"""
from typing import Optional

from fastapi import APIRouter, Depends, Form, Query, UploadFile, File
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import success
from app.dependencies import CurrentUser, get_db, require_module
from app.dependencies.pagination import PaginationParams, get_page_params
from app.schemas.appstore import AppChunkCompleteRequest, VersionChunkCompleteRequest
from app.services.appstore_service import AppStoreService
from app.services.permission_service import effective_level

appstore_api = APIRouter(
    prefix="/api/v1/appstore",
    tags=["AppStore"],
)


@appstore_api.get("/apps")
async def list_apps(
    page: PaginationParams = Depends(get_page_params),
    type: str = Query("all", description="查看视角：all=全部应用，personal=我上传的应用"),
    keyword: Optional[str] = Query(None, description="按应用名/描述/上传人模糊搜索"),
    user: CurrentUser = Depends(require_module("appstore", 1)),
    service: AppStoreService = Depends(),
):
    """应用列表（聚合最新版本信息），按最新版本上传时间倒序，需登录"""
    data = await service.list_apps(type, user.user_id, page.page_number, page.page_size, keyword)
    return success(data=data)


@appstore_api.post("/apps")
async def upload_app(
    file: UploadFile = File(..., description="安装包/压缩包（.exe/.apk/.zip/.7z，上限 2GB）"),
    name: str = Form(..., description="应用名称（≤30 字符，全局唯一）"),
    version: str = Form(..., description="首个版本号，x.y.z 格式"),
    version_info: Optional[str] = Form(None, description="版本说明（≤500 字符）"),
    description: Optional[str] = Form(None, description="应用描述（≤200 字符）"),
    user: CurrentUser = Depends(require_module("appstore", 2)),
    service: AppStoreService = Depends(),
):
    """上传新应用（含首个版本，整体上传），上传人取自 Token；大文件建议走分片上传"""
    data = await service.upload_app(
        file, name, version, version_info, description,
        user.user_id, user.username, user.section,
    )
    return success(data=data, message="上传成功")


@appstore_api.post("/apps/chunks")
async def upload_app_chunk(
    chunk: UploadFile = File(..., description="分片文件"),
    file_id: str = Form(..., alias="fileId", description="前端生成的文件唯一ID"),
    chunk_index: int = Form(..., alias="chunkIndex", description="分片序号（从 0 起）"),
    total_chunks: int = Form(..., alias="totalChunks", description="分片总数"),
    user: CurrentUser = Depends(require_module("appstore", 2)),
    service: AppStoreService = Depends(),
):
    """上传新应用的单个分片（大文件分片方案，与知识库同构），需登录"""
    chunk_bytes = await chunk.read()
    data = await service.upload_app_chunk(chunk_bytes, file_id, chunk_index, total_chunks)
    return success(data=data, message=f"分片 {chunk_index + 1}/{total_chunks} 上传成功")


@appstore_api.post("/apps/chunks/{file_id}/complete")
async def complete_app_chunks(
    file_id: str,
    payload: AppChunkCompleteRequest,
    user: CurrentUser = Depends(require_module("appstore", 2)),
    service: AppStoreService = Depends(),
):
    """合并分片并创建新应用（含首个版本），上传人取自 Token；
    file_id 为分片阶段的临时 UUID"""
    data = await service.complete_app_chunks(
        file_id, payload, user.user_id, user.username, user.section)
    return success(data=data, message="文件合并入库成功")


@appstore_api.post("/apps/{app_id}/versions")
async def upload_version(
    app_id: int,
    file: UploadFile = File(..., description="安装包/压缩包（.exe/.apk/.zip/.7z）"),
    version: str = Form(..., description="版本号，x.y.z 格式，必须大于当前最新版本"),
    version_info: Optional[str] = Form(None, description="版本说明（≤500 字符）"),
    user: CurrentUser = Depends(require_module("appstore", 2)),
    service: AppStoreService = Depends(),
):
    """上传新版本（整体上传），上传人取自 Token；大文件建议走分片上传"""
    data = await service.upload_version(
        app_id, file, version, version_info,
        user.user_id, user.username,
    )
    return success(data=data, message="上传成功")


@appstore_api.post("/apps/{app_id}/versions/chunks")
async def upload_version_chunk(
    app_id: int,
    chunk: UploadFile = File(..., description="分片文件"),
    file_id: str = Form(..., alias="fileId", description="前端生成的文件唯一ID"),
    chunk_index: int = Form(..., alias="chunkIndex", description="分片序号（从 0 起）"),
    total_chunks: int = Form(..., alias="totalChunks", description="分片总数"),
    user: CurrentUser = Depends(require_module("appstore", 2)),
    service: AppStoreService = Depends(),
):
    """上传新版本的单个分片（先确认应用存在），需登录"""
    chunk_bytes = await chunk.read()
    data = await service.upload_version_chunk(app_id, chunk_bytes, file_id, chunk_index, total_chunks)
    return success(data=data, message=f"分片 {chunk_index + 1}/{total_chunks} 上传成功")


@appstore_api.post("/apps/{app_id}/versions/chunks/{file_id}/complete")
async def complete_version_chunks(
    app_id: int,
    file_id: str,
    payload: VersionChunkCompleteRequest,
    user: CurrentUser = Depends(require_module("appstore", 2)),
    service: AppStoreService = Depends(),
):
    """合并分片并创建新版本，上传人取自 Token；
    file_id 为分片阶段的临时 UUID"""
    data = await service.complete_version_chunks(
        app_id, file_id, payload, user.user_id, user.username)
    return success(data=data, message="文件合并入库成功")


@appstore_api.get("/apps/{app_id}/versions")
async def list_versions(
    app_id: int,
    page: PaginationParams = Depends(get_page_params),
    user: CurrentUser = Depends(require_module("appstore", 1)),
    service: AppStoreService = Depends(),
):
    """版本迭代历史（分页），按上传时间倒序，需登录"""
    data = await service.list_versions(app_id, page.page_number, page.page_size)
    return success(data=data)


@appstore_api.get("/apps/{app_id}/download")
async def download_app(
    app_id: int,
    version: Optional[str] = Query(None, description="版本号（缺省下载最新版本）"),
    service: AppStoreService = Depends(),
):
    """下载指定版本（免登录），成功返回文件流"""
    path, filename = await service.get_download_path(app_id, version)
    return FileResponse(path, filename=filename)


@appstore_api.get("/apps/{app_id}/latest")
async def check_update(
    app_id: int,
    service: AppStoreService = Depends(),
):
    """检查更新（免登录），供客户端软件集成调用"""
    data = await service.check_update(app_id)
    return success(data=data)


@appstore_api.delete("/apps/{app_id}")
async def delete_app(
    app_id: int,
    user: CurrentUser = Depends(require_module("appstore", 1)),
    db: AsyncSession = Depends(get_db),
    service: AppStoreService = Depends(),
):
    """删除应用及全部版本：上传人本人随时可删，删除他人应用需要 3 档"""
    level = await effective_level(db, user.user_id, "appstore")
    await service.delete_app(app_id, operator=user.user_id, can_manage=level >= 3)
    return success(message="删除成功")


@appstore_api.delete("/apps/{app_id}/versions/{version_id}")
async def delete_version(
    app_id: int,
    version_id: int,
    user: CurrentUser = Depends(require_module("appstore", 1)),
    db: AsyncSession = Depends(get_db),
    service: AppStoreService = Depends(),
):
    """删除单个版本：上传人本人随时可删，删除他人版本需要 3 档"""
    level = await effective_level(db, user.user_id, "appstore")
    await service.delete_version(app_id, version_id, operator=user.user_id, can_manage=level >= 3)
    return success(message="删除成功")
