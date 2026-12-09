-- 批量下载后台打包任务（一键查询阶段二）。手动评审后执行；幂等，可重复运行。
-- 超阈值（默认 >200 文件或 >500MB）的批量下载写入本表排队，
-- 后台 worker 原子抢占打包，产物落 storage/file_jobs/{id}.zip，
-- 完成后写 MESSAGE 通知发起人，到期（默认 72 小时）由 worker 清理。
-- 时间列为本地时间秒精度（与 MESSAGE 表一致，应用用 db_now() 写入）。
SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID(N'dbo.File_PackJob', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.File_PackJob (
        id VARCHAR(32) NOT NULL CONSTRAINT PK_File_PackJob PRIMARY KEY,
        user_id VARCHAR(8) NOT NULL,
        status VARCHAR(10) NOT NULL CONSTRAINT DF_File_PackJob_Status DEFAULT 'pending',
        paths_json NVARCHAR(MAX) NOT NULL,
        total_files INT NOT NULL CONSTRAINT DF_File_PackJob_TotalFiles DEFAULT 0,
        packed_files INT NOT NULL CONSTRAINT DF_File_PackJob_PackedFiles DEFAULT 0,
        skipped_files INT NOT NULL CONSTRAINT DF_File_PackJob_SkippedFiles DEFAULT 0,
        total_bytes BIGINT NOT NULL CONSTRAINT DF_File_PackJob_TotalBytes DEFAULT 0,
        zip_name NVARCHAR(200) NOT NULL,
        zip_size BIGINT NULL,
        error NVARCHAR(500) NULL,
        worker_token VARCHAR(32) NULL,
        created_at DATETIME2(0) NOT NULL,
        started_at DATETIME2(0) NULL,
        heartbeat_at DATETIME2(0) NULL,
        ready_at DATETIME2(0) NULL,
        expires_at DATETIME2(0) NULL,
        CONSTRAINT CK_File_PackJob_Status CHECK (status IN ('pending', 'packing', 'ready', 'failed'))
    );
    -- worker 抢占扫描：UPDATE TOP(1) ... WHERE status='pending'
    CREATE INDEX IX_File_PackJob_Queue ON dbo.File_PackJob(status, created_at);
    -- 单用户活跃任务数上限检查
    CREATE INDEX IX_File_PackJob_User ON dbo.File_PackJob(user_id, status);
    -- TTL 清理扫描
    CREATE INDEX IX_File_PackJob_Expiry ON dbo.File_PackJob(expires_at);
END;

-- ============================================================
-- 备注（扩展属性 MS_Description）：表说明 + 逐列说明。
-- 已存在则更新，不存在则新增，可随本脚本重复执行。
-- ============================================================
IF EXISTS (SELECT 1 FROM sys.extended_properties
           WHERE major_id = OBJECT_ID(N'dbo.File_PackJob') AND minor_id = 0 AND name = N'MS_Description')
    EXEC sp_updateextendedproperty N'MS_Description',
        N'批量下载后台打包任务队列与产物元数据：超阈值批量下载入队，worker 原子抢占打包，完成后消息通知发起人，到期自动清理',
        N'SCHEMA', N'dbo', N'TABLE', N'File_PackJob';
ELSE
    EXEC sp_addextendedproperty N'MS_Description',
        N'批量下载后台打包任务队列与产物元数据：超阈值批量下载入队，worker 原子抢占打包，完成后消息通知发起人，到期自动清理',
        N'SCHEMA', N'dbo', N'TABLE', N'File_PackJob';

DECLARE @col sysname, @txt NVARCHAR(500);
DECLARE desc_cursor CURSOR LOCAL FAST_FORWARD FOR
    SELECT c, d FROM (VALUES
        (N'id',           N'任务ID，uuid4().hex 32位，不可猜，兼作下载凭证'),
        (N'user_id',      N'发起人工号，产物仅本人可下载'),
        (N'status',       N'任务状态：pending排队 / packing打包中 / ready可下载 / failed失败'),
        (N'paths_json',   N'请求时已校验的源文件路径列表（JSON数组）'),
        (N'total_files',  N'请求时有效文件数'),
        (N'packed_files', N'已打包文件数（进度）'),
        (N'skipped_files',N'打包时失效跳过的文件数'),
        (N'total_bytes',  N'源文件总大小（字节）'),
        (N'zip_name',     N'下载时的压缩包文件名'),
        (N'zip_size',     N'压缩包大小（字节），打包完成后回写'),
        (N'error',        N'失败原因（截断至500字符）'),
        (N'worker_token', N'本次抢占的worker令牌，进度/完成回写token不匹配则丢弃，防多worker互相覆盖'),
        (N'created_at',   N'任务创建时间（本地时间，秒精度）'),
        (N'started_at',   N'开始打包时间'),
        (N'heartbeat_at', N'worker心跳时间，超过60分钟视为worker已死，任务回收重排'),
        (N'ready_at',     N'打包完成时间'),
        (N'expires_at',   N'到期时间（完成后默认72小时），到期由worker清理任务行与产物')
    ) AS t(c, d);
OPEN desc_cursor;
FETCH NEXT FROM desc_cursor INTO @col, @txt;
WHILE @@FETCH_STATUS = 0
BEGIN
    IF EXISTS (SELECT 1 FROM sys.extended_properties
               WHERE major_id = OBJECT_ID(N'dbo.File_PackJob')
                 AND minor_id = COLUMNPROPERTY(OBJECT_ID(N'dbo.File_PackJob'), @col, 'ColumnId')
                 AND name = N'MS_Description')
        EXEC sp_updateextendedproperty N'MS_Description', @txt,
            N'SCHEMA', N'dbo', N'TABLE', N'File_PackJob', N'COLUMN', @col;
    ELSE
        EXEC sp_addextendedproperty N'MS_Description', @txt,
            N'SCHEMA', N'dbo', N'TABLE', N'File_PackJob', N'COLUMN', @col;
    FETCH NEXT FROM desc_cursor INTO @col, @txt;
END;
CLOSE desc_cursor;
DEALLOCATE desc_cursor;

COMMIT TRANSACTION;