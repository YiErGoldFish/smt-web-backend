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

 Date: 23/09/2025 08:35:35
*/


-- ----------------------------
-- Table structure for Sample_MainTain
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[Sample_MainTain]') AND type IN ('U'))
	DROP TABLE [dbo].[Sample_MainTain]
GO

CREATE TABLE [dbo].[Sample_MainTain] (
  [SAMP_MODEL] char(13) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_SN] nchar(20) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_STATION] nchar(20) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_RESULT] nchar(20) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_BTIME] nchar(10) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_ETIME] nchar(10) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_OWNER] nchar(20) COLLATE Chinese_PRC_CI_AS  NULL,
  [SAMP_STATE] nchar(40) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SAMP_ADDER] nchar(20) COLLATE Chinese_PRC_CI_AS  NULL,
  [WARNINGTIME] int  NULL,
  [ID] int  IDENTITY(1,1) NOT NULL
)
GO

ALTER TABLE [dbo].[Sample_MainTain] SET (LOCK_ESCALATION = TABLE)
GO

EXEC sp_addextendedproperty
'MS_Description', N'Sample機種名稱',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_MODEL'
GO

EXEC sp_addextendedproperty
'MS_Description', N'Sample SN',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_SN'
GO

EXEC sp_addextendedproperty
'MS_Description', N'站點',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_STATION'
GO

EXEC sp_addextendedproperty
'MS_Description', N'點檢結果',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_RESULT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'開始使用時間',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_BTIME'
GO

EXEC sp_addextendedproperty
'MS_Description', N'使用有效期',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_ETIME'
GO

EXEC sp_addextendedproperty
'MS_Description', N'負責人',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_OWNER'
GO

EXEC sp_addextendedproperty
'MS_Description', N'狀態',
'SCHEMA', N'dbo',
'TABLE', N'Sample_MainTain',
'COLUMN', N'SAMP_STATE'
GO


-- ----------------------------
-- Auto increment value for Sample_MainTain
-- ----------------------------
DBCC CHECKIDENT ('[dbo].[Sample_MainTain]', RESEED, 5)
GO


-- ----------------------------
-- Primary Key structure for table Sample_MainTain
-- ----------------------------
ALTER TABLE [dbo].[Sample_MainTain] ADD CONSTRAINT [PK__Sample_M__3214EC278FBA181F] PRIMARY KEY CLUSTERED ([ID])
WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON)  
ON [PRIMARY]
GO

