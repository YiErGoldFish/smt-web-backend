-- Check first-release SQL Server deployment. Run manually after review.
-- Adds ICT_ADDUSER.CHECKGRANT only; never rewrites existing user rows or grants.
-- Does not migrate inspection JSON, does not drop data.
-- All DATETIME2(0) values are UTC. Files are private under storage/check/images.
-- Application writes first UPDATE Check_State SET revision=revision+1 WHERE id=1.
SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID(N'dbo.Check_State', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_State (
        id INT NOT NULL CONSTRAINT PK_Check_State PRIMARY KEY,
        revision INT NOT NULL CONSTRAINT DF_Check_StateRevision DEFAULT 0,
        generation_checked_through DATETIME2(0) NULL,
        CONSTRAINT CK_Check_StateSingleton CHECK (id = 1)
    );
END;

-- 开班点检权限梯度：0 不可访问，1 只读，2 可执行点检，3 可维护设备/模板/计划。
-- USERGRANT = 'admin' 隐含 3 档，不需要写这一列。
-- 新列对既有行填 0，因此除管理员外所有人都需要显式开通后才能进入点检页。
IF COL_LENGTH(N'dbo.ICT_ADDUSER', N'CHECKGRANT') IS NULL
BEGIN
    ALTER TABLE dbo.ICT_ADDUSER ADD CHECKGRANT INT NOT NULL
        CONSTRAINT DF_ICT_ADDUSER_CheckGrant DEFAULT 0;
END;

-- 逐人开通示例（按需修改工号后单独执行，不要批量放开）：
-- UPDATE dbo.ICT_ADDUSER SET CHECKGRANT = 2 WHERE USERID = 'A1234567';  -- 现场操作员
-- UPDATE dbo.ICT_ADDUSER SET CHECKGRANT = 3 WHERE USERID = 'A7654321';  -- 点检维护员

-- Check_Maintainer 已随权限模型改为单列梯度而废弃；本脚本不删除任何表。
-- 确认没有历史数据需要保留后，由管理员另行评审再移除该表。

IF OBJECT_ID(N'dbo.Check_Device', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_Device (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_Device PRIMARY KEY,
        code NVARCHAR(64) NOT NULL CONSTRAINT UQ_Check_DeviceCode UNIQUE,
        name NVARCHAR(100) NOT NULL,
        section NVARCHAR(100) NULL,
        line NVARCHAR(100) NULL,
        location NVARCHAR(100) NULL,
        status VARCHAR(10) NOT NULL,
        revision INT NOT NULL CONSTRAINT DF_Check_DeviceRevision DEFAULT 1,
        created_by CHAR(8) NOT NULL,
        created_at DATETIME2(0) NOT NULL,
        updated_at DATETIME2(0) NOT NULL,
        CONSTRAINT CK_Check_DeviceStatus CHECK (status IN ('active', 'inactive')),
        CONSTRAINT FK_Check_DeviceCreator FOREIGN KEY (created_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
END;

IF OBJECT_ID(N'dbo.Check_DeviceEvent', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_DeviceEvent (
        device_id VARCHAR(40) NOT NULL,
        revision INT NOT NULL,
        effective_at DATETIME2(0) NOT NULL,
        snapshot_json NVARCHAR(MAX) NOT NULL,
        CONSTRAINT PK_Check_DeviceEvent PRIMARY KEY (device_id, revision),
        CONSTRAINT FK_Check_DeviceEventDevice FOREIGN KEY (device_id) REFERENCES dbo.Check_Device(id)
    );
    CREATE INDEX IX_Check_DeviceEventTime ON dbo.Check_DeviceEvent(device_id, effective_at, revision);
END;

IF OBJECT_ID(N'dbo.Check_Template', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_Template (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_Template PRIMARY KEY,
        revision INT NOT NULL CONSTRAINT DF_Check_TemplateRevision DEFAULT 1,
        archived BIT NOT NULL CONSTRAINT DF_Check_TemplateArchived DEFAULT 0,
        draft_json NVARCHAR(MAX) NOT NULL,
        -- Denormalized latest-version pointer; version rows have the authoritative FK.
        latest_version_id VARCHAR(40) NULL,
        latest_version_number INT NOT NULL CONSTRAINT DF_Check_VersionNumber DEFAULT 0,
        created_by CHAR(8) NOT NULL,
        created_at DATETIME2(0) NOT NULL,
        updated_at DATETIME2(0) NOT NULL,
        CONSTRAINT FK_Check_TemplateCreator FOREIGN KEY (created_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
END;

IF OBJECT_ID(N'dbo.Check_TemplateVersion', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_TemplateVersion (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_TemplateVersion PRIMARY KEY,
        template_id VARCHAR(40) NOT NULL,
        version_number INT NOT NULL,
        content_json NVARCHAR(MAX) NOT NULL,
        published_by CHAR(8) NOT NULL,
        published_at DATETIME2(0) NOT NULL,
        CONSTRAINT UQ_Check_VersionNumber UNIQUE (template_id, version_number),
        CONSTRAINT FK_Check_VersionTemplate FOREIGN KEY (template_id) REFERENCES dbo.Check_Template(id),
        CONSTRAINT FK_Check_VersionPublisher FOREIGN KEY (published_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
END;

IF OBJECT_ID(N'dbo.Check_Plan', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_Plan (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_Plan PRIMARY KEY,
        revision INT NOT NULL CONSTRAINT DF_Check_PlanRevision DEFAULT 1,
        template_id VARCHAR(40) NOT NULL,
        template_version_id VARCHAR(40) NOT NULL,
        status VARCHAR(10) NOT NULL,
        config_json NVARCHAR(MAX) NOT NULL,
        effective_at DATETIME2(0) NOT NULL,
        created_by CHAR(8) NOT NULL,
        created_at DATETIME2(0) NOT NULL,
        updated_at DATETIME2(0) NOT NULL,
        CONSTRAINT CK_Check_PlanStatus CHECK (status IN ('active', 'paused')),
        CONSTRAINT FK_Check_PlanTemplate FOREIGN KEY (template_id) REFERENCES dbo.Check_Template(id),
        CONSTRAINT FK_Check_PlanVersion FOREIGN KEY (template_version_id) REFERENCES dbo.Check_TemplateVersion(id),
        CONSTRAINT FK_Check_PlanCreator FOREIGN KEY (created_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
    CREATE INDEX IX_Check_PlanConflict ON dbo.Check_Plan(template_id, status);
END;

IF OBJECT_ID(N'dbo.Check_PlanEvent', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_PlanEvent (
        plan_id VARCHAR(40) NOT NULL,
        revision INT NOT NULL,
        effective_at DATETIME2(0) NOT NULL,
        config_json NVARCHAR(MAX) NOT NULL,
        CONSTRAINT PK_Check_PlanEvent PRIMARY KEY (plan_id, revision),
        CONSTRAINT FK_Check_PlanEventPlan FOREIGN KEY (plan_id) REFERENCES dbo.Check_Plan(id)
    );
    CREATE INDEX IX_Check_PlanEventTime ON dbo.Check_PlanEvent(plan_id, effective_at, revision);
END;

IF OBJECT_ID(N'dbo.Check_Task', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_Task (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_Task PRIMARY KEY,
        plan_id VARCHAR(40) NOT NULL,
        device_id VARCHAR(40) NOT NULL,
        template_id VARCHAR(40) NOT NULL,
        template_version_id VARCHAR(40) NOT NULL,
        business_date DATE NOT NULL,
        slot_id VARCHAR(36) NOT NULL,
        status VARCHAR(10) NOT NULL CONSTRAINT DF_Check_TaskStatus DEFAULT 'pending',
        revision INT NOT NULL CONSTRAINT DF_Check_TaskRevision DEFAULT 1,
        opens_at DATETIME2(0) NOT NULL,
        due_at DATETIME2(0) NOT NULL,
        snapshot_json NVARCHAR(MAX) NOT NULL,
        completed_at DATETIME2(0) NULL,
        -- Record.task_id is the authoritative unique FK (no circular dependency).
        record_id VARCHAR(40) NULL,
        is_late BIT NULL,
        cancelled_by CHAR(8) NULL,
        cancelled_at DATETIME2(0) NULL,
        cancel_reason NVARCHAR(500) NULL,
        CONSTRAINT UQ_Check_TaskWindow UNIQUE (plan_id, device_id, business_date, slot_id),
        CONSTRAINT CK_Check_TaskStatus CHECK (status IN ('pending', 'completed', 'cancelled')),
        CONSTRAINT FK_Check_TaskPlan FOREIGN KEY (plan_id) REFERENCES dbo.Check_Plan(id),
        CONSTRAINT FK_Check_TaskDevice FOREIGN KEY (device_id) REFERENCES dbo.Check_Device(id),
        CONSTRAINT FK_Check_TaskTemplate FOREIGN KEY (template_id) REFERENCES dbo.Check_Template(id),
        CONSTRAINT FK_Check_TaskVersion FOREIGN KEY (template_version_id) REFERENCES dbo.Check_TemplateVersion(id),
        CONSTRAINT FK_Check_TaskCanceller FOREIGN KEY (cancelled_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
    CREATE INDEX IX_Check_TaskDates ON dbo.Check_Task(business_date, status, due_at);
END;

IF OBJECT_ID(N'dbo.Check_Record', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_Record (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_Record PRIMARY KEY,
        task_id VARCHAR(40) NOT NULL,
        submitted_by CHAR(8) NOT NULL,
        submitted_by_name NVARCHAR(20) NOT NULL,
        client_request_id VARCHAR(36) NOT NULL,
        payload_hash VARCHAR(64) NOT NULL,
        source VARCHAR(10) NOT NULL,
        overall_result VARCHAR(20) NOT NULL,
        is_late BIT NOT NULL,
        submitted_at DATETIME2(0) NOT NULL,
        snapshot_json NVARCHAR(MAX) NOT NULL,
        results_json NVARCHAR(MAX) NOT NULL,
        CONSTRAINT UQ_Check_RecordTask UNIQUE (task_id),
        CONSTRAINT UQ_Check_Request UNIQUE (submitted_by, client_request_id),
        CONSTRAINT CK_Check_RecordResult CHECK (overall_result IN ('pass', 'fail', 'undetermined')),
        CONSTRAINT CK_Check_RecordSource CHECK (source IN ('web', 'android')),
        CONSTRAINT FK_Check_RecordTask FOREIGN KEY (task_id) REFERENCES dbo.Check_Task(id),
        CONSTRAINT FK_Check_RecordSubmitter FOREIGN KEY (submitted_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
    CREATE INDEX IX_Check_RecordSubmitted ON dbo.Check_Record(submitted_at DESC, id);
END;

IF OBJECT_ID(N'dbo.Check_Image', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_Image (
        id VARCHAR(40) NOT NULL CONSTRAINT PK_Check_Image PRIMARY KEY,
        purpose VARCHAR(10) NOT NULL,
        template_id VARCHAR(40) NULL,
        task_id VARCHAR(40) NULL,
        filename NVARCHAR(255) NOT NULL,
        storage_name VARCHAR(80) NOT NULL,
        content_type VARCHAR(30) NOT NULL,
        size_bytes INT NOT NULL,
        width INT NOT NULL,
        height INT NOT NULL,
        state VARCHAR(10) NOT NULL CONSTRAINT DF_Check_ImageState DEFAULT 'ready',
        uploaded_by CHAR(8) NOT NULL,
        uploaded_at DATETIME2(0) NOT NULL,
        expires_at DATETIME2(0) NOT NULL,
        CONSTRAINT CK_Check_ImageState CHECK (state IN ('ready', 'deleting')),
        CONSTRAINT CK_Check_ImageScope CHECK (
            (purpose = 'standard' AND template_id IS NOT NULL AND task_id IS NULL) OR
            (purpose = 'evidence' AND task_id IS NOT NULL AND template_id IS NULL)),
        CONSTRAINT FK_Check_ImageTemplate FOREIGN KEY (template_id) REFERENCES dbo.Check_Template(id),
        CONSTRAINT FK_Check_ImageTask FOREIGN KEY (task_id) REFERENCES dbo.Check_Task(id),
        CONSTRAINT FK_Check_ImageUploader FOREIGN KEY (uploaded_by) REFERENCES dbo.ICT_ADDUSER(USERID)
    );
    CREATE INDEX IX_Check_ImageExpiry ON dbo.Check_Image(state, expires_at);
END;

IF OBJECT_ID(N'dbo.Check_ImageReference', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Check_ImageReference (
        image_id VARCHAR(40) NOT NULL,
        owner_kind VARCHAR(10) NOT NULL,
        owner_id VARCHAR(40) NOT NULL,
        template_id VARCHAR(40) NULL,
        version_id VARCHAR(40) NULL,
        task_id VARCHAR(40) NULL,
        record_id VARCHAR(40) NULL,
        CONSTRAINT PK_Check_ImageReference PRIMARY KEY (image_id, owner_kind, owner_id),
        CONSTRAINT CK_Check_ImageReferenceOwner CHECK (owner_kind IN ('draft', 'version', 'task', 'record')),
        CONSTRAINT FK_Check_RefImage FOREIGN KEY (image_id) REFERENCES dbo.Check_Image(id),
        CONSTRAINT FK_Check_RefTemplate FOREIGN KEY (template_id) REFERENCES dbo.Check_Template(id),
        CONSTRAINT FK_Check_RefVersion FOREIGN KEY (version_id) REFERENCES dbo.Check_TemplateVersion(id),
        CONSTRAINT FK_Check_RefTask FOREIGN KEY (task_id) REFERENCES dbo.Check_Task(id),
        CONSTRAINT FK_Check_RefRecord FOREIGN KEY (record_id) REFERENCES dbo.Check_Record(id)
    );
    CREATE INDEX IX_Check_ReferenceOwner ON dbo.Check_ImageReference(owner_kind, owner_id);
END;

-- Idempotent seed; never reset a generation watermark on redeployment.
IF NOT EXISTS (SELECT 1 FROM dbo.Check_State WITH (UPDLOCK, HOLDLOCK) WHERE id = 1)
    INSERT INTO dbo.Check_State (id, revision, generation_checked_through) VALUES (1, 0, NULL);

COMMIT TRANSACTION;
