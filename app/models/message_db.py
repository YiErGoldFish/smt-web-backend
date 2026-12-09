"""
站内消息中心数据模型
"""
from sqlmodel import SQLModel, Field
from typing import Optional
from datetime import datetime


def db_now() -> datetime:
    """当前时间截断到秒。本项目的 CREATED_AT/UPDATED_AT/READ_AT 是 DATETIME2，
    旧版 "SQL Server" ODBC 驱动绑定带微秒的 datetime2 参数会报 HY104 精度错误。
    """
    return datetime.now().replace(microsecond=0)


class Message(SQLModel, table=True):
    """
    站内消息表
    所有消息类型共用一张表，投递时按收件人扇出成一人一行
    """
    __tablename__ = "MESSAGE"

    ID: Optional[int] = Field(default=None, primary_key=True)
    MSG_TYPE: str = Field(max_length=20)  # feedback/reply/status_change/expiry/file_pack/agent/check/check_ng/sample/glass/knowledge/appstore/ict/security
    TARGET_USERID: str = Field(max_length=8)  # 收件人工号
    SENDER_USERID: Optional[str] = Field(default=None, max_length=8)  # 发件人工号，NULL=系统
    SENDER_NAME: Optional[str] = Field(default=None, max_length=20)
    TITLE: str = Field(max_length=100)
    # 库端是 NVARCHAR(MAX)，这里给出显式绑定长度；内容长度上限由请求 Schema 控制
    CONTENT: Optional[str] = Field(default=None, max_length=4000)
    ATTACHMENTS: Optional[str] = Field(default=None, max_length=4000)  # JSON: [{id,filename,mime,size}]
    REF_TYPE: Optional[str] = Field(default=None, max_length=20)  # 深链类型
    REF_ID: Optional[str] = Field(default=None, max_length=50)  # 深链ID
    STATUS: str = Field(default="open", max_length=20)  # open/processing/resolved
    CREATED_AT: datetime = Field(default_factory=db_now)
    UPDATED_AT: Optional[datetime] = None
    READ_AT: Optional[datetime] = None
