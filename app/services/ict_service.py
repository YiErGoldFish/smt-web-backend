"""
ICT 服务层
==========
提供 /api/v1/ict 资源的业务逻辑。
数据源为 SQL Server 表 ICT_Cal（见 app/models/ict_db.py）。

ICT_Cal 字段：MODEL / STEP / PARTNAME / BOMVALUE / STANDVALUE /
COMPVALUE / UPLIMIT / LOLIMIT / TYPE / SITE / STATION / ADDUSER / UPDATETIME / SOURCE

上传支持 DCL/TXT 文本格式（自动检测 Big5/GBK/UTF-8 编码）及 Excel 格式。
上传/删除操作完成后自动发送邮件通知给 ICT_NOTIFY_RECIPIENTS 配置的人员：
- 该机种+站点无旧数据 → 通知「新增資料」并附全部明细
- 有旧数据 → 通知「資料變更」，按 (STEP, PARTNAME) 对比出 修改/新增/删除 明细
- 删除 → 通知「資料刪除」并附被删明细
明细表按字符预算自动截行，超出部分以「其餘 N 筆已省略」提示。
"""
from datetime import datetime
from io import BytesIO
from typing import List, Optional, Tuple

from fastapi import Depends
from sqlalchemy import delete as sa_delete, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import excel
from app.core.config import settings
from app.core.logging import logger
from app.core.mail import send_mail
from app.dependencies import get_db
from app.models.ict_db import ICTCalData
from app.schemas.exception import BusinessException, ErrorCode

# Excel 上传时列名 → 数据库字段名（大写匹配）
_EXCEL_DB_FIELDS = [
    "MODEL", "STEP", "PARTNAME", "BOMVALUE", "STANDVALUE",
    "COMPVALUE", "UPLIMIT", "LOLIMIT", "TYPE", "SITE",
    "STATION", "ADDUSER", "SOURCE",
]

# DCL 数据行列位置映射（21 列逗号分隔，0-indexed）
#  0:STEP  1:PARTNAME  2:BOMVALUE  3:STANDVALUE  4:COMPVALUE
#  8:TYPE  11:SITE  12:UPLIMIT  13:LOLIMIT

# 邮件明细表限制：接口正文安全线 2000 字（超长会静默不投递），表格按字符预算动态截行，
# 另设绝对行数上限防个别超长字段；超出部分在表尾以「其餘 N 筆已省略」提示
_NOTIFY_MAX_ROWS = 100
_NOTIFY_BODY_BUDGET = 1600

# 邮件明细展示字段（SITE 一并展示，便于对比修改）
_NOTIFY_FIELDS = ("STEP", "PARTNAME", "BOMVALUE", "STANDVALUE",
                  "COMPVALUE", "UPLIMIT", "LOLIMIT", "TYPE", "SITE")
# 变更对比涉及的字段（识别键为 STEP+PARTNAME，其余为可比值字段）
_VALUE_FIELDS = ("BOMVALUE", "STANDVALUE", "COMPVALUE",
                 "UPLIMIT", "LOLIMIT", "TYPE", "SITE")


def _s(value) -> Optional[str]:
    """char/nchar 定长列去尾部空格；None 原样返回"""
    if value is None:
        return None
    return str(value).strip() or None


def _fmt_time(value) -> Optional[str]:
    """时间字段 → 'YYYY-MM-DD HH:MM:SS'，None 原样返回"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)[:19]


def _row_key(r: ICTCalData) -> tuple:
    """记录识别键：(STEP, PARTNAME)"""
    return (r.STEP, _s(r.PARTNAME) or "")


def _row_values(r: ICTCalData) -> tuple:
    """完整行内容元组（键 + 值字段），用于追加导入去重"""
    return (_row_key(r),) + tuple(_s(getattr(r, f)) or "" for f in _VALUE_FIELDS)


def _value_changes(old: ICTCalData, new: ICTCalData) -> list:
    """对比同键两条记录的值字段，返回 [(字段, 原值, 新值), ...]"""
    changes = []
    for f in _VALUE_FIELDS:
        ov, nv = _s(getattr(old, f)) or "", _s(getattr(new, f)) or ""
        if ov != nv:
            changes.append((f, ov, nv))
    return changes


def _field_text(r: ICTCalData, field: str) -> str:
    """记录字段 → 单元格文本（STEP 为 int，其余去尾部空格）"""
    v = getattr(r, field)
    if v is None:
        return ""
    return str(v) if field == "STEP" else (_s(v) or "")


def _row_cells(r: ICTCalData) -> list:
    """记录 → 明细表行单元格"""
    return [_field_text(r, f) for f in _NOTIFY_FIELDS]


def _modified_cells(old: ICTCalData, new: ICTCalData, changes: list) -> list:
    """修改记录 → 明细表行单元格，变更字段显示「原值 → 新值」"""
    change_map = {f: (ov, nv) for f, ov, nv in changes}
    cells = []
    for f in _NOTIFY_FIELDS:
        if f in change_map:
            ov, nv = change_map[f]
            cells.append(f"{ov} → {nv}")
        else:
            cells.append(_field_text(old, f))
    return cells


def _diff_rows(old_rows: List[ICTCalData], new_rows: List[ICTCalData]):
    """
    按 (STEP, PARTNAME) 键对比新旧数据（覆盖导入用）
    同键多条记录按下标配对，多出的记录计入新增/删除。

    :return: (added, removed, modified)
        added / removed: 仅存在于单侧的记录
        modified: [(旧记录, 新记录, [(字段, 原值, 新值), ...]), ...]
    """
    old_by_key, new_by_key = {}, {}
    for r in old_rows:
        old_by_key.setdefault(_row_key(r), []).append(r)
    for r in new_rows:
        new_by_key.setdefault(_row_key(r), []).append(r)

    added, removed, modified = [], [], []
    for key, new_list in new_by_key.items():
        old_list = old_by_key.get(key)
        if not old_list:
            added.extend(new_list)
            continue
        for i, nr in enumerate(new_list):
            if i < len(old_list):
                changes = _value_changes(old_list[i], nr)
                if changes:
                    modified.append((old_list[i], nr, changes))
            else:
                added.append(nr)
    for key, old_list in old_by_key.items():
        new_list = new_by_key.get(key)
        if not new_list:
            removed.extend(old_list)
        elif len(old_list) > len(new_list):
            removed.extend(old_list[len(new_list):])
    return added, removed, modified


def _append_added_rows(old_rows: List[ICTCalData],
                       new_rows: List[ICTCalData]) -> List[ICTCalData]:
    """追加导入：按完整内容比对，返回真正新增的记录（与现有数据完全相同的视为重复）"""
    old_tuples = {_row_values(r) for r in old_rows}
    return [r for r in new_rows if _row_values(r) not in old_tuples]


def _budget_table(data_rows: List[list], budget: int = _NOTIFY_BODY_BUDGET) -> Tuple[str, int]:
    """
    数据行列表 → 轻量 HTML 表格（逐格加样式会耗尽字符预算，故只保留表格骨架）
    按字符预算与行数上限自动省略超出部分。

    :return: (html, 实际占用字符数)
    """
    head = "<tr>" + "".join(f"<th>{h}</th>" for h in _NOTIFY_FIELDS) + "</tr>"
    used = len(head) + len("<table border=\"1\"></table>")
    body = []
    shown = 0
    for cells in data_rows:
        if shown >= _NOTIFY_MAX_ROWS:
            break
        row_html = "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"
        if shown > 0 and used + len(row_html) > budget:
            break
        body.append(row_html)
        used += len(row_html)
        shown += 1

    table = "<table border=\"1\">" + head + "".join(body) + "</table>"
    omitted = len(data_rows) - shown
    if omitted > 0:
        table += f"<br/>……其餘 {omitted} 筆已省略"
    return table, len(table)


def _diff_detail(added: List[ICTCalData], removed: List[ICTCalData],
                 modified: list, budget: int = _NOTIFY_BODY_BUDGET) -> str:
    """变更对比 → 邮件明细 HTML：修改/新增/删除分区展示，共享字符预算"""
    if not added and not removed and not modified:
        return "無實質變更（新舊資料完全相同）"

    sections = []
    if modified:
        sections.append((f"修改（{len(modified)} 筆）",
                         [_modified_cells(o, n, ch) for o, n, ch in modified]))
    if added:
        sections.append((f"新增（{len(added)} 筆）", [_row_cells(r) for r in added]))
    if removed:
        sections.append((f"刪除（{len(removed)} 筆）", [_row_cells(r) for r in removed]))

    parts = []
    remaining = budget
    wrapper = len("<b></b><br/>")
    left = len(sections)
    for title, rows in sections:
        table, used = _budget_table(rows, budget=remaining // left)
        parts.append(f"<b>{title}</b><br/>{table}")
        remaining = max(0, remaining - used - len(title) - wrapper)
        left -= 1
    return "<br/>".join(parts)


# ==================== DCL/TXT 解析器 ====================

# 旧 ICT 系统导出的 DCL/TXT 可能使用 Big5 / GBK / UTF-8 编码，
# 用错编码会导致中文单位（Ω 等）变成乱码，必须按优先级逐一尝试。
_DCL_ENCODINGS = ("utf-8-sig", "utf-8", "big5", "gbk", "latin-1")


def _decode_dcl(raw: bytes) -> str:
    """按优先级尝试多种编码解码 DCL/TXT 文件内容"""
    for enc in _DCL_ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_dcl(
    file_bytes: bytes,
    form_model: Optional[str] = None,
    form_station: Optional[str] = None,
    user: Optional[str] = None,
) -> Tuple[List[ICTCalData], str, str]:
    """
    解析 DCL/TXT 格式 ICT 标准文件

    文件格式：
    - 第 1 行（header）：逗号分隔元数据，header[3] = MODEL
    - 第 2 行起（data）：每行 21 列逗号分隔，按位置映射到 ICT_Cal 字段

    列映射（data 行，0-indexed）：
    - col 0 → STEP        col 1 → PARTNAME     col 2 → BOMVALUE
    - col 3 → STANDVALUE  col 4 → COMPVALUE    col 8 → TYPE
    - col 11 → SITE       col 12 → UPLIMIT     col 13 → LOLIMIT

    :return: (records, model, station)
    """
    text = _decode_dcl(file_bytes)
    lines = text.splitlines()

    model = form_model or ""
    station = form_station or ""
    records: List[ICTCalData] = []

    for idx, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line:
            continue

        parts = [p.strip() for p in line.split(",")]

        # ---- 首行：header，提取 MODEL ----
        if idx == 0 and len(parts) >= 4:
            if not model:
                model = parts[3]
            continue

        # ---- 数据行：至少需要 14 列才能映射所有目标字段 ----
        if len(parts) < 14:
            continue

        try:
            step = int(parts[0])
        except (ValueError, IndexError):
            continue

        records.append(ICTCalData(
            MODEL=model,
            STATION=station,
            STEP=step,
            PARTNAME=parts[1][:80],
            BOMVALUE=parts[2][:80],
            STANDVALUE=parts[3][:80],
            COMPVALUE=parts[4][:80],
            UPLIMIT=parts[12][:80] if len(parts) > 12 else "",
            LOLIMIT=parts[13][:80] if len(parts) > 13 else "",
            TYPE=parts[8][:80] if len(parts) > 8 else "",
            SITE=parts[11][:10] if len(parts) > 11 else "",
            ADDUSER=user[:8] if user else None,
            SOURCE="2",  # 2=网页端上传，1=桌面端上传
            UPDATETIME=datetime.now().replace(microsecond=0),
        ))

    return records, model, station


# ==================== 服务类 ====================


class IctService:
    """ICT 标准信息读写（SQL Server 表 ICT_Cal）"""

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    # ---------- 内部工具 ----------

    @staticmethod
    def _to_dict(row: ICTCalData) -> dict:
        """表行 → 响应结构（char/nchar 定长列去尾部空格）"""
        return {
            "MODEL": _s(row.MODEL),
            "STEP": row.STEP,
            "PARTNAME": _s(row.PARTNAME),
            "BOMVALUE": _s(row.BOMVALUE),
            "STANDVALUE": _s(row.STANDVALUE),
            "COMPVALUE": _s(row.COMPVALUE),
            "UPLIMIT": _s(row.UPLIMIT),
            "LOLIMIT": _s(row.LOLIMIT),
            "TYPE": _s(row.TYPE),
            "SITE": _s(row.SITE),
            "STATION": _s(row.STATION),
            "ADDUSER": _s(row.ADDUSER),
            "UPDATETIME": _fmt_time(row.UPDATETIME),
            "SOURCE": _s(row.SOURCE),
        }

    async def _send_notify(
        self, operator: str, model: str, station: str,
        action: str, detail: str,
    ) -> None:
        """发送 ICT 变动邮件通知（best-effort，失败仅记日志不阻断业务）"""
        recipients = settings.ICT_NOTIFY_RECIPIENTS
        if not recipients:
            logger.warning("ICT 邮件通知跳过：ICT_NOTIFY_RECIPIENTS 未配置")
            return
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        title = f"【ICT 資料變動通知】{action} {model}/{station}"
        content = (
            f"<b>操作類型</b>：{action}<br/>"
            f"<b>機種</b>：{model}<br/>"
            f"<b>站點</b>：{station}<br/>"
            f"<b>操作人</b>：{operator}<br/>"
            f"<b>操作時間</b>：{now_str}<br/>"
            f"<b>明細</b>：<br/>{detail}"
        )
        ok = await send_mail(title=title, content=content, recipients=recipients)
        if not ok:
            logger.warning(f"ICT 邮件通知发送失败: {action} {model}/{station}")

    # ---------- 查询 / 导出 ----------

    async def search(self, model: Optional[str], station: Optional[str],
                     offset: int, page_size: int) -> dict:
        """分页查询标准信息（model/station 均可选，None 表示不过滤）"""
        stmt = select(ICTCalData)
        count_stmt = select(func.count()).select_from(ICTCalData)

        if model is not None:
            stmt = stmt.where(ICTCalData.MODEL == model)
            count_stmt = count_stmt.where(ICTCalData.MODEL == model)
        if station is not None:
            stmt = stmt.where(ICTCalData.STATION == station)
            count_stmt = count_stmt.where(ICTCalData.STATION == station)

        total = (await self.db.execute(count_stmt)).scalar() or 0
        stmt = stmt.order_by(ICTCalData.MODEL, ICTCalData.STEP).offset(offset).limit(page_size)
        rows = (await self.db.execute(stmt)).scalars().all()
        return {"total": total, "items": [self._to_dict(r) for r in rows]}

    async def export(self, model: Optional[str], station: Optional[str]):
        """导出标准信息为 Excel 流（model/station 均可选）"""
        stmt = select(ICTCalData)
        if model is not None:
            stmt = stmt.where(ICTCalData.MODEL == model)
        if station is not None:
            stmt = stmt.where(ICTCalData.STATION == station)
        stmt = stmt.order_by(ICTCalData.MODEL, ICTCalData.STEP)
        rows = (await self.db.execute(stmt)).scalars().all()

        if not rows:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"无对应标准数据: model={model}, station={station}",
                status_code=404,
            )
        headers = list(_EXCEL_DB_FIELDS) + ["UPDATETIME"]
        data = [list(self._to_dict(r).values()) for r in rows]
        buffer = excel.build_workbook_bytes(headers, data)
        return buffer, "ict_standards.xlsx"

    # ---------- 上传 ----------

    async def upload(self, file_bytes: bytes, filename: str, user: str,
                     cover: bool, model: str, station: str,
                     operator_id: Optional[str] = None,
                     operator_name: Optional[str] = None) -> dict:
        """
        上传标准信息（支持 DCL/TXT 文本及 Excel）
        - cover=true 时先删除该 model+station 的旧数据（覆盖），否则追加
        - 邮件通知：无旧数据=新增資料；有旧数据=資料變更（对比修改/新增/删除明细）
        """
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

        if ext in ("dcl", "txt"):
            records, parsed_model, parsed_station = parse_dcl(
                file_bytes, form_model=model, form_station=station, user=user,
            )
            model = model or parsed_model
            station = station or parsed_station
        else:
            records = self._parse_excel(file_bytes, user, model, station)

        if not model:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="无法确定机种（MODEL），请手动指定或检查 DCL 文件头",
                status_code=400,
            )
        if not records:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="文件中无有效数据行",
                status_code=400,
            )

        # 读取旧数据（写入前），用于区分「新增 / 变更」通知并做对比
        old_rows = (await self.db.execute(
            select(ICTCalData).where(
                ICTCalData.MODEL == model,
                ICTCalData.STATION == station,
            )
        )).scalars().all()

        removed = 0
        if cover:
            result = await self.db.execute(
                sa_delete(ICTCalData).where(
                    ICTCalData.MODEL == model,
                    ICTCalData.STATION == station,
                )
            )
            removed = result.rowcount

        self.db.add_all(records)
        await self.db.commit()

        # 自动邮件通知（best-effort）
        if not old_rows:
            action = "新增資料"
            table, _ = _budget_table([_row_cells(r) for r in records])
            detail = f"共新增 {len(records)} 筆<br/>{table}"
        elif cover:
            action = "資料變更（覆蓋匯入）"
            added, deleted, modified = _diff_rows(old_rows, records)
            summary = f"上傳 {len(records)} 筆（原有 {len(old_rows)} 筆）"
            detail = f"{summary}<br/>{_diff_detail(added, deleted, modified)}"
        else:
            action = "資料變更（追加匯入）"
            added = _append_added_rows(old_rows, records)
            dup = len(records) - len(added)
            summary = f"上傳 {len(records)} 筆，實際新增 {len(added)} 筆"
            if dup:
                summary += f"，與現有資料重複 {dup} 筆"
            if added:
                table, _ = _budget_table([_row_cells(r) for r in added])
                detail = f"{summary}<br/>{table}"
            else:
                detail = summary
        await self._send_notify(user, model, station, action, detail)

        # 站内提醒（best-effort）：ICT 标准更新后通知具备查询权限的人
        try:
            from app.services.notification_service import notify_ict_updated

            await notify_ict_updated(
                self.db,
                model=model,
                station=station,
                action=action,
                imported=len(records),
                operator_id=operator_id or user,
                operator_name=operator_name,
            )
        except Exception as exc:
            logger.warning(f"ICT 站内提醒写入失败: {type(exc).__name__}")

        return {"user": user, "model": model, "station": station,
                "cover": cover, "imported": len(records), "removed": removed}

    @staticmethod
    def _parse_excel(file_bytes: bytes, user: str,
                     model: str, station: str) -> List[ICTCalData]:
        """解析 Excel 格式上传文件"""
        from openpyxl import load_workbook

        try:
            wb = load_workbook(BytesIO(file_bytes), read_only=True)
        except Exception:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="上传文件不是有效的 Excel 文件",
                status_code=400,
            )
        ws = wb.active
        incoming = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
        wb.close()
        if len(incoming) < 2:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="Excel 至少需要表头和一行数据",
                status_code=400,
            )

        in_headers = [str(h).strip().upper() if h is not None else "" for h in incoming[0]]
        in_rows = incoming[1:]

        for col in ("MODEL", "STATION"):
            if col not in in_headers:
                raise BusinessException(
                    code=ErrorCode.PARAM_ERROR,
                    message=f"Excel 缺少必要列: {col}",
                    status_code=400,
                )

        records: List[ICTCalData] = []
        for raw in in_rows:
            if not any(v is not None and str(v).strip() != "" for v in raw):
                continue
            source = {
                in_headers[i]: (raw[i] if i < len(raw) else None)
                for i in range(len(in_headers))
            }
            records.append(ICTCalData(
                MODEL=model,
                STATION=station,
                STEP=int(source.get("STEP") or 0),
                PARTNAME=str(source.get("PARTNAME") or "").strip()[:80],
                BOMVALUE=str(source.get("BOMVALUE") or "").strip()[:80],
                STANDVALUE=str(source.get("STANDVALUE") or "").strip()[:80],
                COMPVALUE=str(source.get("COMPVALUE") or "").strip()[:80],
                UPLIMIT=str(source.get("UPLIMIT") or "").strip()[:80],
                LOLIMIT=str(source.get("LOLIMIT") or "").strip()[:80],
                TYPE=str(source.get("TYPE") or "").strip()[:80],
                SITE=str(source.get("SITE") or "").strip()[:10],
                ADDUSER=user.strip()[:8] if user else None,
                SOURCE=str(source.get("SOURCE") or "").strip()[:3] or None,
                UPDATETIME=datetime.now().replace(microsecond=0),
            ))
        return records

    # ---------- 删除 ----------

    async def delete(self, model: str, station: str, operator: str = "") -> int:
        """删除指定机种+站点的全部标准数据，完成后自动发送邮件通知（含删除明细）"""
        stmt = select(ICTCalData).where(
            ICTCalData.MODEL == model,
            ICTCalData.STATION == station,
        ).order_by(ICTCalData.STEP)
        rows = (await self.db.execute(stmt)).scalars().all()
        if not rows:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"无对应标准数据: model={model}, station={station}",
                status_code=404,
            )

        await self.db.execute(
            sa_delete(ICTCalData).where(
                ICTCalData.MODEL == model,
                ICTCalData.STATION == station,
            )
        )
        await self.db.commit()

        # 自动邮件通知（best-effort）
        table, _ = _budget_table([_row_cells(r) for r in rows])
        await self._send_notify(
            operator or "系統", model, station, "資料刪除",
            f"共刪除 {len(rows)} 筆<br/>{table}",
        )
        return len(rows)

    # ---------- 机种 / 站点 / 筛选项 ----------

    async def list_models(self) -> List[str]:
        """现存机种列表（去重排序）"""
        stmt = select(ICTCalData.MODEL).distinct().order_by(ICTCalData.MODEL)
        rows = (await self.db.execute(stmt)).scalars().all()
        return [r for r in rows if r]

    async def list_stations(self) -> List[str]:
        """现存站点列表（去重排序）"""
        stmt = select(ICTCalData.STATION).distinct().order_by(ICTCalData.STATION)
        rows = (await self.db.execute(stmt)).scalars().all()
        return [r for r in rows if r]

    async def get_filters(self) -> dict:
        """
        获取筛选项（从 .env 配置读取站点列表，避免每次查询数据库）
        :return: {"stations": [...]}
        """
        stations = [
            s.strip() for s in settings.ICT_STATIONS.split(",")
            if s.strip()
        ]
        return {
            "stations": sorted(stations),
        }
