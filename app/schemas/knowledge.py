"""
知识库（Knowledge）资源 Schema
==============================
RESTful 契约层：定义 /api/v1/knowledge 资源的请求结构。
分片上传流程：chunks 逐片 POST → complete 合并入库（替代旧 upload/chunk + merge）。
上传人信息不在请求体中，由服务端从登录 Token 提取。
"""
from typing import Optional

from pydantic import BaseModel, Field


class ChunkCompleteRequest(BaseModel):
    """合并分片并入库（POST /api/v1/knowledge/files/{fileId}/complete）"""
    filename: str = Field(..., description="原始文件名（含扩展名）")
    total_chunks: int = Field(..., ge=1, description="分片总数")
    section: Optional[str] = Field(None, description="部门/课别")
    file_class: Optional[str] = Field(None, description="文件分类（可为空）")
    notify_section: bool = Field(False, description="上传成功后是否通知本科室知识库成员")
