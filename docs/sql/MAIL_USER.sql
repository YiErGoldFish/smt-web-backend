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

 Date: 01/09/2026 15:11:31
*/


-- ----------------------------
-- Table structure for MAIL_USER
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[MAIL_USER]') AND type IN ('U'))
	DROP TABLE [dbo].[MAIL_USER]
GO

CREATE TABLE [dbo].[MAIL_USER] (
  [TOUSER] char(50) COLLATE Chinese_PRC_CI_AS  NULL,
  [MAILTYPE] char(20) COLLATE Chinese_PRC_CI_AS  NULL,
  [SECTIONCODE] nchar(8) COLLATE Chinese_PRC_CI_AS  NULL
)
GO

ALTER TABLE [dbo].[MAIL_USER] SET (LOCK_ESCALATION = TABLE)
GO

