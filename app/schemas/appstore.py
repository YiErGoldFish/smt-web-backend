"""
应用商店（AppStore）资源 Schema
================================
RESTful 契约层：定义 /api/v1/appstore 资源的请求/响应结构。
上传人信息不在请求体中，由服务端从登录 Token 提取。
"""
from typing import Optional

from pydantic import BaseModel, Field


class AppUploadRequest(BaseModel):
    """上传新应用（POST /api/v1/appstore/apps）的表单字段校验"""
    name: str = Field(..., max_length=30, description="应用名称（全局唯一）")
    version: str = Field(..., description="首个版本号，x.y.z 格式")
    version_info: Optional[str] = Field(None, max_length=500, description="版本说明")
    description: Optional[str] = Field(None, max_length=200, description="应用描述")


class VersionUploadRequest(BaseModel):
    """上传新版本（POST /api/v1/appstore/apps/{appId}/versions）的表单字段校验"""
    version: str = Field(..., description="版本号，x.y.z 格式，必须大于当前最新版本")
    version_info: Optional[str] = Field(None, max_length=500, description="版本说明")


class AppChunkCompleteRequest(BaseModel):
    """合并分片并创建新应用（POST /api/v1/appstore/apps/chunks/{fileId}/complete）"""
    filename: str = Field(..., description="原始文件名（含扩展名，.exe/.apk/.zip/.7z）")
    total_chunks: int = Field(..., ge=1, description="分片总数")
    name: str = Field(..., max_length=30, description="应用名称（全局唯一）")
    version: str = Field(..., description="首个版本号，x.y.z 格式")
    version_info: Optional[str] = Field(None, max_length=500, description="版本说明")
    description: Optional[str] = Field(None, max_length=200, description="应用描述")


class VersionChunkCompleteRequest(BaseModel):
    """合并分片并创建新版本（POST /api/v1/appstore/apps/{appId}/versions/chunks/{fileId}/complete）"""
    filename: str = Field(..., description="原始文件名（含扩展名，.exe/.apk/.zip/.7z）")
    total_chunks: int = Field(..., ge=1, description="分片总数")
    version: str = Field(..., description="版本号，x.y.z 格式，必须大于当前最新版本")
    version_info: Optional[str] = Field(None, max_length=500, description="版本说明")
