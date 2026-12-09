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

 Date: 24/11/2026 08:26:31
*/


-- ----------------------------
-- Table structure for ICT_WORK_DATA
-- ----------------------------
IF EXISTS (SELECT * FROM sys.all_objects WHERE object_id = OBJECT_ID(N'[dbo].[ICT_WORK_DATA]') AND type IN ('U'))
	DROP TABLE [dbo].[ICT_WORK_DATA]
GO

CREATE TABLE [dbo].[ICT_WORK_DATA] (
  [STATION] varchar(20) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [MODEL] varchar(15) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [DATE] varchar(8) COLLATE Chinese_PRC_CI_AS  NOT NULL,
  [nWhite] int DEFAULT 0 NULL,
  [okWhite] int DEFAULT 0 NULL,
  [ngWhite] int DEFAULT 0 NULL,
  [ngRateWhite] varchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [nBlack] int DEFAULT 0 NULL,
  [okBlack] int DEFAULT 0 NULL,
  [ngBlack] int DEFAULT 0 NULL,
  [ngRateBlack] varchar(8) COLLATE Chinese_PRC_CI_AS  NULL,
  [STATTYPE] varchar(10) COLLATE Chinese_PRC_CI_AS  NULL
)
GO

ALTER TABLE [dbo].[ICT_WORK_DATA] SET (LOCK_ESCALATION = TABLE)
GO


-- ----------------------------
-- Uniques structure for table ICT_WORK_DATA
-- ----------------------------
ALTER TABLE [dbo].[ICT_WORK_DATA] ADD CONSTRAINT [UQ_STATION_MODEL_DATE] UNIQUE NONCLUSTERED ([STATION] ASC, [MODEL] ASC, [DATE] ASC)
WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON)  
ON [PRIMARY]
GO

