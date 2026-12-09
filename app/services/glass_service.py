"""
玻璃服务层
==========
提供 /api/v1/glasses 资源的业务逻辑。

存储方案：SQL Server 表 GLASS_STORAGE_DATA（旧项目沿用，见 app/models/glass_db.py）。

状态机（STATE 语义沿用旧表：0待入库/1在库/2出库/3报废/4审核中/5过审核）：
- 登记（register）      → 0 待入库
- apply   申请：{1}      → 4 审核中
- approve 通过：{4}      → 5 过审核
- reject  驳回：{4}      → 1 在库（回到申请前状态）
- check_in  入库：{0,5}  → 1 在库（刷新 INDATE）
- check_out 出库：{1}    → 2 出库（写 OUTDATE）
- scrap   报废：{0,1,4,5} → 3 报废（写 SCRAPDATE）

条码为 varchar(13) 主键；登记数量 >1 时按“条码-序号”规则派生（如 GL01 → GL01-1、GL01-2）。
"""
from datetime import datetime
from io import BytesIO
from typing import Optional

from fastapi import Depends
from sqlalchemy import case, delete as sa_delete, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.storage import STATIC_DIR
from app.dependencies import get_db
from app.dependencies.pagination import PaginationParams
from app.models.glass_db import GlassState, GlassStorageData
from app.models.user_db import User
from app.schemas.exception import BusinessException, ErrorCode
from app.schemas.glass import GlassAction, GlassCreate, GlassTransition
from app.services.notification_service import (
    find_glass_applicant,
    notify_glass_applied,
    notify_glass_result,
)

# 状态流转表：action → (允许的源状态集合, 目标状态)
_TRANSITIONS = {
    GlassAction.APPLY: ({GlassState.IN_STOCK}, GlassState.REVIEWING),
    GlassAction.APPROVE: ({GlassState.REVIEWING}, GlassState.APPROVED),
    GlassAction.REJECT: ({GlassState.REVIEWING}, GlassState.IN_STOCK),
    GlassAction.CHECK_IN: ({GlassState.PENDING, GlassState.APPROVED}, GlassState.IN_STOCK),
    GlassAction.CHECK_OUT: ({GlassState.IN_STOCK}, GlassState.OUT),
    GlassAction.SCRAP: (
        {GlassState.PENDING, GlassState.IN_STOCK, GlassState.REVIEWING, GlassState.APPROVED},
        GlassState.SCRAPPED,
    ),
}

# 需要操作人工号的动作
_USER_REQUIRED_ACTIONS = {GlassAction.APPLY, GlassAction.CHECK_IN, GlassAction.CHECK_OUT}

# 列表 type 参数支持的取值（对应前端三个视图）：
# all=除报废外的全部玻璃；review=审核中（审核员视图）；scrap=报废（报废管理视图）；0~5=按状态码精确过滤
_LIST_TYPES = {"all", "review", "scrap", "0", "1", "2", "3", "4", "5"}

# 导入模板表头同义词（新旧模板、简繁体均接受）：按表头名映射字段，列序无关、未知列忽略
_HEADER_SYNONYMS = {
    "code_id": {"玻璃條碼", "玻璃条码", "玻璃編碼", "玻璃编码"},
    "model": {"機種", "机种", "机型"},
    "panel_id": {"料號ID", "料号ID", "面板ID", "料號", "料号"},
    "panel_describe": {"料號描述", "料号描述", "面板描述"},
    "storage": {"儲位號", "储位号", "儲位", "储位", "庫位", "库位"},
    "number": {"玻璃數量", "玻璃数量", "數量", "数量"},
    "state": {"狀態", "状态"},
}

# 表字段长度上限（与 GLASS_STORAGE_DATA 建表脚本一致）
_ID_MAX = 13
_MODEL_MAX = 15
_PANEL_ID_MAX = 15
_PANEL_DESC_MAX = 13
_STORAGE_MAX = 6
_USER_MAX = 8
_SECTION_MAX = 8


def _fmt_time(value) -> Optional[str]:
    """时间字段 → 'YYYY-MM-DD HH:MM:SS'，None 原样返回
    兼容 datetime 与 str：旧版 ODBC 驱动（SQL Server Driver）会把 datetime2 读成
    字符串（如 '2026-05-13 08:21:30.4900000'），此时截断到秒直接返回"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)[:19]


def _now() -> datetime:
    """当前时间截断到秒：datetime2 列配旧 ODBC 驱动时，带微秒的参数写入会报精度错误"""
    return datetime.now().replace(microsecond=0)


class GlassService:
    """
    玻璃出入库服务，通过依赖注入获取数据库会话
    """

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    # ---------- 内部工具 ----------

    @staticmethod
    def _to_dict(row: GlassStorageData) -> dict:
        """表行 → 列表/详情响应结构"""
        return {
            "code_id": row.ID,
            "model": row.MODEL,
            "panel_id": row.PanleID,
            "panel_describe": row.PanleDescribe,
            "storage": row.STORAGE,
            "state": row.STATE,
            "state_text": GlassState.TEXT.get(row.STATE, "未知"),
            "in_date": _fmt_time(row.INDATE),
            "out_date": _fmt_time(row.OUTDATE),
            "scrap_date": _fmt_time(row.SCRAPDATE),
            "user_id": row.USERID,
            "section": (row.SECTION or "").strip() or None,  # nchar 定长列去尾部空格
        }

    async def _get_or_404(self, code_id: str) -> GlassStorageData:
        row = await self.db.get(GlassStorageData, code_id)
        if row is None:
            raise BusinessException(
                code=ErrorCode.NOT_FOUND,
                message=f"玻璃记录不存在: {code_id}",
                status_code=404,
            )
        return row

    async def _generate_ids(self, prefix: str, number: int) -> list:
        """按前缀 + 5 位自增序号生成条码（旧 writeGlass 逻辑）
        - 查询数据库中以 prefix 开头的最大 ID，取末 5 位为当前最大序号
        - 从 max_seq+1 开始，循环 number 次生成新条码
        - 前缀 + 5 位 ≤ 13，故前缀上限 8 字符
        """
        prefix = (prefix or "").strip()
        if not prefix:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="玻璃条码前缀不能为空", status_code=400,
            )
        if len(prefix) > _ID_MAX - 5:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"条码前缀过长（上限 {_ID_MAX - 5} 字符，拼接 5 位序号后总长 ≤ {_ID_MAX}）",
                status_code=400,
            )
        if number < 1 or number > 99999:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"登记数量超出范围（1~99999）",
                status_code=400,
            )
        # 查询已有最大序号：LIKE '{prefix}%' 降序取第一条末 5 位
        stmt = (
            select(GlassStorageData.ID)
            .where(GlassStorageData.ID.like(f"{prefix}%"))
            .order_by(GlassStorageData.ID.desc())
            .limit(1)
        )
        max_id = (await self.db.execute(stmt)).scalar()
        max_seq = int(max_id[-5:]) if max_id else 0

        ids = [f"{prefix}{i:05d}" for i in range(max_seq + 1, max_seq + number + 1)]
        return ids

    @staticmethod
    def _build_row(code_id: str, model: Optional[str], panel_id: Optional[str],
                   panel_describe: Optional[str], storage: Optional[str],
                   user_id: Optional[str], section: Optional[str],
                   state: int = GlassState.PENDING) -> GlassStorageData:
        """构建一条新记录；state 缺省 0（待入库），报废状态同时写 SCRAPDATE"""
        return GlassStorageData(
            ID=code_id,
            MODEL=(model or "").strip()[:_MODEL_MAX] or None,
            PanleID=(panel_id or "").strip()[:_PANEL_ID_MAX] or None,
            PanleDescribe=(panel_describe or "").strip()[:_PANEL_DESC_MAX] or None,
            STORAGE=(storage or "").strip()[:_STORAGE_MAX] or None,
            STATE=state,
            INDATE=_now(),
            SCRAPDATE=_now() if state == GlassState.SCRAPPED else None,
            USERID=(user_id or "").strip()[:_USER_MAX] or None,
            SECTION=(section or "").strip()[:_SECTION_MAX] or None,
        )

    @staticmethod
    def _map_header(header_row) -> dict:
        """表头行 → {列下标: 字段名}；按名称映射（同义词见 _HEADER_SYNONYMS），未知列忽略"""
        mapping = {}
        taken = set()
        for idx, cell in enumerate(header_row or []):
            name = str(cell).strip() if cell is not None else ""
            for field, synonyms in _HEADER_SYNONYMS.items():
                if name in synonyms and field not in taken:
                    mapping[idx] = field
                    taken.add(field)
                    break
        return mapping

    @classmethod
    def _parse_rows(cls, all_rows: list) -> tuple:
        """按表头映射解析数据行，返回 (记录列表, 跳过的说明行数)
        - 条码含括号说明文字的行视为模板示例行，自动跳过
        - 空行自动跳过；状态列可选（0~5，缺省 0），数量列缺省 1
        """
        if not all_rows:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="Excel 文件为空", status_code=400,
            )
        col_map = cls._map_header(all_rows[0])
        if "code_id" not in col_map.values():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="表头中找不到玻璃条码列（玻璃條碼/玻璃条码/玻璃編碼）",
                status_code=400,
            )
        records, demo_skipped = [], 0
        for line, raw in enumerate(all_rows[1:], start=2):
            values = {
                field: (raw[idx].strip() if isinstance(raw[idx], str) else raw[idx])
                if idx < len(raw) else None
                for idx, field in col_map.items()
            }
            if not any(v is not None and str(v).strip() != "" for v in values.values()):
                continue  # 跳过空行
            code_id = str(values.get("code_id") or "").strip()
            if "(" in code_id or "（" in code_id:
                demo_skipped += 1  # 模板说明示例行
                continue
            if not code_id:
                raise BusinessException(
                    code=ErrorCode.PARAM_ERROR,
                    message=f"第 {line} 行：玻璃条码不能为空",
                    status_code=400,
                )
            try:
                number = int(values["number"]) if values.get("number") is not None else 1
            except (TypeError, ValueError):
                raise BusinessException(
                    code=ErrorCode.PARAM_ERROR,
                    message=f"第 {line} 行：数量列必须为整数",
                    status_code=400,
                )
            state = GlassState.PENDING
            if values.get("state") is not None and str(values["state"]).strip() != "":
                try:
                    state = int(values["state"])
                except (TypeError, ValueError):
                    state = -1
                if state not in GlassState.TEXT:
                    raise BusinessException(
                        code=ErrorCode.PARAM_ERROR,
                        message=f"第 {line} 行：状态列必须为 0~5 的状态码",
                        status_code=400,
                    )
            values.update({"code_id": code_id, "number": number, "state": state})
            records.append(values)
        return records, demo_skipped

    # ---------- 列表 / 详情 / 仓库 ----------

    async def list_glasses(self, page: PaginationParams, glass_type: Optional[str] = None) -> dict:
        """玻璃列表（替代旧 /tower/glass/getlist）
        type：all（默认）=除报废外的全部玻璃；review=审核中；scrap=报废；0~5=按状态码精确过滤"""
        view = (glass_type or "all").strip().lower()
        if view not in _LIST_TYPES:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"type 参数无效：{glass_type}（可选 all/review/scrap 或状态码 0~5）",
                status_code=400,
            )
        stmt = select(GlassStorageData)
        if view == "all":
            stmt = stmt.where(GlassStorageData.STATE != GlassState.SCRAPPED)
        elif view == "review":
            stmt = stmt.where(GlassStorageData.STATE == GlassState.REVIEWING)
        elif view == "scrap":
            stmt = stmt.where(GlassStorageData.STATE == GlassState.SCRAPPED)
        else:
            stmt = stmt.where(GlassStorageData.STATE == int(view))

        total = (await self.db.execute(
            select(func.count()).select_from(stmt.subquery())
        )).scalar() or 0

        stmt = stmt.order_by(GlassStorageData.INDATE.desc(), GlassStorageData.ID)
        stmt = stmt.offset(page.offset).limit(page.page_size)
        rows = (await self.db.execute(stmt)).scalars().all()
        return {"total": total, "items": [self._to_dict(r) for r in rows]}

    async def get_by_code(self, code_id: str) -> dict:
        """按条码获取单条玻璃记录"""
        return self._to_dict(await self._get_or_404(code_id))

    async def get_statistics(self) -> dict:
        """各状态玻璃数量统计（按状态汇总，对应前端三个视图的待办数）"""
        stmt = (
            select(GlassStorageData.STATE, func.count(GlassStorageData.ID))
            .group_by(GlassStorageData.STATE)
        )
        rows = (await self.db.execute(stmt)).all()
        counts = {state: cnt for state, cnt in rows}
        by_state = [
            {"state": s, "state_text": GlassState.TEXT[s], "count": counts.get(s, 0)}
            for s in sorted(GlassState.TEXT)
        ]
        total = sum(counts.values())
        scrap = counts.get(GlassState.SCRAPPED, 0)
        return {
            "total": total,                                  # 全部记录数
            "view_all": total - scrap,                       # “全部玻璃”视图（除报废）
            "view_review": counts.get(GlassState.REVIEWING, 0),  # 待审核数
            "view_scrap": scrap,                             # 报废数
            "by_state": by_state,
        }

    async def get_warehouses(self) -> list:
        """仓库信息（替代旧 /tower/glass/gethouse）：按储位汇总总数与在库数"""
        stmt = (
            select(
                GlassStorageData.STORAGE,
                func.count(GlassStorageData.ID).label("total"),
                func.sum(case((GlassStorageData.STATE == GlassState.IN_STOCK, 1), else_=0)).label("in_stock"),
            )
            .where(GlassStorageData.STORAGE.is_not(None))
            .group_by(GlassStorageData.STORAGE)
            .order_by(GlassStorageData.STORAGE)
        )
        result = await self.db.execute(stmt)
        return [
            {"storage": (storage or "").strip(), "total": total, "in_stock": in_stock or 0}
            for storage, total, in_stock in result.all()
            if (storage or "").strip()
        ]

    # ---------- 登记 / 删除 ----------

    async def register(self, payload: GlassCreate) -> dict:
        """玻璃登记（替代旧 /tower/glass/write）
        条码由后端按前缀 + 5 位自增序号生成（旧 writeGlass 逻辑）
        state 可选：缺省 0（待入库），可指定 1（在库）等直接入库"""
        ids = await self._generate_ids(payload.code_id, payload.number or 1)
        state = payload.state if payload.state is not None else GlassState.PENDING

        rows = [
            self._build_row(i, payload.model, payload.panel_id, payload.panel_describe,
                            payload.storage, payload.user_id, payload.section, state=state)
            for i in ids
        ]
        self.db.add_all(rows)
        await self.db.commit()
        return {"code_ids": ids, "count": len(ids)}

    async def delete(self, code_id: str) -> bool:
        """删除玻璃（替代旧 GET /tower/glass/delete，动词归位为 DELETE）"""
        await self._get_or_404(code_id)
        await self.db.execute(
            sa_delete(GlassStorageData).where(GlassStorageData.ID == code_id)
        )
        await self.db.commit()
        return True

    # ---------- 状态流转 ----------

    async def transition(self, code_id: str, payload: GlassTransition) -> dict:
        """
        状态流转（合并替代旧 apply/scrap/pass/in/out 五个 GET 接口）
        非法流转（源状态不满足）返回 400；记录不存在返回 404
        """
        row = await self._get_or_404(code_id)
        sources, target = _TRANSITIONS[payload.action]

        if payload.action in _USER_REQUIRED_ACTIONS and not (payload.user_id or "").strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"动作 {payload.action.value} 需要提供操作人工号 user_id",
                status_code=400,
            )
        if row.STATE not in sources:
            allowed = "、".join(GlassState.TEXT[s] for s in sorted(sources))
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"当前状态 [{GlassState.TEXT.get(row.STATE, row.STATE)}] "
                        f"不允许执行 {payload.action.value}（仅允许：{allowed}）",
                status_code=400,
            )

        row.STATE = target
        applicant_id = payload.user_id.strip()[:_USER_MAX] if payload.user_id else None
        if applicant_id:
            row.USERID = applicant_id
        now = _now()
        if payload.action == GlassAction.CHECK_IN:
            row.INDATE = now
        elif payload.action == GlassAction.CHECK_OUT:
            row.OUTDATE = now
        elif payload.action == GlassAction.SCRAP:
            row.SCRAPDATE = now

        self.db.add(row)
        await self.db.commit()
        await self.db.refresh(row)  # commit 后属性失效，refresh 避免 MissingGreenlet
        data = self._to_dict(row)

        if settings.GLASS_NOTIFY_ENABLED:
            section = (row.SECTION or "").strip() or None
            if payload.action == GlassAction.APPLY and applicant_id:
                applicant_name = (
                    await self.db.execute(select(User.USERNAME).where(User.USERID == applicant_id))
                ).scalar_one_or_none()
                await notify_glass_applied(
                    self.db, code_id=code_id, section=section, applicant_id=applicant_id,
                    applicant_name=(applicant_name or "").strip() or None)
            elif payload.action in (GlassAction.APPROVE, GlassAction.REJECT):
                applicant = await find_glass_applicant(self.db, code_id)
                operator_id = applicant_id
                operator_name = None
                if operator_id:
                    operator_name = (
                        await self.db.execute(select(User.USERNAME).where(User.USERID == operator_id))
                    ).scalar_one_or_none()
                await notify_glass_result(
                    self.db, code_id=code_id, approved=payload.action == GlassAction.APPROVE,
                    applicant_id=applicant or "", operator_id=operator_id,
                    operator_name=(operator_name or "").strip() or None)
        return data

    # ---------- 模板与批量导入 ----------

    @staticmethod
    def template_path():
        """导入模板文件路径（static/glass-template.xlsx）"""
        return STATIC_DIR / "glass-template.xlsx"

    async def bulk_import(self, file_bytes: bytes, user: str) -> dict:
        """
        Excel 批量登记/历史数据迁移（替代旧 /tower/glass/upload）
        - 按表头列名映射解析（列序无关、未知列忽略、新旧模板与简繁体均接受）
        - 模板说明行与空行自动跳过；状态列可选（0~5）
        - 条码列：若为完整条码（不含括号说明）则直接使用；若为前缀则按前缀+5位序号生成
        - 数量列 >1 时，条码列视为前缀，按前缀+5位序号生成多条
        """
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
        all_rows = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
        wb.close()

        records, demo_skipped = self._parse_rows(all_rows)

        new_rows = []
        seen_ids = set()
        for rec in records:
            code_id = rec["code_id"]
            number = rec["number"]
            # 判断条码列是完整条码还是前缀：
            # - 数量=1 且条码长度>8 → 视为完整条码直接使用
            # - 数量>1 或 条码长度≤8 → 视为前缀，按前缀+5位序号生成
            if number == 1 and len(code_id) > _ID_MAX - 5:
                ids = [code_id]
            else:
                ids = await self._generate_ids(code_id, number)
            if any(i in seen_ids for i in ids):
                raise BusinessException(
                    code=ErrorCode.PARAM_ERROR,
                    message=f"文件内条码重复：{code_id}",
                    status_code=400,
                )
            seen_ids.update(ids)
            for i in ids:
                new_rows.append(self._build_row(
                    i, rec.get("model"), rec.get("panel_id"), rec.get("panel_describe"),
                    rec.get("storage"), user, None, state=rec["state"],
                ))

        # 与库内已有条码比对，存在的跳过
        if new_rows:
            all_ids = [r.ID for r in new_rows]
            existing = set((await self.db.execute(
                select(GlassStorageData.ID).where(GlassStorageData.ID.in_(all_ids))
            )).scalars().all())
            to_insert = [r for r in new_rows if r.ID not in existing]
            skipped = sorted(all_ids[i] for i in range(len(all_ids)) if all_ids[i] in existing)
        else:
            to_insert, skipped = [], []

        if to_insert:
            self.db.add_all(to_insert)
            await self.db.commit()
        return {
            "imported": len(to_insert),
            "skipped": len(skipped),
            "skipped_ids": skipped,
            "demo_skipped": demo_skipped,
        }
