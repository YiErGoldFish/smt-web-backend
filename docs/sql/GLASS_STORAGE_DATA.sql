/*
 Navicat Premium Data Transfer

 Source Server         : OurSqlServer
 Source Server Type    : SQL Server
 Source Server Version : 12002000
 Source Host           : db.example.com:1433
 Source Catalog        : SMT_DEMO
 Source Schema         : dbo

 Target Server Type    : SQL Server
 Target Server Version : 12002000
 File Encoding         : 65001

 Date: 19/08/2026 09:02:43
*/


-- ----------------------------
-- Table structure for GLASS_STORAGE_DATA
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[GLASS_STORAGE_DATA]') AND type IN ('U'))
	DROP TABLE [dbo].[GLASS_STORAGE_DATA]
GO

CREATE TABLE [dbo].[GLASS_STORAGE_DATA] (
  [ID] varchar(13) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [MODEL] varchar(15) COLLATE Chinese_PRC_CI_AS  NULL,
  [PanleID] varchar(15) COLLATE Chinese_PRC_CI_AS  NULL,
  [PanleDescribe] varchar(13) COLLATE Chinese_PRC_CI_AS  NULL,
  [STORAGE] varchar(6) COLLATE Chinese_PRC_CI_AS  NULL,
  [STATE] int  NULL,
  [INDATE] datetime2(7)  NULL,
  [USERID] varchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [OUTDATE] datetime2(7)  NULL,
  [SCRAPDATE] datetime2(7)  NULL,
  [SECTION] nchar(8) COLLATE Chinese_PRC_CI_AS  NULL
)
GO

ALTER TABLE [dbo].[GLASS_STORAGE_DATA] SET (LOCK_ESCALATION = TABLE)
GO

EXEC sp_addextendedproperty
'MS_Description', N'条码',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'ID'
GO

EXEC sp_addextendedproperty
'MS_Description', N'机种',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'MODEL'
GO

EXEC sp_addextendedproperty
'MS_Description', N'料号ID',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'PanleID'
GO

EXEC sp_addextendedproperty
'MS_Description', N'料号描述',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'PanleDescribe'
GO

EXEC sp_addextendedproperty
'MS_Description', N'储位',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'STORAGE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'状态（0:待入库,1:在库，2:出库，3:报废，4:审核中,5:过审核）',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'STATE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'入库操作日期',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'INDATE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'操作人员',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'USERID'
GO

EXEC sp_addextendedproperty
'MS_Description', N'出库操作日期',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'OUTDATE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'报废操作日期',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'SCRAPDATE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'课别',
'SCHEMA', N'dbo',
'TABLE', N'GLASS_STORAGE_DATA',
'COLUMN', N'SECTION'
GO


-- ----------------------------
-- Primary Key structure for table GLASS_STORAGE_DATA
-- ----------------------------
ALTER TABLE [dbo].[GLASS_STORAGE_DATA] ADD CONSTRAINT [PK__GLASS_ST__3214EC27DB6C2370] PRIMARY KEY CLUSTERED ([ID])
WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON)  
ON [PRIMARY]
GO

