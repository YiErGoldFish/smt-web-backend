-- ============================================
-- HistoryWork_Search 表索引创建脚本
-- 根据一键查询接口的查询条件优化
-- ============================================

-- 1. 主查询索引：覆盖最常用的日期范围 + LOTID 查询
--    适用于：按日期范围查询，可能叠加 LOTID/STATION/TYPE 过滤
CREATE NONCLUSTERED INDEX IX_HistoryWork_Search_WorkDateStd_LotId
ON dbo.HistoryWork_Search (WORKDATE_STD DESC, LOTID)
INCLUDE (STATION, TYPE, NETPATH, WORKDATE);
GO

-- 2. LOTID 精确查询索引
--    适用于：按批次号精确查询（get_by_lotid）
CREATE NONCLUSTERED INDEX IX_HistoryWork_Search_LotId
ON dbo.HistoryWork_Search (LOTID)
INCLUDE (WORKDATE_STD, WORKDATE, STATION, TYPE, NETPATH);
GO

-- 3. STATION 筛选索引
--    适用于：按站点过滤 + 日期排序
CREATE NONCLUSTERED INDEX IX_HistoryWork_Search_Station_WorkDateStd
ON dbo.HistoryWork_Search (STATION, WORKDATE_STD DESC)
INCLUDE (LOTID, TYPE, NETPATH, WORKDATE);
GO

-- 4. TYPE 筛选索引
--    适用于：按文件类型过滤 + 日期排序
CREATE NONCLUSTERED INDEX IX_HistoryWork_Search_Type_WorkDateStd
ON dbo.HistoryWork_Search (TYPE, WORKDATE_STD DESC)
INCLUDE (LOTID, STATION, NETPATH, WORKDATE);
GO

-- 5. 筛选项去重查询优化（可选，如果 get_filters 慢）
CREATE NONCLUSTERED INDEX IX_HistoryWork_Search_Type_Distinct
ON dbo.HistoryWork_Search (TYPE)
WHERE TYPE IS NOT NULL;
GO

CREATE NONCLUSTERED INDEX IX_HistoryWork_Search_Station_Distinct
ON dbo.HistoryWork_Search (STATION)
WHERE STATION IS NOT NULL;
GO

-- ============================================
-- 验证索引创建
-- ============================================
SELECT 
    i.name AS IndexName,
    i.type_desc AS IndexType,
    STUFF((
        SELECT ', ' + c.name
        FROM sys.index_columns ic
        JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
        ORDER BY ic.key_ordinal
        FOR XML PATH('')
    ), 1, 2, '') AS KeyColumns,
    STUFF((
        SELECT ', ' + c.name
        FROM sys.index_columns ic
        JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 1
        ORDER BY ic.key_ordinal
        FOR XML PATH('')
    ), 1, 2, '') AS IncludeColumns
FROM sys.indexes i
WHERE i.object_id = OBJECT_ID('dbo.HistoryWork_Search')
ORDER BY i.index_id;
GO
