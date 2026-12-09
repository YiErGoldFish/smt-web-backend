"""
@Time : 2026/7/16 11:19
@Author : GoldFish
@File : inquire_db.py
@Description :一键查询的数据库模型
"""

from sqlmodel import SQLModel, Field
from sqlalchemy import Column, String
from sqlalchemy.orm import column_property
from typing import Optional

class Inquire(SQLModel, table=True):
    """
    映射 HistoryWork_Search 表
    - 表本身无物理主键，声明 LOTID 为逻辑主键以满足 ORM 要求（仅用于读查询）
    - WORKDATE_STD 为库端计算列（PERSISTED），只读映射，
      用于把 WORKDATE 的 8 位 / 26_08_19 两种格式归一化为 YYYYMMDD
    """
    __tablename__ = "HistoryWork_Search"

    LOTID: Optional[str] = Field(default=None, max_length=28, primary_key=True)
    WORKDATE: Optional[str] = Field(default=None, max_length=8)
    STATION: Optional[str] = Field(default=None, max_length=4)
    TYPE: Optional[str] = Field(default=None, max_length=3)
    NETPATH: Optional[str] = Field(default=None, max_length=200)
    # WORKDATE_STD 为库端计算列（PERSISTED）：以 column_property 只读映射，
    # 查询时可过滤/排序/返回，但永远不会出现在 INSERT/UPDATE 语句中
    WORKDATE_STD: Optional[str] = Field(
        default=None,
        sa_column=column_property(Column("WORKDATE_STD", String(8))),
    )
