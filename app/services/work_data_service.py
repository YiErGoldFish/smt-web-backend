"""
生产看板真实数据服务
====================
把四张按日聚合的产量表统一成同一个事实：

    ICT_WORK_DATA / BMW_WORK_DATA / FT_WORK_DATA / GM_DATA
        -> 日期 × 班次(白/夜) × 区域 × 线别 × 工序 × 工位 × 机型 × 治具

四张表的差异（字段名、日期格式、班次形态）全部在本模块归一，
对外的接口只看到统一后的 WorkRow 与聚合结果。

口径约定（与现场确认）：
- WORKDATE / DATE 为开班日；夜班 20:00–次日 08:00 记在开班日
- 白/夜分别取 *White / *Black 列；GM_DATA 用 WORKCLASS=DAY/NIGHT 行
- 良率 = ok / total，优先用计数字段重算，不使用表里存成字符串的 rate
- 直通率 = 一次通过 / total，仅 BMW(ok1) 与 FT 有该口径
- 区域：ICT 取 STATTYPE，其余按线别前缀（AZV→BMW区、GM→GM区、ITI→ITI区）

数据量本身很小（BMW 历史量仅数千行），因此直接取原始行在 Python 里归一聚合，
不依赖数据库视图或额外 DDL。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text

from app.core.database import engine
from app.core.logging import logger
from app.schemas.exception import BusinessException, ErrorCode

PROCESS_TARGET: Dict[str, float] = {
    "ICT": 98.5,
    "BURN": 99.0,
    "FT": 97.5,
    "GM": 98.2,
}
DEFAULT_TARGET = 98.0

AREA_ORDER = ["GM区", "BMW区", "ITI区", "其他"]
AREA_UNKNOWN = "其他"

GROUP_LABELS: Dict[str, str] = {
    "area": "区域",
    "line": "线别",
    "process": "工序",
    "station": "工位 / 机台",
    "model": "机型",
    "jig": "治具",
}

_LINE_AREA = {"AZV": "BMW区", "GM": "GM区", "ITI": "ITI区"}
_AREA_ALIASES = {
    "GM": "GM区",
    "GM区": "GM区",
    "BWM": "BMW区",
    "BWM区": "BMW区",
    "BMW": "BMW区",
    "BMW区": "BMW区",
    "ITI": "ITI区",
    "ITI区": "ITI区",
}


@dataclass(frozen=True, slots=True)
class WorkRow:
    """统一后的单条产量事实（已展开到班次）"""

    day: date
    shift: str  # day / night
    process: str  # ICT / BURN / FT / GM
    area: str
    line: str
    station: str
    model: str
    jig: str
    total: int
    ok: int
    ng: int
    fp: Optional[int]  # 一次通过数，None 表示该来源无此口径


# ---------------------------------------------------------------------------
# 归一化辅助
# ---------------------------------------------------------------------------

def parse_work_date(raw: Any) -> Optional[date]:
    """把 yyyyMMdd / yyyy-MM-dd / yyyy/MM/dd（含 nchar 补空格）解析成 date"""
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) < 8:
        return None
    try:
        return datetime.strptime(digits[:8], "%Y%m%d").date()
    except ValueError:
        return None


def _clean(value: Any) -> str:
    return str(value or "").strip()


def norm_line(raw: Any, fallback: Any = None) -> str:
    """线别归一：PCBA/AA05、AA05、azv-aa05 → AZV-AA05"""
    s = re.sub(r"^PCBA/", "", _clean(raw), flags=re.I).upper()
    if not s and fallback is not None:
        return norm_line(fallback)
    if not s:
        return ""
    if re.match(r"^[A-Z]+-.+$", s):
        return s
    if re.match(r"^AA\d+$", s):
        return f"AZV-{s}"
    return s


def _ict_line(station: str) -> str:
    """ICT 没有线别字段，从机台名还原：AZV-ICT-AA05→AZV-AA05，GM-CICT011C→GM-01"""
    s = _clean(station).upper()
    m = re.match(r"^([A-Z]+)-ICT-(.+)$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = re.match(r"^([A-Z]+)-CICT0*(\d+)1C$", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return norm_line(s)


def _area_of_line(line: str) -> str:
    prefix = line.split("-", 1)[0].upper() if line else ""
    return _LINE_AREA.get(prefix, AREA_UNKNOWN)


def norm_area(raw: Any, line: str) -> str:
    """区域归一：优先用表里的区域值（ICT.STATTYPE），否则按线别前缀推断"""
    s = _clean(raw)
    if s:
        mapped = _AREA_ALIASES.get(s) or _AREA_ALIASES.get(s.upper())
        if mapped:
            return mapped
    return _area_of_line(line)


def _build_row(
    day: Optional[date],
    shift: str,
    process: str,
    area: str,
    line: str,
    station: str,
    model: str,
    jig: str,
    n: Any,
    ok: Any,
    ng: Any,
    fp: Any = None,
) -> Optional[WorkRow]:
    if day is None:
        return None
    total = max(int(n or 0), 0)
    ok_n = max(int(ok or 0), 0)
    ng_n = max(int(ng or 0), 0)
    if total == 0:
        total = ok_n + ng_n
    if total == 0:
        return None
    ok_n = min(ok_n, total)
    if ng_n == 0:
        ng_n = max(total - ok_n, 0)
    fp_n: Optional[int] = None
    if fp is not None:
        fp_n = min(max(int(fp), 0), total)
    return WorkRow(
        day=day,
        shift=shift,
        process=process,
        area=area or AREA_UNKNOWN,
        line=line or "未标注",
        station=station or "未标注",
        model=model or "未标注",
        jig=jig or "",
        total=total,
        ok=ok_n,
        ng=ng_n,
        fp=fp_n,
    )


def _pick(row: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in row:
            return row.get(key)
    return None


def _shift_pairs(row: Dict[str, Any]) -> Iterable[Tuple[str, Any, Any, Any, Any]]:
    """把一行的白/夜列展开成两个班次（一次通过数兼容 fpwhite / okwhite1 两种键）"""
    yield (
        "day",
        row.get("nwhite"),
        row.get("okwhite"),
        row.get("ngwhite"),
        _pick(row, "fpwhite", "okwhite1"),
    )
    yield (
        "night",
        row.get("nblack"),
        row.get("okblack"),
        row.get("ngblack"),
        _pick(row, "fpblack", "okblack1"),
    )


def normalize(
    ict_rows: Sequence[Dict[str, Any]],
    bmw_rows: Sequence[Dict[str, Any]],
    ft_rows: Sequence[Dict[str, Any]],
    gm_rows: Sequence[Dict[str, Any]],
) -> List[WorkRow]:
    """四张原始表 → 统一事实列表"""
    rows: List[WorkRow] = []

    for r in ict_rows:
        day = parse_work_date(r.get("workdate"))
        station = _clean(r.get("station"))
        line = _ict_line(station)
        area = norm_area(r.get("stattype"), line)
        model = _clean(r.get("model")) or "未标注"
        for shift, n, ok, ng, _fp in _shift_pairs(r):
            row = _build_row(day, shift, "ICT", area, line, station, model, "", n, ok, ng)
            if row:
                rows.append(row)

    for r in bmw_rows:
        day = parse_work_date(r.get("workdate"))
        line = norm_line(r.get("line"), r.get("station"))
        area = norm_area(None, line)
        station = _clean(r.get("station"))
        equipment = _clean(r.get("equipment_no"))
        station = f"{station}#{equipment}" if equipment else station
        model = _clean(r.get("model")) or "未标注"
        for shift, n, ok, ng, fp in _shift_pairs(r):
            row = _build_row(day, shift, "BURN", area, line, station, model, "", n, ok, ng, fp)
            if row:
                rows.append(row)

    for r in ft_rows:
        day = parse_work_date(r.get("workdate"))
        line = norm_line(r.get("stationline"))
        area = norm_area(None, line)
        station = _clean(r.get("stationname")) or _clean(r.get("stationip"))
        jig = _clean(r.get("jignumber"))
        model = _clean(r.get("model")) or "未标注"
        for shift, n, ok, ng, _fp in _shift_pairs(r):
            row = _build_row(day, shift, "FT", area, line, station, model, jig, n, ok, ng)
            if row:
                rows.append(row)

    for r in gm_rows:
        day = parse_work_date(r.get("workdate"))
        workclass = _clean(r.get("workclass")).upper()
        if workclass in ("DAY", "D", "白班", "白"):
            shift = "day"
        elif workclass in ("NIGHT", "N", "夜班", "夜"):
            shift = "night"
        else:
            continue
        line = norm_line(r.get("stationline"))
        area = norm_area(None, line)
        station = _clean(r.get("stationname")) or _clean(r.get("station"))
        model = _clean(r.get("model")) or "未标注"
        row = _build_row(
            day,
            shift,
            "GM",
            area,
            line,
            station,
            model,
            "",
            (r.get("oknum") or 0) + (r.get("ngnum") or 0),
            r.get("oknum"),
            r.get("ngnum"),
        )
        if row:
            rows.append(row)

    return rows


# ---------------------------------------------------------------------------
# 数据库读取
# ---------------------------------------------------------------------------

_SQL_ICT = text(
    """
    SELECT STATION AS station,
           MODEL AS model,
           [DATE] AS workdate,
           nWhite AS nwhite, okWhite AS okwhite, ngWhite AS ngwhite,
           nBlack AS nblack, okBlack AS okblack, ngBlack AS ngblack,
           STATTYPE AS stattype
    FROM dbo.ICT_WORK_DATA
    WHERE LTRIM(RTRIM(REPLACE(REPLACE([DATE], '-', ''), '/', ''))) BETWEEN :start AND :end
    """
)

_SQL_BMW = text(
    """
    SELECT LINE AS line,
           [DATE] AS workdate,
           STATION AS station,
           Equipment_NO AS equipment_no,
           nWhite AS nwhite, okWhite AS okwhite, okWhite1 AS fpwhite, ngWhite AS ngwhite,
           nBlack AS nblack, okBlack AS okblack, okBlack1 AS fpblack, ngBlack AS ngblack
    FROM dbo.BMW_WORK_DATA
    WHERE LTRIM(RTRIM(REPLACE(REPLACE([DATE], '-', ''), '/', ''))) BETWEEN :start AND :end
    """
)

_SQL_FT = text(
    """
    SELECT STATIONLINE AS stationline,
           STATIONNAME AS stationname,
           STATIONIP AS stationip,
           JIGNUMBER AS jignumber,
           MODEL AS model,
           WORKDATE AS workdate,
           nWhite AS nwhite, okWhite AS okwhite, ngWhite AS ngwhite,
           nBlack AS nblack, okBlack AS okblack, ngBlack AS ngblack
    FROM dbo.FT_WORK_DATA
    WHERE LTRIM(RTRIM(REPLACE(REPLACE(WORKDATE, '-', ''), '/', ''))) BETWEEN :start AND :end
    """
)

_SQL_GM = text(
    """
    SELECT STATION AS station,
           STATIONNAME AS stationname,
           STATIONIP AS stationip,
           WORKDATE AS workdate,
           WORKCLASS AS workclass,
           OKNUM AS oknum,
           NGNUM AS ngnum,
           MODEL AS model,
           STATIONLINE AS stationline
    FROM dbo.GM_DATA
    WHERE LTRIM(RTRIM(REPLACE(REPLACE(WORKDATE, '-', ''), '/', ''))) BETWEEN :start AND :end
    """
)


async def fetch_rows(start: date, end: date) -> List[WorkRow]:
    """读取 [start, end] 区间的原始行并归一；单表失败只记录日志，不阻塞其他来源"""
    params = {"start": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d")}
    results: Dict[str, List[Dict[str, Any]]] = {}
    failed = 0
    async with engine.connect() as conn:
        for name, sql in (
            ("ICT_WORK_DATA", _SQL_ICT),
            ("BMW_WORK_DATA", _SQL_BMW),
            ("FT_WORK_DATA", _SQL_FT),
            ("GM_DATA", _SQL_GM),
        ):
            try:
                result = await conn.execute(sql, params)
                results[name] = [dict(m) for m in result.mappings().all()]
            except Exception as exc:  # 单表不可用（表不存在/权限）时保留其他来源
                failed += 1
                logger.error(f"读取生产数据表 {name} 失败: {exc}")
                results[name] = []

    if failed == 4:
        raise BusinessException(
            code=ErrorCode.SERVER_ERROR,
            message="生产数据表读取失败，请检查数据库连接与表权限",
            status_code=500,
        )

    return normalize(
        results["ICT_WORK_DATA"],
        results["BMW_WORK_DATA"],
        results["FT_WORK_DATA"],
        results["GM_DATA"],
    )


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------

class _Acc:
    __slots__ = ("total", "ok", "ng", "fp", "fp_known", "target_weighted")

    def __init__(self) -> None:
        self.total = 0
        self.ok = 0
        self.ng = 0
        self.fp = 0
        self.fp_known = True
        self.target_weighted = 0.0

    def add(self, row: WorkRow) -> None:
        self.total += row.total
        self.ok += row.ok
        self.ng += row.ng
        if row.fp is None:
            self.fp_known = False
        else:
            self.fp += row.fp
        self.target_weighted += PROCESS_TARGET.get(row.process, DEFAULT_TARGET) * row.total

    @property
    def rate(self) -> float:
        return _pct(self.ok, self.total)

    @property
    def target(self) -> float:
        if self.total <= 0:
            return DEFAULT_TARGET
        return round(self.target_weighted / self.total, 2)

    @property
    def fp_rate(self) -> Optional[float]:
        if not self.fp_known or self.total <= 0:
            return None
        return _pct(self.fp, self.total)


def _pct(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator * 100.0 / denominator, 2)


def _sum(rows: Iterable[WorkRow]) -> _Acc:
    acc = _Acc()
    for row in rows:
        acc.add(row)
    return acc


def _match(
    row: WorkRow,
    shift: str = "all",
    area: str = "all",
    line: str = "all",
    process: str = "all",
) -> bool:
    if shift != "all" and row.shift != shift:
        return False
    if area != "all" and row.area != area:
        return False
    if line != "all" and row.line != line:
        return False
    if process != "all" and row.process != process:
        return False
    return True


def _filter(
    rows: Iterable[WorkRow],
    shift: str = "all",
    area: str = "all",
    line: str = "all",
    process: str = "all",
) -> List[WorkRow]:
    return [r for r in rows if _match(r, shift, area, line, process)]


def _aggregate(
    rows: Sequence[WorkRow],
    prev_rows: Sequence[WorkRow],
    key_of: Callable[[WorkRow], str],
) -> List[Dict[str, Any]]:
    current: Dict[str, _Acc] = {}
    for row in rows:
        current.setdefault(key_of(row), _Acc()).add(row)
    previous: Dict[str, _Acc] = {}
    for row in prev_rows:
        previous.setdefault(key_of(row), _Acc()).add(row)

    out: List[Dict[str, Any]] = []
    for key, acc in current.items():
        prev = previous.get(key)
        out.append(
            {
                "key": key,
                "total": acc.total,
                "ok": acc.ok,
                "ng": acc.ng,
                "rate": acc.rate,
                "prevRate": None if prev is None or prev.total == 0 else prev.rate,
                "targetRate": acc.target,
                "fpRate": acc.fp_rate,
            }
        )
    out.sort(key=lambda item: (item["rate"], item["key"]))
    return out


def _station_stats(rows: Sequence[WorkRow]) -> Dict[str, Any]:
    groups = _aggregate(rows, [], lambda r: f"{r.line} · {r.station}")
    total = len(groups)
    below = sum(1 for g in groups if g["rate"] < g["targetRate"])
    return {
        "stationCount": total,
        "belowTarget": below,
        "stationMetRate": round((total - below) * 100.0 / total, 1) if total else 0.0,
    }


def _kpi(today: Sequence[WorkRow], prev: Sequence[WorkRow]) -> Dict[str, Any]:
    cur = _sum(today)
    old = _sum(prev)
    fp_cur = _sum(r for r in today if r.fp is not None)
    fp_old = _sum(r for r in prev if r.fp is not None)
    stats = _station_stats(today)
    prev_stats = _station_stats(prev)
    return {
        "total": cur.total,
        "ok": cur.ok,
        "rate": cur.rate,
        "ng": cur.ng,
        "fpRate": fp_cur.fp_rate,
        "prevTotal": old.total,
        "prevRate": old.rate,
        "prevNg": old.ng,
        "prevFpRate": fp_old.fp_rate,
        "targetRate": cur.target,
        "stationCount": stats["stationCount"],
        "belowTarget": stats["belowTarget"],
        "prevBelowTarget": prev_stats["belowTarget"],
        "stationMetRate": stats["stationMetRate"],
    }


def _trend(
    rows: Sequence[WorkRow],
    end: date,
    days: int,
    area: str,
    line: str,
    process: str,
) -> Dict[str, Any]:
    scoped = _filter(rows, "all", area, line, process)
    by_day: Dict[date, Dict[str, _Acc]] = {}
    for row in scoped:
        by_day.setdefault(row.day, {}).setdefault(row.shift, _Acc()).add(row)

    dates: List[str] = []
    day_series: List[Optional[float]] = []
    night_series: List[Optional[float]] = []
    target_weighted = 0.0
    target_total = 0

    for offset in range(days - 1, -1, -1):
        current = end - timedelta(days=offset)
        dates.append(current.strftime("%m-%d"))
        shifts = by_day.get(current, {})
        for shift, series in (("day", day_series), ("night", night_series)):
            acc = shifts.get(shift)
            if acc is None or acc.total == 0:
                series.append(None)
                continue
            series.append(acc.rate)
            target_weighted += acc.target_weighted
            target_total += acc.total

    return {
        "dates": dates,
        "day": day_series,
        "night": night_series,
        "target": round(target_weighted / target_total, 2) if target_total else DEFAULT_TARGET,
    }


def _group_key(group_by: str) -> Callable[[WorkRow], str]:
    if group_by == "area":
        return lambda r: r.area
    if group_by == "line":
        return lambda r: r.line
    if group_by == "process":
        return lambda r: r.process
    if group_by == "station":
        return lambda r: f"{r.line} · {r.station}"
    if group_by == "model":
        return lambda r: r.model
    if group_by == "jig":
        return lambda r: r.jig or "无治具"
    return lambda r: r.area


def _scope_label(area: str, line: str, process: str) -> str:
    """筛选范围文案（班次由前端单独展示，避免出现「全天 · 全天」）"""
    parts = [p for p in (area, line, process) if p != "all"]
    return " · ".join(parts) if parts else "全部范围"


def build_dashboard(
    rows: Sequence[WorkRow],
    selected: date,
    shift: str = "all",
    area: str = "all",
    line: str = "all",
    process: str = "all",
    days: int = 14,
) -> Dict[str, Any]:
    prev_date = selected - timedelta(days=1)
    today = _filter((r for r in rows if r.day == selected), shift, area, line, process)
    prev = _filter((r for r in rows if r.day == prev_date), shift, area, line, process)

    pivots: Dict[str, List[Dict[str, Any]]] = {}
    for key in ("area", "line", "process", "station", "model", "jig"):
        pivots[key] = _aggregate(today, prev, _group_key(key))

    return {
        "dataDate": selected.isoformat(),
        "updatedAt": datetime.now().strftime("%H:%M"),
        "scopeLabel": _scope_label(area, line, process),
        "groupLabels": GROUP_LABELS,
        "kpi": _kpi(today, prev),
        "trend": _trend(rows, selected, days, area, line, process),
        "areas": _aggregate(today, prev, lambda r: r.area),
        "pivots": pivots,
        "hasData": len(today) > 0,
    }


def build_cards(
    rows: Sequence[WorkRow],
    selected: date,
    shift: str = "all",
    area: str = "all",
    line: str = "all",
    process: str = "all",
) -> Dict[str, Any]:
    prev_date = selected - timedelta(days=1)
    today = _filter((r for r in rows if r.day == selected), shift, area, line, process)
    prev = _filter((r for r in rows if r.day == prev_date), shift, area, line, process)
    return {
        "dataDate": selected.isoformat(),
        "updatedAt": datetime.now().strftime("%H:%M"),
        "scopeLabel": _scope_label(area, line, process),
        "kpi": _kpi(today, prev),
    }


def build_output(
    rows: Sequence[WorkRow],
    selected: date,
    shift: str = "all",
    area: str = "all",
    line: str = "all",
    process: str = "all",
    days: int = 14,
) -> Dict[str, Any]:
    return {
        "dataDate": selected.isoformat(),
        "scopeLabel": _scope_label(area, line, process),
        "trend": _trend(rows, selected, days, area, line, process),
    }


def build_filters(rows: Sequence[WorkRow]) -> Dict[str, Any]:
    """由一段时间的真实数据推导筛选项（区域 / 线别 / 工序 / 工位 / 机型 / 治具）"""
    areas = {r.area for r in rows}
    processes = {r.process for r in rows}
    stations = {r.station for r in rows}
    models = {r.model for r in rows}
    jigs = {r.jig for r in rows if r.jig}

    line_map: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        item = line_map.setdefault(row.line, {"line": row.line, "area": row.area, "processes": set()})
        item["processes"].add(row.process)

    def area_rank(name: str) -> Tuple[int, str]:
        try:
            return (AREA_ORDER.index(name), name)
        except ValueError:
            return (len(AREA_ORDER), name)

    lines = [
        {
            "line": item["line"],
            "area": item["area"],
            "processes": [p for p in ("ICT", "BURN", "FT", "GM") if p in item["processes"]],
        }
        for item in line_map.values()
    ]
    lines.sort(key=lambda item: (area_rank(item["area"]), item["line"]))

    return {
        "areas": sorted(areas, key=area_rank),
        "lines": lines,
        "processes": [p for p in ("ICT", "BURN", "FT", "GM") if p in processes],
        "stations": sorted(stations),
        "models": sorted(models),
        "jigs": sorted(jigs),
    }