"""
ICT 标准数据模型
================
映射 SQL Server 表 ICT_Cal（ICT 校准标准数据表）。

字段说明（来自 docs/ICT_Cal.sql）：
- MODEL:      char(15)，機種
- STEP:       int，步驟編號
- PARTNAME:   nchar(80)，零件名稱
- BOMVALUE:   nchar(80)，BOM值
- STANDVALUE: nchar(80)，标准值
- COMPVALUE:  nchar(80)，補償值
- UPLIMIT:    nchar(80)，上限
- LOLIMIT:    nchar(80)，下限
- TYPE:       char(80)，形態
- SITE:       char(10)，位置
- STATION:    char(10)，类型
- ADDUSER:    char(8)，用户
- UPDATETIME: datetime，更新时间（默认 getdate()）
- SOURCE:     nchar(3)，来源

注意：表无物理主键，声明 MODEL+STEP 为逻辑主键以满足 ORM 要求（仅用于读写查询）。
nchar/char 定长列从数据库读出后需 strip 尾部空格。
"""
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel


class ICTCalData(SQLModel, table=True):
    """ICT 校准标准数据模型（表 ICT_Cal）"""

    __tablename__ = "ICT_Cal"

    MODEL: str = Field(primary_key=True, max_length=15)           # 機種
    STEP: int = Field(primary_key=True)                           # 步驟編號
    PARTNAME: str = Field(default="", max_length=80)              # 零件名稱
    BOMVALUE: str = Field(default="", max_length=80)              # BOM值
    STANDVALUE: str = Field(default="", max_length=80)            # 标准值
    COMPVALUE: str = Field(default="", max_length=80)             # 補償值
    UPLIMIT: str = Field(default="", max_length=80)               # 上限
    LOLIMIT: str = Field(default="", max_length=80)               # 下限
    TYPE: str = Field(default="", max_length=80)                  # 形態
    SITE: str = Field(default="", max_length=10)                  # 位置
    STATION: Optional[str] = Field(default=None, max_length=10)   # 类型
    ADDUSER: Optional[str] = Field(default=None, max_length=8)    # 用户
    UPDATETIME: Optional[datetime] = Field(default=None)          # 更新时间
    SOURCE: Optional[str] = Field(default=None, max_length=3)     # 来源
