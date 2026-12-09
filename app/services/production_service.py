"""
生产分析服务层
==============
提供 /api/v1/production 资源的业务逻辑。

已实现：
- targets：目标值配置读写（数据源为 static/TargetSetting_{ZDH|SDX}.xlsx，与旧项目一致）
- filters/dashboard/cards/output：四张产量表（ICT/BMW/FT/GM）的真实数据，
  统一归一后提供看板 KPI、趋势与多维汇总
- downtime：四张表不含停机记录，仍为 501 占位
"""
from datetime import date, timedelta
from typing import Optional

from app.core import excel
from app.core.storage import TARGET_FILES
from app.schemas.production import LineType, TargetUpdate
from app.schemas.exception import BusinessException, ErrorCode
from app.services import work_data_service as work_data


class ProductionService:
    """
    生产分析服务：目标值基于 Excel 配置文件读写，
    与旧项目 /line/setting/{zdh|sdx}target 的数据源保持一致；
    看板数据来自 work_data_service 对四张产量表的统一归一。
    """

    @staticmethod
    def _not_implemented(feature: str, reason: str):
        raise BusinessException(
            code=ErrorCode.NOT_IMPLEMENTED,
            message=f"生产分析[{feature}]暂未接入（{reason}）",
            status_code=501,
        )

    # ---------- 目标值 ----------

    async def get_targets(self, line_type: LineType) -> dict:
        """读取目标值配置（合并替代旧 zdhtarget/get + sdxtarget/get）"""
        path = TARGET_FILES[line_type.value]
        if not path.exists():
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"目标值配置表不存在: {path.name}",
                status_code=404,
            )
        headers, rows = excel.read_sheet(path)
        return {
            "line_type": line_type.value,
            "headers": headers,
            "rows": rows,
        }

    async def set_targets(self, line_type: LineType, payload: TargetUpdate) -> dict:
        """整体更新目标值配置（合并替代旧 zdhtarget/set + sdxtarget/set）"""
        path = TARGET_FILES[line_type.value]
        headers, _ = excel.read_sheet(path)
        if not headers:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"目标值配置表不存在: {path.name}",
                status_code=404,
            )
        excel.write_sheet(path, headers, payload.rows)
        return {"line_type": line_type.value, "row_count": len(payload.rows)}

    # ---------- 产量看板（四张 WORK_DATA 表） ----------

    async def get_filters(self, days: int = 30) -> dict:
        """筛选项：以最近 N 天出现过的真实数据为准"""
        end = date.today()
        start = end - timedelta(days=max(days, 1) - 1)
        rows = await work_data.fetch_rows(start, end)
        data = work_data.build_filters(rows)
        data["today"] = end.isoformat()
        return data

    async def get_dashboard(
        self,
        selected: date,
        shift: str,
        area: str,
        line: str,
        process: str,
        days: int,
    ) -> dict:
        """看板整包数据：KPI + 趋势 + 全部维度汇总"""
        start = selected - timedelta(days=max(days, 1) - 1)
        rows = await work_data.fetch_rows(start, selected)
        return work_data.build_dashboard(rows, selected, shift, area, line, process, days)

    async def get_cards(
        self,
        selected: date,
        shift: str,
        area: str,
        line: str,
        process: str,
    ) -> dict:
        """KPI 卡片（对比前一开班日）"""
        rows = await work_data.fetch_rows(selected - timedelta(days=1), selected)
        return work_data.build_cards(rows, selected, shift, area, line, process)

    async def get_output(
        self,
        selected: date,
        shift: str,
        area: str,
        line: str,
        process: str,
        days: int,
    ) -> dict:
        """良率 / 产量趋势（近 N 天，按开班日）"""
        start = selected - timedelta(days=max(days, 1) - 1)
        rows = await work_data.fetch_rows(start, selected)
        return work_data.build_output(rows, selected, shift, area, line, process, days)

    async def get_downtime(
        self,
        line: Optional[str],
        station: Optional[str],
        shift: Optional[str],
        date_str: Optional[str],
    ) -> dict:
        """宕机/错误信息：四张产量表不含停机记录，需另行接入报警表"""
        self._not_implemented("宕机信息", "四张产量表不含停机记录，需接入报警表")