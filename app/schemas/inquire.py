"""
一键查询（Inquiry）与文件（File）资源 Schema
===========================================
RESTful 契约层：定义 /api/v1/inquiries 与 /api/v1/files 的请求结构。
旧项目 query 与 querynoid 两个接口合并为 GET /api/v1/inquiries 的查询参数。
"""
from pydantic import BaseModel, Field
from datetime import datetime
from typing import List, Optional


class InquiryFilters(BaseModel):
    """查询筛选项（GET /api/v1/inquiries/filters 的响应数据）"""
    file_types: List[str] = Field(default_factory=list, description="文件类型列表")
    site_types: List[str] = Field(default_factory=list, description="站点类型列表")


class InquiryItem(BaseModel):
    """单条查询记录（HistoryWork_Search 一行）"""
    LOTID: Optional[str] = Field(default=None, description="批次号")
    WORKDATE: Optional[str] = Field(default=None, description="原始作业日期（可能为 8 位或 26_08_19 格式）")
    WORKDATE_STD: Optional[str] = Field(default=None, description="归一化作业日期（YYYYMMDD，库端计算列）")
    STATION: Optional[str] = Field(default=None, description="站点")
    TYPE: Optional[str] = Field(default=None, description="文件类型")
    NETPATH: Optional[str] = Field(default=None, description="网络文件路径")


class InquiryPage(BaseModel):
    """分页查询结果（GET /api/v1/inquiries 的响应数据）"""
    total: int = Field(0, description="符合条件的记录总数")
    page_number: int = Field(1, description="当前页码")
    page_size: int = Field(50, description="每页数量")
    items: List[InquiryItem] = Field(default_factory=list, description="记录列表")


class BatchDownloadRequest(BaseModel):
    """批量下载请求（POST /api/v1/files/batch-download）"""
    paths: List[str] = Field(..., min_length=1, description="网络文件路径列表")


class InquirySearchRequest(BaseModel):
    """一键查询 POST 变体（POST /api/v1/inquiries/search）。
    GET 的 id 走 URL，几十个 ID 就会触达 URL 长度上限；
    大批量 ID 用请求体承载，过滤与分页语义和 GET /inquiries 完全一致。"""
    id: Optional[str] = Field(default=None, description="按 LOTID 过滤；多个 ID 用换行或逗号分隔")
    btime: Optional[str] = Field(default=None, description="开始日期 YYYYMMDD")
    etime: Optional[str] = Field(default=None, description="结束日期 YYYYMMDD")
    station: Optional[str] = Field(default=None, description="站点")
    type: Optional[str] = Field(default=None, description="文件类型")
    page_number: int = Field(1, ge=1, description="页码，从 1 开始")
    page_size: int = Field(50, ge=1, le=500, description="每页数量，最大 500")


class ParsedIdList(BaseModel):
    """ID 文本文件解析结果（POST /api/v1/inquiries/ids/parse）"""
    ids: List[str] = Field(default_factory=list, description="去重后的 LOTID 列表（保持文件中的顺序）")
    count: int = Field(0, description="ID 数量")


class BatchDownloadByQueryRequest(BaseModel):
    """按查询条件一键全部下载（POST /api/v1/files/batch-download-by-query）。
    条件与 GET /api/v1/inquiries 一致（不含分页），后端查全量命中路径打包，
    保证下载范围与查询结果完全一致、不受前端分页影响。"""
    id: Optional[str] = Field(default=None, description="按 LOTID 过滤；多个 ID 用换行或逗号分隔")
    btime: Optional[str] = Field(default=None, description="开始日期 YYYYMMDD")
    etime: Optional[str] = Field(default=None, description="结束日期 YYYYMMDD")
    station: Optional[str] = Field(default=None, description="站点")
    type: Optional[str] = Field(default=None, description="文件类型")


class PackJobCreated(BaseModel):
    """超阈值批量下载转后台打包（POST /api/v1/files/batch-download 的 202 响应数据）"""
    job_id: str = Field(..., description="打包任务ID")
    total_files: int = Field(..., description="有效文件数")
    total_bytes: int = Field(..., description="源文件总大小（字节）")


class PackJobStatus(BaseModel):
    """打包任务状态（GET /api/v1/files/jobs/{job_id} 的响应数据）"""
    job_id: str
    status: str = Field(..., description="pending/packing/ready/failed")
    total_files: int
    packed_files: int
    skipped_files: int
    total_bytes: int
    zip_name: str
    zip_size: Optional[int] = None
    error: Optional[str] = None
    created_at: datetime
    ready_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
