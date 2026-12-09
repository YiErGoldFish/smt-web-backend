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

 Date: 19/08/2026 09:03:38
*/


-- ----------------------------
-- Table structure for HistoryWork_Search
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[HistoryWork_Search]') AND type IN ('U'))
	DROP TABLE [dbo].[HistoryWork_Search]
GO

CREATE TABLE [dbo].[HistoryWork_Search] (
  [LOTID] varchar(28) COLLATE Chinese_PRC_CI_AS  NULL,
  [WORKDATE] varchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [STATION] varchar(4) COLLATE Chinese_PRC_CI_AS  NULL,
  [TYPE] varchar(3) COLLATE Chinese_PRC_CI_AS  NULL,
  [NETPATH] nvarchar(200) COLLATE Chinese_PRC_CI_AS  NULL,
  [WORKDATE_STD] AS (case when [WORKDATE] like '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' then [WORKDATE] when [WORKDATE] like '[0-9][0-9]_[0-9][0-9]_[0-9][0-9]' then '20'+replace([WORKDATE],'_','')  end) PERSISTED
)
GO

ALTER TABLE [dbo].[HistoryWork_Search] SET (LOCK_ESCALATION = TABLE)
GO

