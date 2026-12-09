"""
应用商店数据模型
================
映射 SQL Server 表：
- AppStore_Information  应用元数据（主表，ID 自增主键）
- AppStore_Versions     版本记录（从表，ID 自增主键，AppID 外键）

文件实体存本地 {APPSTORE_STORAGE_DIR}/apps/{app_id}/{version_id}。
"""
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel


class AppStoreInformation(SQLModel, table=True):
    """应用元数据模型（表 AppStore_Information）"""

    __tablename__ = "AppStore_Information"

    ID: Optional[int] = Field(default=None, primary_key=True)
    Name: str = Field(max_length=30)                                    # 应用名称（全局唯一）
    Description: Optional[str] = Field(default=None, max_length=200)    # 应用描述
    FileType: str = Field(max_length=10)                                # 最新版本文件后缀
    LatestVersion: str = Field(max_length=20)                           # 最新版本号（x.y.z）
    LatestVersionID: Optional[int] = Field(default=None)                # 最新版本记录 ID
    LatestVersionInfo: Optional[str] = Field(default=None, max_length=500)  # 最新版本说明
    Size: Optional[str] = Field(default=None, max_length=10)            # 最新版本文件大小（格式化字符串）
    VersionCount: int = Field(default=1)                                # 版本总数
    DownloadCount: int = Field(default=0)                               # 总下载次数
    USERID: str = Field(max_length=8)                                   # 上传人工号
    USERNAME: Optional[str] = Field(default=None, max_length=10)        # 上传人姓名
    SECTION: Optional[str] = Field(default=None, max_length=8)          # 所属课别
    UploadTime: Optional[datetime] = Field(default_factory=datetime.now)  # 首次上传时间
    UpdateTime: Optional[datetime] = Field(default_factory=datetime.now)  # 最新版本上传时间


class AppStoreVersions(SQLModel, table=True):
    """版本记录模型（表 AppStore_Versions）"""

    __tablename__ = "AppStore_Versions"

    ID: Optional[int] = Field(default=None, primary_key=True)
    AppID: int = Field(foreign_key="AppStore_Information.ID")           # 所属应用 ID
    Version: str = Field(max_length=20)                                 # 版本号（x.y.z）
    VersionInfo: Optional[str] = Field(default=None, max_length=500)    # 版本说明
    FileType: str = Field(max_length=10)                                # 文件后缀
    Size: Optional[str] = Field(default=None, max_length=10)            # 文件大小（格式化字符串）
    DownloadCount: int = Field(default=0)                               # 该版本下载次数
    USERID: str = Field(max_length=8)                                   # 上传人工号
    USERNAME: Optional[str] = Field(default=None, max_length=10)        # 上传人姓名
    UploadTime: Optional[datetime] = Field(default_factory=datetime.now)  # 上传时间
