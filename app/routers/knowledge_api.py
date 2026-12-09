"""
知识库资源路由（/api/v1/knowledge）
===================================
RESTful 约定（旧项目 10 个接口收敛为 7 个）：
- GET    /knowledge/files                     列表（旧 getlist）
- POST   /knowledge/files                     整体上传（旧 upload）
- POST   /knowledge/files/chunks              分片上传（旧 upload/chunk）
- POST   /knowledge/files/{fileId}/complete   合并入库（旧 merge）
- GET    /knowledge/usage                     个人使用信息（旧 getuserinformation）
- GET    /knowledge/files/{fileId}/content    文件流下载（旧 open，改用 fileId 定位）
- DELETE /knowledge/files/{fileId}            删除（旧 GET delete，动词归位）

旧项目 create/update/getcontent 三个空实现占位接口不再迁移。
注意：/files/chunks 为固定路径，必须注册在 /files/{file_id} 系列之前。

存储：元数据读写 SQL Server 表 Knowledge_Information，文件实体存本地 storage/knowledge/files/{ID}。
权限设计：全部端点要求登录（Bearer Token）；
上传人信息（工号/姓名）一律从 Token 提取，前端不再手工传递；
删除仅限上传人本人或管理员。
"""
import os
import urllib.parse
import aiofiles
from fastapi import APIRouter, Depends, Form, Query, UploadFile, File
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import success
from app.dependencies import (
    CurrentUser,
    get_db,
    require_module,
    require_module_flexible,
)
from app.dependencies.pagination import PaginationParams, get_page_params
from app.schemas.knowledge import ChunkCompleteRequest
from app.services.knowledge_service import KnowledgeService
from app.services.permission_service import effective_level
from typing import Optional

knowledge_api = APIRouter(
    prefix="/api/v1/knowledge",
    tags=["Knowledge"],
)


@knowledge_api.get("/files")
async def list_files(
    page: PaginationParams = Depends(get_page_params),
    type: str = Query("all", description="查看视角：all=全部知识，section=本课知识（按登录用户课别），personal=个人上传知识"),
    keyword: Optional[str] = Query(None, description="按文件名模糊搜索"),
    user: CurrentUser = Depends(require_module("knowledge", 1)),
    service: KnowledgeService = Depends(),
):
    """知识文件列表（替代旧 /tower/knowledge/getlist），附分页，需登录
    type 为查看视角（沿用旧系统契约）：all=全部知识，section=本课知识，personal=个人上传"""
    data = await service.list_files(type, user.user_id, user.section, page.page_number, page.page_size, keyword)
    return success(data=data)


@knowledge_api.post("/files")
async def upload_file(
    file: UploadFile = File(..., description="知识文件（支持最大 2GB，流式写入）"),
    section: Optional[str] = Form(None, description="部门/课别；缺省时使用当前登录用户的课别"),
    file_class: Optional[str] = Form(None, description="文件分类"),
    notify_section: bool = Form(False, description="上传成功后是否通知本科室知识库成员"),
    user: CurrentUser = Depends(require_module("knowledge", 2)),
    service: KnowledgeService = Depends(),
):
    """整体上传（流式写入，替代旧 /tower/knowledge/upload），上传人取自 Token"""
    data = await service.upload_whole(file, user.user_id, user.username,
                                      section or user.section, file_class, notify_section)
    return success(data=data, message="上传成功")


@knowledge_api.post("/files/chunks")
async def upload_chunk(
    chunk: UploadFile = File(..., description="分片文件"),
    file_id: str = Form(..., alias="fileId", description="前端生成的文件唯一ID"),
    chunk_index: int = Form(..., alias="chunkIndex", description="分片序号（从 0 起）"),
    total_chunks: int = Form(..., alias="totalChunks", description="分片总数"),
    user: CurrentUser = Depends(require_module("knowledge", 2)),
    service: KnowledgeService = Depends(),
):
    """分片上传（替代旧 /tower/knowledge/upload/chunk），需登录"""
    chunk_bytes = await chunk.read()
    data = await service.upload_chunk(chunk_bytes, file_id, chunk_index, total_chunks)
    return success(data=data, message=f"分片 {chunk_index + 1}/{total_chunks} 上传成功")


@knowledge_api.post("/files/{file_id}/complete")
async def complete_upload(
    file_id: str,
    payload: ChunkCompleteRequest,
    user: CurrentUser = Depends(require_module("knowledge", 2)),
    service: KnowledgeService = Depends(),
):
    """合并分片并入库（替代旧 /tower/knowledge/merge），上传人取自 Token；
    file_id 为分片阶段的临时 UUID，入库后返回表主键 ID"""
    data = await service.complete_chunks(
        file_id, payload, user.user_id, user.username, user.section,
    )
    return success(data=data, message="文件合并入库成功")


@knowledge_api.get("/usage")
async def get_usage(
    user: CurrentUser = Depends(require_module("knowledge", 1)),
    service: KnowledgeService = Depends(),
):
    """个人使用信息（替代旧 /tower/knowledge/getuserinformation），按 Token 工号统计"""
    data = await service.get_usage(user.user_id)
    return success(data=data)


@knowledge_api.get("/files/{file_id}/content")
async def get_content(
    file_id: int,
    user: CurrentUser = Depends(require_module_flexible("knowledge", 1)),
    service: KnowledgeService = Depends(),
):
    """文件流下载（替代旧 /tower/knowledge/open，用表主键 ID 定位）
    Token 支持 Header 或 ?token=，浏览器原生跳转也能下载"""
    path, filename = await service.get_content_path(file_id)
    return FileResponse(path, filename=filename)


@knowledge_api.get("/files/{file_id}/download")
async def download_file(
    file_id: int,
    user: CurrentUser = Depends(require_module_flexible("knowledge", 1)),
    service: KnowledgeService = Depends(),
):
    """
    原生文件下载（供 <a href="/api/v1/knowledge/files/{id}/download?token=xxx"> 直接访问）

    与 /content 的区别：
    - Token 支持 Header 或 query 参数（浏览器原生跳转无法设置 Authorization Header）
    - media_type 固定为 application/octet-stream，强制浏览器下载而非预览
    - FileResponse 自动设置 Content-Disposition: attachment 和 Content-Length，
      浏览器下载管理器会显示真实进度、剩余时间和文件大小

    适用大文件（1.3GB+）下载：浏览器流式直接写入磁盘，不在前端内存堆积 Blob。
    """
    path, filename = await service.get_content_path(file_id)
    headers = {
        'Content-Disposition': f"attachment; filename*=UTF-8''{urllib.parse.quote(filename)}",
        'Cache-Control': 'no-cache',
    }
    return FileResponse(
        path=path,
        filename=filename,
        media_type="application/octet-stream",
        headers=headers,
    )


@knowledge_api.get("/files/{file_id}/stream")
async def stream_file(
    file_id: int,
    user: CurrentUser = Depends(require_module_flexible("knowledge", 1)),
    service: KnowledgeService = Depends(),
):
    """
    流式文件下载（支持前端自定义进度UI，适合大文件）

    特点：
    - 使用 FileResponse 确保连接正确关闭
    - 自动设置 Content-Length 和 Content-Disposition
    - Token 支持 Header 或 ?token=（前端在不支持 File System Access API 的
      环境下会降级为 <a> 原生下载，此时只能靠 query 参数携带 Token）

    适用场景：需要自定义下载进度UI、实时监控下载状态
    """
    path, filename = await service.get_content_path(file_id)

    headers = {
        'Content-Disposition': f"attachment; filename*=UTF-8''{urllib.parse.quote(filename)}",
        'Cache-Control': 'no-cache',
    }

    # 使用 FileResponse 而非 StreamingResponse，确保连接正确关闭
    return FileResponse(
        path=path,
        filename=filename,
        media_type='application/octet-stream',
        headers=headers,
    )


@knowledge_api.delete("/files/{file_id}")
async def delete_file(
    file_id: int,
    user: CurrentUser = Depends(require_module("knowledge", 1)),
    db: AsyncSession = Depends(get_db),
    service: KnowledgeService = Depends(),
):
    """删除知识文件（替代旧 GET /tower/knowledge/delete）
    - 上传人本人任何时候都能删自己的文件
    - 删除他人文件需要 3 档（管理员隐含最高档）"""
    level = await effective_level(db, user.user_id, "knowledge")
    await service.delete(file_id, operator=user.user_id, can_manage=level >= 3)
    return success(message="删除成功")
