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

 Date: 18/08/2026 18:12:03
*/


-- ----------------------------
-- Table structure for Knowledge_Information
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[Knowledge_Information]') AND type IN ('U'))
	DROP TABLE [dbo].[Knowledge_Information]
GO

CREATE TABLE [dbo].[Knowledge_Information] (
  [ID] int  NOT NULL,
  [FileName] nvarchar(30) COLLATE Chinese_PRC_CI_AS  NULL,
  [FileType] nvarchar(10) COLLATE Chinese_PRC_CI_AS  NULL,
  [USERID] nvarchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [SECTION] nvarchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [Date] datetime DEFAULT getdate() NULL,
  [FileSize] nvarchar(6) COLLATE Chinese_PRC_CI_AS  NULL,
  [USERNAME] nvarchar(10) COLLATE Chinese_PRC_CI_AS  NULL,
  [CLASS] nvarchar(30) COLLATE Chinese_PRC_CI_AS  NULL
)
GO

ALTER TABLE [dbo].[Knowledge_Information] SET (LOCK_ESCALATION = TABLE)
GO

EXEC sp_addextendedproperty
'MS_Description', N'知识库序列号',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'ID'
GO

EXEC sp_addextendedproperty
'MS_Description', N'知识文件名',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'FileName'
GO

EXEC sp_addextendedproperty
'MS_Description', N'知识文件后缀',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'FileType'
GO

EXEC sp_addextendedproperty
'MS_Description', N'使用者工号',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'USERID'
GO

EXEC sp_addextendedproperty
'MS_Description', N'所属课别',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'SECTION'
GO

EXEC sp_addextendedproperty
'MS_Description', N'日期',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'Date'
GO

EXEC sp_addextendedproperty
'MS_Description', N'文件大小',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'FileSize'
GO

EXEC sp_addextendedproperty
'MS_Description', N'使用者名字',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'USERNAME'
GO

EXEC sp_addextendedproperty
'MS_Description', N'知识类别',
'SCHEMA', N'dbo',
'TABLE', N'Knowledge_Information',
'COLUMN', N'CLASS'
GO


-- ----------------------------
-- Primary Key structure for table Knowledge_Information
-- ----------------------------
ALTER TABLE [dbo].[Knowledge_Information] ADD CONSTRAINT [PK__Knowledg__3214EC2796FB7287] PRIMARY KEY CLUSTERED ([ID])
WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON)  
ON [PRIMARY]
GO

