"""
@Time : 2026/7/16 11:19
@Author : GoldFish
@File : sample_db.py
@Description :点检提醒系统的数据表模型
"""
from sqlmodel import SQLModel,Field
from typing import Optional
from datetime import datetime

class Sample(SQLModel,table=True):
    """
    映射Sample_MainTain
    """
    __tablename__ = "Sample_Maintain"

    SAMP_MODEL:Optional[str] = Field(max_length=20)
    SAMP_SN:Optional[str] = Field(max_length=20)
    SAMP_STATION:Optional[str] = Field(max_length=20)
    SAMP_RESULT:Optional[str] = Field(max_length=20)
    SAMP_BTIME:Optional[str] = Field(max_length=10)
    SAMP_ETIME:Optional[str] = Field(max_length=10)
    SAMP_OWNER:Optional[str] = Field(max_length=20)
    SAMP_STATE:Optional[str] = Field(max_length=40)
    SAMP_ADDER:Optional[str] = Field(max_length=20)
    WARNINGTIME:Optional[int]
    ID:Optional[int] = Field(default=None,primary_key=True)
    SAMP_VTIME:Optional[str] = Field(max_length=10)
    SAMP_CTIME:Optional[datetime]
    SAMP_SECTION:Optional[str] = Field(max_length=8)