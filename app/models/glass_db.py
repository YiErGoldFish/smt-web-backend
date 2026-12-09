"""
玻璃出入库数据模型
==================
映射 SQL Server 表 GLASS_STORAGE_DATA（旧项目玻璃出入库管理表）。

字段说明（来自 docs/GLASS_STORAGE_DATA.sql）：
- ID:            varchar(13)，条码（主键，非自增）
- MODEL:         机种（≤15）
- PanleID:       料号ID（≤15，旧表列名拼写如此，保持不变）
- PanleDescribe: 料号描述（≤13）
- STORAGE:       储位（≤6）
- STATE:         状态（0:待入库, 1:在库, 2:出库, 3:报废, 4:审核中, 5:过审核）
- INDATE:        入库操作日期
- USERID:        操作人员（≤8）
- OUTDATE:       出库操作日期
- SCRAPDATE:     报废操作日期
- SECTION:       课别（nchar(8)，读取时需 strip 尾部空格）
"""
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel


class GlassState:
    """玻璃状态常量（与旧表 STATE 语义一致）"""
    PENDING = 0    # 待入库
    IN_STOCK = 1   # 在库
    OUT = 2        # 出库
    SCRAPPED = 3   # 报废
    REVIEWING = 4  # 审核中
    APPROVED = 5   # 过审核

    TEXT = {
        PENDING: "待入库",
        IN_STOCK: "在库",
        OUT: "出库",
        SCRAPPED: "报废",
        REVIEWING: "审核中",
        APPROVED: "过审核",
    }


class GlassStorageData(SQLModel, table=True):
    """玻璃出入库模型（表 GLASS_STORAGE_DATA）"""

    __tablename__ = "GLASS_STORAGE_DATA"

    ID: str = Field(primary_key=True, max_length=13)  # 条码
    MODEL: Optional[str] = Field(default=None, max_length=15)  # 机种
    PanleID: Optional[str] = Field(default=None, max_length=15)  # 料号ID
    PanleDescribe: Optional[str] = Field(default=None, max_length=13)  # 料号描述
    STORAGE: Optional[str] = Field(default=None, max_length=6)  # 储位
    STATE: Optional[int] = Field(default=GlassState.PENDING)  # 状态
    INDATE: Optional[datetime] = Field(default=None)  # 入库操作日期
    USERID: Optional[str] = Field(default=None, max_length=8)  # 操作人员
    OUTDATE: Optional[datetime] = Field(default=None)  # 出库操作日期
    SCRAPDATE: Optional[datetime] = Field(default=None)  # 报废操作日期
    SECTION: Optional[str] = Field(default=None, max_length=8)  # 课别
