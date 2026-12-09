/*
模块权限数据迁移（配合 app/core/permissions.py）
================================================
列已由人工建好，本脚本只做数据整形，不改表结构。

档位上限：
  PRODUCTIONGRANT 0~2   INQUIREGRANT 0~2
  SAMPLEGRANT     0~4   ICTADDGRANT  0~3
  CHECKGRANT      0~3   RACKGRANT    0~2
  GlASSGRANT      0~4   KNOWLEDGEGRANT 0~3   APPSTOREGRANT 0~3

不碰 FTRECIPEGRANT（其他线上软件共用）
不碰 RACKCLEANGRANT（料架清理本轮不接入）

执行顺序：A → B → C（C 只能执行一次）→ D 核对
*/

USE [SMT_DEMO]
GO

-- ---------------------------------------------------------------
-- A. NULL 填默认档（可重复执行）
--    production / inquire / knowledge / appstore 默认 1：保持现有用户可用，
--    避免一上线整站变灰；其余模块默认 0（需逐人开通）
-- ---------------------------------------------------------------
UPDATE [dbo].[ICT_ADDUSER]
SET [PRODUCTIONGRANT] = 1
WHERE [PRODUCTIONGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [INQUIREGRANT] = 1
WHERE [INQUIREGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [KNOWLEDGEGRANT] = 1
WHERE [KNOWLEDGEGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [APPSTOREGRANT] = 1
WHERE [APPSTOREGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [SAMPLEGRANT] = 0
WHERE [SAMPLEGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [ICTADDGRANT] = 0
WHERE [ICTADDGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [RACKGRANT] = 0
WHERE [RACKGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [GlASSGRANT] = 0
WHERE [GlASSGRANT] IS NULL
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [CHECKGRANT] = 0
WHERE [CHECKGRANT] IS NULL
GO

-- ---------------------------------------------------------------
-- B. 越界值夹到 [0, 上限]（可重复执行）
--    负数一律归 0；高于上限取上限
-- ---------------------------------------------------------------
UPDATE [dbo].[ICT_ADDUSER]
SET [PRODUCTIONGRANT]  = CASE WHEN [PRODUCTIONGRANT]  < 0 THEN 0 WHEN [PRODUCTIONGRANT]  > 2 THEN 2 ELSE [PRODUCTIONGRANT]  END,
    [INQUIREGRANT]     = CASE WHEN [INQUIREGRANT]     < 0 THEN 0 WHEN [INQUIREGRANT]     > 2 THEN 2 ELSE [INQUIREGRANT]     END,
    [SAMPLEGRANT]      = CASE WHEN [SAMPLEGRANT]      < 0 THEN 0 WHEN [SAMPLEGRANT]      > 4 THEN 4 ELSE [SAMPLEGRANT]      END,
    [ICTADDGRANT]      = CASE WHEN [ICTADDGRANT]      < 0 THEN 0 WHEN [ICTADDGRANT]      > 3 THEN 3 ELSE [ICTADDGRANT]      END,
    [CHECKGRANT]       = CASE WHEN [CHECKGRANT]       < 0 THEN 0 WHEN [CHECKGRANT]       > 3 THEN 3 ELSE [CHECKGRANT]       END,
    [RACKGRANT]        = CASE WHEN [RACKGRANT]        < 0 THEN 0 WHEN [RACKGRANT]        > 2 THEN 2 ELSE [RACKGRANT]        END,
    [GlASSGRANT]       = CASE WHEN [GlASSGRANT]       < 0 THEN 0 WHEN [GlASSGRANT]       > 4 THEN 4 ELSE [GlASSGRANT]       END,
    [KNOWLEDGEGRANT]   = CASE WHEN [KNOWLEDGEGRANT]   < 0 THEN 0 WHEN [KNOWLEDGEGRANT]   > 3 THEN 3 ELSE [KNOWLEDGEGRANT]   END,
    [APPSTOREGRANT]    = CASE WHEN [APPSTOREGRANT]    < 0 THEN 0 WHEN [APPSTOREGRANT]    > 3 THEN 3 ELSE [APPSTOREGRANT]    END
WHERE [PRODUCTIONGRANT]  < 0 OR [PRODUCTIONGRANT]  > 2
   OR [INQUIREGRANT]     < 0 OR [INQUIREGRANT]     > 2
   OR [SAMPLEGRANT]      < 0 OR [SAMPLEGRANT]      > 4
   OR [ICTADDGRANT]      < 0 OR [ICTADDGRANT]      > 3
   OR [CHECKGRANT]       < 0 OR [CHECKGRANT]       > 3
   OR [RACKGRANT]        < 0 OR [RACKGRANT]        > 2
   OR [GlASSGRANT]       < 0 OR [GlASSGRANT]       > 4
   OR [KNOWLEDGEGRANT]   < 0 OR [KNOWLEDGEGRANT]   > 3
   OR [APPSTOREGRANT]    < 0 OR [APPSTOREGRANT]    > 3
GO

-- ---------------------------------------------------------------
-- C. 旧 0/1 语义升级为多档（⚠️ 只执行一次；重复执行会把人工设回的 1 档再抬一档）
--    旧 1 档 = "有该模块操作权"，统一升到 2 档：
--      ICTADDGRANT 1 → 2（查询+上传；删除仍需升到 3）
--      RACKGRANT   1 → 2（维护数据）
--      SAMPLEGRANT 1 → 2（登记与修改；导入本就在 2 档）
--      GlASSGRANT  1 → 2（登记与流转；审核/报废/删除需再升）
--    CHECKGRANT 原本就是 0~3，无需迁移
-- ---------------------------------------------------------------
UPDATE [dbo].[ICT_ADDUSER]
SET [ICTADDGRANT] = 2
WHERE [ICTADDGRANT] = 1
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [RACKGRANT] = 2
WHERE [RACKGRANT] = 1
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [SAMPLEGRANT] = 2
WHERE [SAMPLEGRANT] = 1
GO

UPDATE [dbo].[ICT_ADDUSER]
SET [GlASSGRANT] = 2
WHERE [GlASSGRANT] = 1
GO

-- ---------------------------------------------------------------
-- D. 核对：按模块可用人数看结果，确认没有人被意外清空
-- ---------------------------------------------------------------
SELECT
    SUM(CASE WHEN [USERGRANT] = 'admin' THEN 1 ELSE 0 END) AS 管理员,
    SUM(CASE WHEN [PRODUCTIONGRANT] >= 1 THEN 1 ELSE 0 END) AS 生产可看,
    SUM(CASE WHEN [INQUIREGRANT]    >= 1 THEN 1 ELSE 0 END) AS 查询可用,
    SUM(CASE WHEN [SAMPLEGRANT]     >= 1 THEN 1 ELSE 0 END) AS 点检可用,
    SUM(CASE WHEN [ICTADDGRANT]     >= 1 THEN 1 ELSE 0 END) AS ICT可用,
    SUM(CASE WHEN [CHECKGRANT]      >= 1 THEN 1 ELSE 0 END) AS 开班点检可用,
    SUM(CASE WHEN [RACKGRANT]       >= 1 THEN 1 ELSE 0 END) AS 料塔可用,
    SUM(CASE WHEN [GlASSGRANT]      >= 1 THEN 1 ELSE 0 END) AS 玻璃可用,
    SUM(CASE WHEN [KNOWLEDGEGRANT]  >= 1 THEN 1 ELSE 0 END) AS 知识库可用,
    SUM(CASE WHEN [APPSTOREGRANT]   >= 1 THEN 1 ELSE 0 END) AS 应用商店可用,
    COUNT(*) AS 总账户数
FROM [dbo].[ICT_ADDUSER]
GO
