"""
生产分析资源路由（/api/v1/production）
======================================
RESTful 约定（旧项目 7 个接口的收敛结果）：
- GET /production/filters    筛选项（区域/线别/工序/工位/机型/治具，取最近 30 天真实数据）
- GET /production/dashboard  看板整包：KPI + 趋势 + 全部维度汇总
- GET /production/cards      KPI 卡片（可单独刷新）
- GET /production/output     良率/产量趋势
- GET /production/downtime   宕机信息（四张产量表不含停机记录，501 占位）
- GET /production/targets    目标值读取（合并旧 zdhtarget/get + sdxtarget/get）
- PUT /production/targets    目标值更新（合并旧 zdhtarget/set + sdxtarget/set）

数据源：ICT_WORK_DATA / BMW_WORK_DATA / FT_WORK_DATA / GM_DATA，
口径统一在 app/services/work_data_service.py。
"""
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.core.response import success
from app.dependencies.auth import CurrentUser
from app.dependencies.permissions import require_module
from app.schemas.exception import BusinessException, ErrorCode
from app.schemas.production import LineType, TargetUpdate
from app.services.production_service import ProductionService

production_api = APIRouter(
    prefix="/api/v1/production",
    tags=["Production"],
)

def _parse_selected(value: Optional[str]) -> date:
    if not value:
        return date.today()
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message="日期格式应为 YYYY-MM-DD",
            status_code=400,
        )


@production_api.get("/filters")
async def get_filters(
    days: int = Query(30, ge=1, le=180, description="参考最近 N 天的数据推导筛选项"),
    user: CurrentUser = Depends(require_module("production", 1)),
    service: ProductionService = Depends(),
):
    """筛选项：区域 / 线别（含区域与工序） / 工序 / 工位 / 机型 / 治具"""
    data = await service.get_filters(days)
    return success(data=data)


@production_api.get("/dashboard")
async def get_dashboard(
    work_date: Optional[str] = Query(None, alias="date", description="开班日 YYYY-MM-DD，缺省为当天"),
    shift: str = Query("all", pattern="^(all|day|night)$", description="班次：all/day/night"),
    area: str = Query("all", description="区域，all 表示全部"),
    line: str = Query("all", description="线别，all 表示全部"),
    process: str = Query("all", description="工序，all 表示全部"),
    days: int = Query(14, ge=1, le=60, description="趋势天数"),
    user: CurrentUser = Depends(require_module("production", 1)),
    service: ProductionService = Depends(),
):
    """看板整包：KPI + 近 N 天趋势 + 六个维度汇总"""
    selected = _parse_selected(work_date)
    data = await service.get_dashboard(selected, shift, area, line, process, days)
    return success(data=data)


@production_api.get("/cards")
async def get_cards(
    work_date: Optional[str] = Query(None, alias="date", description="开班日 YYYY-MM-DD"),
    shift: str = Query("all", pattern="^(all|day|night)$", description="班次：all/day/night"),
    area: str = Query("all", description="区域，all 表示全部"),
    line: str = Query("all", description="线别，all 表示全部"),
    process: str = Query("all", description="工序，all 表示全部"),
    user: CurrentUser = Depends(require_module("production", 1)),
    service: ProductionService = Depends(),
):
    """KPI 卡片：产出、良率、NG、直通率、未达标工位（对比前一开班日）"""
    selected = _parse_selected(work_date)
    data = await service.get_cards(selected, shift, area, line, process)
    return success(data=data)


@production_api.get("/output")
async def get_output(
    work_date: Optional[str] = Query(None, alias="date", description="开班日 YYYY-MM-DD"),
    shift: str = Query("all", pattern="^(all|day|night)$", description="班次：all/day/night"),
    area: str = Query("all", description="区域，all 表示全部"),
    line: str = Query("all", description="线别，all 表示全部"),
    process: str = Query("all", description="工序，all 表示全部"),
    days: int = Query(14, ge=1, le=60, description="趋势天数"),
    user: CurrentUser = Depends(require_module("production", 1)),
    service: ProductionService = Depends(),
):
    """产量/良率趋势（白班、夜班分列，按开班日归属）"""
    selected = _parse_selected(work_date)
    data = await service.get_output(selected, shift, area, line, process, days)
    return success(data=data)


@production_api.get("/downtime")
async def get_downtime(
    line: Optional[str] = Query(None, description="线体"),
    station: Optional[str] = Query(None, description="站点"),
    shift: Optional[str] = Query(None, description="班次"),
    date: Optional[str] = Query(None, description="日期（YYYY-MM-DD），缺省为当天"),
    user: CurrentUser = Depends(require_module("production", 1)),
    service: ProductionService = Depends(),
):
    """宕机/错误信息（替代旧 /line/details/zdh/errordata）"""
    data = await service.get_downtime(line, station, shift, date)
    return success(data=data)


@production_api.get("/targets")
async def get_targets(
    line_type: LineType = Query(..., description="线体类型：zdh=自动线，sdx=手动线"),
    user: CurrentUser = Depends(require_module("production", 1)),
    service: ProductionService = Depends(),
):
    """
    读取目标值配置（合并旧 zdhtarget/get + sdxtarget/get）
    - 返回 {line_type, headers, rows}
    """
    data = await service.get_targets(line_type)
    return success(data=data)


@production_api.put("/targets")
async def set_targets(
    payload: TargetUpdate,
    line_type: LineType = Query(..., description="线体类型：zdh=自动线，sdx=手动线"),
    user: CurrentUser = Depends(require_module("production", 2)),
    service: ProductionService = Depends(),
):
    """
    整体更新目标值配置（合并旧 zdhtarget/set + sdxtarget/set）
    - body 的 rows 整体替换数据区（表头保持不变）
    """
    data = await service.set_targets(line_type, payload)
    return success(data=data, message="目标值更新成功")