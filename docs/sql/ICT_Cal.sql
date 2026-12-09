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

 Date: 20/08/2026 10:11:30
*/


-- ----------------------------
-- Table structure for ICT_Cal
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[ICT_Cal]') AND type IN ('U'))
	DROP TABLE [dbo].[ICT_Cal]
GO

CREATE TABLE [dbo].[ICT_Cal] (
  [MODEL] char(15) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [STEP] int  NOT NULL,
  [PARTNAME] nchar(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [BOMVALUE] nchar(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [STANDVALUE] nchar(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [COMPVALUE] nchar(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [UPLIMIT] nchar(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [LOLIMIT] nchar(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [TYPE] char(80) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [SITE] char(10) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [STATION] char(10) COLLATE Chinese_PRC_CI_AS  NULL,
  [ADDUSER] char(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [UPDATETIME] datetime DEFAULT getdate() NULL,
  [SOURCE] nchar(3) COLLATE Chinese_PRC_CI_AS  NULL
)
GO

ALTER TABLE [dbo].[ICT_Cal] SET (LOCK_ESCALATION = TABLE)
GO

EXEC sp_addextendedproperty
'MS_Description', N'機種',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'MODEL'
GO

EXEC sp_addextendedproperty
'MS_Description', N'步驟編號',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'STEP'
GO

EXEC sp_addextendedproperty
'MS_Description', N'零件名稱',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'PARTNAME'
GO

EXEC sp_addextendedproperty
'MS_Description', N'BOM值',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'BOMVALUE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'标准值',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'STANDVALUE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'補償值',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'COMPVALUE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'上限',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'UPLIMIT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'下限',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'LOLIMIT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'形態',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'TYPE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'位置',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'SITE'
GO

EXEC sp_addextendedproperty
'MS_Description', N'类型',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'STATION'
GO

EXEC sp_addextendedproperty
'MS_Description', N'用户',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'ADDUSER'
GO

EXEC sp_addextendedproperty
'MS_Description', N'更新时间',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'UPDATETIME'
GO

EXEC sp_addextendedproperty
'MS_Description', N'来源',
'SCHEMA', N'dbo',
'TABLE', N'ICT_Cal',
'COLUMN', N'SOURCE'
GO

