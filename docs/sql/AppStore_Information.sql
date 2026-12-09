-- ============================================================
-- 应用商店数据表建表脚本（SQL Server）
-- 包含两张表：
--   1. AppStore_Information  应用元数据（主表，app_id 为主键）
--   2. AppStore_Versions     版本记录（从表，version_id 为主键，app_id 为外键）
--
-- 文件实体存本地 {APPSTORE_STORAGE_DIR}/apps/{app_id}/{version_id}
-- ============================================================

-- 1. 应用元数据表
IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='AppStore_Information' AND xtype='U')
BEGIN
    CREATE TABLE AppStore_Information (
        ID              INT             IDENTITY(1,1) PRIMARY KEY,  -- 应用主键（自增）
        Name            NVARCHAR(30)    NOT NULL,                   -- 应用名称（全局唯一）
        Description     NVARCHAR(200)   NULL,                       -- 应用描述
        FileType        NVARCHAR(10)    NOT NULL,                   -- 最新版本文件后缀（exe/apk/zip/7z）
        LatestVersion   NVARCHAR(20)    NOT NULL,                   -- 最新版本号（x.y.z 格式）
        LatestVersionID INT             NULL,                       -- 最新版本记录 ID（关联 AppStore_Versions.ID）
        LatestVersionInfo NVARCHAR(500) NULL,                       -- 最新版本说明
        Size            NVARCHAR(10)    NULL,                       -- 最新版本文件大小（格式化字符串，如 "12.5MB"）
        VersionCount    INT             NOT NULL DEFAULT 1,         -- 版本总数
        DownloadCount   INT             NOT NULL DEFAULT 0,         -- 总下载次数
        USERID          NVARCHAR(8)     NOT NULL,                   -- 上传人工号
        USERNAME        NVARCHAR(10)    NULL,                       -- 上传人姓名
        SECTION         NVARCHAR(8)     NULL,                       -- 所属课别
        UploadTime      DATETIME        NOT NULL DEFAULT GETDATE(), -- 首次上传时间
        UpdateTime      DATETIME        NOT NULL DEFAULT GETDATE()  -- 最新版本上传时间
    );

    -- 应用名称全局唯一约束
    CREATE UNIQUE INDEX UX_AppStore_Name ON AppStore_Information(Name);
END
GO

-- 2. 版本记录表
IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='AppStore_Versions' AND xtype='U')
BEGIN
    CREATE TABLE AppStore_Versions (
        ID              INT             IDENTITY(1,1) PRIMARY KEY,  -- 版本记录主键（自增）
        AppID           INT             NOT NULL,                   -- 所属应用 ID（关联 AppStore_Information.ID）
        Version         NVARCHAR(20)    NOT NULL,                   -- 版本号（x.y.z 格式）
        VersionInfo     NVARCHAR(500)   NULL,                       -- 版本说明
        FileType        NVARCHAR(10)    NOT NULL,                   -- 文件后缀（exe/apk/zip/7z）
        Size            NVARCHAR(10)    NULL,                       -- 文件大小（格式化字符串）
        DownloadCount   INT             NOT NULL DEFAULT 0,         -- 该版本下载次数
        USERID          NVARCHAR(8)     NOT NULL,                   -- 上传人工号
        USERNAME        NVARCHAR(10)    NULL,                       -- 上传人姓名
        UploadTime      DATETIME        NOT NULL DEFAULT GETDATE(), -- 上传时间

        -- 外键约束
        CONSTRAINT FK_AppStore_Versions_AppID
            FOREIGN KEY (AppID) REFERENCES AppStore_Information(ID)
    );

    -- 同一应用下版本号唯一
    CREATE UNIQUE INDEX UX_AppStore_Version ON AppStore_Versions(AppID, Version);

    -- 按上传时间倒序查询优化
    CREATE INDEX IX_AppStore_Versions_AppID_UploadTime
        ON AppStore_Versions(AppID, UploadTime DESC);
END
GO
