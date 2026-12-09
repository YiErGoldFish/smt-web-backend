"""
批量打包后台任务模型
====================
表 File_PackJob：超阈值批量下载转后台打包的任务队列与产物元数据。
建表走 docs/sql/File_PackJob.sql（应用内不 create_all）。

时间列与 MESSAGE 表同一约定：本地 naive、秒精度（db_now() 写入）；
列类型复用 Check 的 UTCDatetime，兼容旧版 "SQL Server" ODBC 驱动
把 DATETIME2 读回成 str 的行为。naive 值原样透传，不做时区换算。

多 worker 抢占：UPDATE TOP(1) 条件更新是跨进程原子抢占，
worker_token 标识本次占用，过期 worker 的进度/完成回写因 token
不匹配而被丢弃，避免重复打包互相覆盖。
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column
from sqlmodel import Field, SQLModel

from app.models.check_db import text_column, timestamp


class FilePackJob(SQLModel, table=True):
    __tablename__ = "File_PackJob"

    id: str = Field(primary_key=True, max_length=32)  # uuid4().hex，不可猜
    user_id: str = Field(max_length=8, index=True)    # 发起人工号，产物仅本人可下载
    status: str = Field(default="pending", max_length=10)  # pending/packing/ready/failed
    paths_json: str = Field(sa_column=text_column())  # 请求时已校验的源路径列表（JSON 数组）
    total_files: int = Field(default=0)               # 请求时有效文件数
    packed_files: int = Field(default=0)              # 已打包文件数（进度）
    skipped_files: int = Field(default=0)             # 打包时失效跳过数
    total_bytes: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))  # 源文件总大小
    zip_name: str = Field(max_length=200)             # 下载时的文件名
    zip_size: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    error: Optional[str] = Field(default=None, max_length=500)
    worker_token: Optional[str] = Field(default=None, max_length=32)
    created_at: datetime = Field(sa_column=timestamp())
    started_at: Optional[datetime] = Field(default=None, sa_column=timestamp(nullable=True))
    heartbeat_at: Optional[datetime] = Field(default=None, sa_column=timestamp(nullable=True))
    ready_at: Optional[datetime] = Field(default=None, sa_column=timestamp(nullable=True))
    expires_at: Optional[datetime] = Field(default=None, sa_column=timestamp(nullable=True))