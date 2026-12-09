"""
知识库数据模型
==============
映射 SQL Server 表 Knowledge_Information（旧项目知识库元数据表）。

字段说明（来自 docs/Knowledge_Information.sql）：
- ID:       int，知识库序列号（主键，非自增，写入时取 MAX(ID)+1）
- FileName: 知识文件名（≤30）
- FileType: 知识文件后缀（≤10）
- USERID:   上传人工号（≤8）
- SECTION:  所属课别（≤8）
- Date:     上传日期（默认 getdate()）
- FileSize: 文件大小，格式化字符串（≤6，如 "1.2MB"，旧契约）
- USERNAME: 上传人姓名（≤10）
- CLASS:    知识类别（≤30）

注意：文件实体不在表内，存于本地 storage/knowledge/files/{ID}。
"""
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel
from sqlalchemy import Column


class KnowledgeInformation(SQLModel, table=True):
    """知识库元数据模型（表 Knowledge_Information）"""

    __tablename__ = "Knowledge_Information"

    ID: Optional[int] = Field(
        sa_column=Column("ID", primary_key=True, autoincrement=False)
    )  # 知识库序列号（非自增，写入时取 MAX(ID)+1）
    FileName: Optional[str] = Field(default=None, max_length=30)  # 知识文件名
    FileType: Optional[str] = Field(default=None, max_length=10)  # 知识文件后缀
    USERID: Optional[str] = Field(default=None, max_length=8)  # 上传人工号
    SECTION: Optional[str] = Field(default=None, max_length=8)  # 所属课别
    Date: Optional[datetime] = Field(default_factory=datetime.now)  # 上传日期
    FileSize: Optional[str] = Field(default=None, max_length=6)  # 文件大小（格式化字符串）
    USERNAME: Optional[str] = Field(default=None, max_length=10)  # 上传人姓名
    CLASS: Optional[str] = Field(default=None, max_length=30)  # 知识类别
