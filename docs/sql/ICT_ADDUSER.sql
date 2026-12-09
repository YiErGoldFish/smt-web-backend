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

 Date: 20/08/2026 14:31:49
*/


-- ----------------------------
-- Table structure for ICT_ADDUSER
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[ICT_ADDUSER]') AND type IN ('U'))
	DROP TABLE [dbo].[ICT_ADDUSER]
GO

CREATE TABLE [dbo].[ICT_ADDUSER] (
  [USERID] char(8) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [USERNAME] nchar(20) COLLATE Chinese_PRC_CI_AS  NULL,
  [USERPASS] char(20) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [USERGRANT] char(10) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [USERSECTION] nchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [ICTADDGRANT] int  NULL,
  [RACKGRANT] int  NULL,
  [FTRECIPEGRANT] int  NULL,
  [SAMPLEGRANT] int  NULL,
  [GlASSGRANT] int  NULL,
  [CHECKGRANT] int  NULL,
  [PRODUCTIONGRANT] int  NULL,
  [INQUIREGRANT] int  NULL,
  [KNOWLEDGEGRANT] int  NULL,
  [APPSTOREGRANT] int  NULL
)
GO

ALTER TABLE [dbo].[ICT_ADDUSER] SET (LOCK_ESCALATION = TABLE)
GO

EXEC sp_addextendedproperty
'MS_Description', N'工號',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'USERID'
GO

EXEC sp_addextendedproperty
'MS_Description', N'姓名',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'USERNAME'
GO

EXEC sp_addextendedproperty
'MS_Description', N'密碼',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'USERPASS'
GO

EXEC sp_addextendedproperty
'MS_Description', N'權限',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'USERGRANT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'課別',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'USERSECTION'
GO

EXEC sp_addextendedproperty
'MS_Description', N'ICT數據維護檔位：0不可訪問/1查詢與導出/2上傳標準/3刪除標準',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'ICTADDGRANT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'料塔數據檔位：0不可訪問/1只讀/2維護數據',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'RACKGRANT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'點檢維護檔位：0不可訪問/1查看本課/2登記修改導入/3刪除/4跨課別查看',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'SAMPLEGRANT'
GO

EXEC sp_addextendedproperty
'MS_Description', N'玻璃出入庫檔位：0不可訪問/1查看/2登記與流轉/3審核與報廢/4刪除記錄',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'GlASSGRANT'
GO


EXEC sp_addextendedproperty
'MS_Description', N'開班點檢檔位：0不可訪問/1只讀/2執行點檢/3維護配置',
'SCHEMA', N'dbo',
'TABLE', N'ICT_ADDUSER',
'COLUMN', N'CHECKGRANT'
GO


-- ----------------------------
-- Primary Key structure for table ICT_ADDUSER
-- ----------------------------
ALTER TABLE [dbo].[ICT_ADDUSER] ADD CONSTRAINT [PK__ICT_ADDU__7B9E7F350237E0BD] PRIMARY KEY CLUSTERED ([USERID])
WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON)  
ON [PRIMARY]
GO

