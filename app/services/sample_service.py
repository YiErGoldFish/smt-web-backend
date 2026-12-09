"""
@Time : 2026/7/16 11:14
@Author : GoldFish
@File : sample_service.py
@Description:点检服务层（RESTful 重构后提供完整 CRUD）
"""
from typing import Optional
from datetime import date, datetime

from app.core.logging import logger
from app.core.storage import STATIC_DIR
from app.dependencies import get_db
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.sample_db import Sample
from app.schemas.sample import SampleCreate, SampleUpdate, SampleExpiringItem
from app.schemas.exception import BusinessException, ErrorCode
from sqlalchemy import select, update, delete

# 导入/导出/模板共用的列结构（与旧项目导出列一致）
EXPORT_HEADERS = [
    "Sample機種名稱", "Sample SN", "站點", "點檢結果", "開始使用時間",
    "結束使用時間", "負責人", "狀態", "逾期提醒天數", "ID",
]
# 导入模板不含 ID 列，导入时按位置映射到数据库列（导出等固定列场景使用）
IMPORT_COLUMN_FIELDS = [
    "SAMP_MODEL", "SAMP_SN", "SAMP_STATION", "SAMP_RESULT",
    "SAMP_BTIME", "SAMP_ETIME", "SAMP_OWNER", "SAMP_STATE", "WARNINGTIME",
]

# 导入表头同义词表：同时兼容旧模板（库列名 SAMP_*）与现行模板（繁体中文列名），
# 列顺序任意、未知列忽略（参照玻璃模块的 header-based 映射机制）
IMPORT_HEADER_SYNONYMS = {
    "SAMP_MODEL": {"SAMP_MODEL", "Sample機種名稱", "Sample机种名称"},
    "SAMP_SN": {"SAMP_SN", "Sample SN"},
    "SAMP_STATION": {"SAMP_STATION", "站點", "站点"},
    "SAMP_RESULT": {"SAMP_RESULT", "點檢結果", "点检结果"},
    "SAMP_BTIME": {"SAMP_BTIME", "開始使用時間", "开始使用时间"},
    "SAMP_ETIME": {"SAMP_ETIME", "結束使用時間", "结束使用时间", "使用有效期"},
    "SAMP_OWNER": {"SAMP_OWNER", "負責人", "负责人"},
    "SAMP_STATE": {"SAMP_STATE", "狀態", "状态"},
    "WARNINGTIME": {"WARNINGTIME", "逾期提醒天數", "逾期提醒天数"},
}

# 日期兼容格式：生产库统一存 yyyyMMdd 无分隔符（如 20260826），
# 另有斜杠/带时分秒等旧系统写法，读取时全部兼容
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d",
                "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S")

# 统一归一为 yyyyMMdd 的日期列（库中均为 nchar(10)，恰好放下 8 位日期）
DATE_COLUMN_FIELDS = ("SAMP_BTIME", "SAMP_ETIME", "SAMP_VTIME")

# 批量导入中日期列的中文列名（用于报错提示）
IMPORT_DATE_LABELS = {"SAMP_BTIME": "開始使用時間", "SAMP_ETIME": "結束使用時間"}


def parse_date_loose(raw: str) -> Optional[date]:
    """宽松解析日期字符串，全部格式都失败时返回 None"""
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def normalize_date_display(raw) -> Optional[str]:
    """读取路径用：宽松解析后统一为 yyyyMMdd；解析不了时原样返回（历史脏数据不拦截展示）"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    parsed = parse_date_loose(text)
    return parsed.strftime("%Y%m%d") if parsed else text


def normalize_date_strict(raw, field_label: str) -> Optional[str]:
    """写入路径用：登记/维护的日期统一归一为 yyyyMMdd，无法识别直接报参数错误"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    parsed = parse_date_loose(text)
    if parsed is None:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR,
            message=f"{field_label}日期格式无法识别：{text}，应为 20260101 形式",
            status_code=400,
        )
    return parsed.strftime("%Y%m%d")


def normalize_record_dates(values: dict) -> dict:
    """ORM model_dump 结果中的日期列统一为 yyyyMMdd（读取路径，宽松）"""
    for field in DATE_COLUMN_FIELDS:
        if field in values:
            values[field] = normalize_date_display(values[field])
    return values


class SampleService:
    """
    点检服务层,通过依赖注入获取数据库会话
    """

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    async def get_sample(self, section):
        """
        按课别获取点检数据列表
        :param section: 课别
        :return: Sample 记录列表
        """
        stmt = select(Sample).where(Sample.SAMP_SECTION == section)
        result = await self.db.execute(stmt)
        # 服务层必须返回数据而不是 print；禁止用 print 代替日志
        return result.scalars().all()

    async def get_by_id(self, sample_id: int) -> Optional[Sample]:
        """
        按主键获取单条点检记录
        :param sample_id: 记录ID
        :return: Sample 记录；不存在返回 None
        """
        stmt = select(Sample).where(Sample.ID == sample_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, payload: SampleCreate) -> Sample:
        """
        创建点检记录（Schema 字段 → 数据库列的映射集中在这里）
        日期字段统一归一为 yyyyMMdd 存储
        """
        payload.btime = normalize_date_strict(payload.btime, "开始使用时间")
        payload.etime = normalize_date_strict(payload.etime, "使用有效期")
        payload.vtime = normalize_date_strict(payload.vtime, "点检时间")
        record = Sample(
            SAMP_MODEL=payload.model,
            SAMP_SN=payload.sn,
            SAMP_STATION=payload.station,
            SAMP_RESULT=payload.result,
            SAMP_BTIME=payload.btime,
            SAMP_ETIME=payload.etime,
            SAMP_VTIME=payload.vtime,
            SAMP_OWNER=payload.owner,
            SAMP_STATE=payload.state,
            SAMP_ADDER=payload.adder,
            WARNINGTIME=payload.warningtime,
            SAMP_SECTION=payload.section,
            SAMP_CTIME=datetime.now(),
        )
        self.db.add(record)
        await self.db.commit()
        await self.db.refresh(record)
        return record

    async def update(self, sample_id: int, payload: SampleUpdate) -> bool:
        """
        部分更新点检记录（只更新传入的字段）
        - 日期字段统一归一为 yyyyMMdd
        - 更新 etime（维护延长有效期）时自动把 SAMP_VTIME 记为当天
        :return: 是否有记录被更新
        """
        field_map = {
            "btime": Sample.SAMP_BTIME,
            "etime": Sample.SAMP_ETIME,
            "owner": Sample.SAMP_OWNER,
            "state": Sample.SAMP_STATE,
            "warningtime": Sample.WARNINGTIME,
            "vtime": Sample.SAMP_VTIME,
        }
        date_labels = {"btime": "开始使用时间", "etime": "使用有效期", "vtime": "点检时间"}
        values = {}
        for key, column in field_map.items():
            value = getattr(payload, key)
            if value is None:
                continue
            if key in date_labels:
                value = normalize_date_strict(value, date_labels[key])
            values[column] = value
        if not values:
            return False
        # 维护延长有效期时自动把 SAMP_VTIME 盖章为当天，保留最近一次延长操作的日期
        if field_map["etime"] in values:
            values[field_map["vtime"]] = date.today().strftime("%Y%m%d")

        stmt = update(Sample).where(Sample.ID == sample_id).values(values)
        result = await self.db.execute(stmt)
        await self.db.commit()
        return result.rowcount > 0

    async def delete(self, sample_id: int) -> bool:
        """
        删除点检记录
        :return: 是否有记录被删除
        """
        stmt = delete(Sample).where(Sample.ID == sample_id)
        result = await self.db.execute(stmt)
        await self.db.commit()
        return result.rowcount > 0

    @classmethod
    def _map_import_header(cls, header_row) -> dict:
        """表头行 → {列下标: 字段名}；按名称映射（同义词见 IMPORT_HEADER_SYNONYMS），未知列忽略"""
        mapping = {}
        taken = set()
        for idx, cell in enumerate(header_row or []):
            name = str(cell).strip() if cell is not None else ""
            for field, synonyms in IMPORT_HEADER_SYNONYMS.items():
                if name in synonyms and field not in taken:
                    mapping[idx] = field
                    taken.add(field)
                    break
        return mapping

    async def bulk_import(self, file_bytes: bytes, user: str, section: str) -> dict:
        """
        Excel 批量导入（替代旧 /line/sample/excelup）
        - 表头驱动解析：旧模板（SAMP_* 列名）与现行模板（繁体中文列名）都支持，列顺序任意
        - section 以参数为准，adder 记为操作人
        """
        from io import BytesIO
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
        rows = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
        wb.close()

        if not rows:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="Excel 文件为空", status_code=400,
            )
        col_map = self._map_import_header(rows[0])
        if "SAMP_SN" not in col_map.values():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="表头中找不到 Sample SN 列（SAMP_SN / Sample SN），请检查模板",
                status_code=400,
            )

        inserted = 0
        for row_no, raw in enumerate(rows[1:], start=2):  # 行号含表头行，报错时直接定位
            values = {
                field: (raw[idx] if idx < len(raw) else None)
                for idx, field in col_map.items()
            }
            if not any(v is not None and str(v).strip() != "" for v in values.values()):
                continue  # 跳过空行
            if values.get("WARNINGTIME") is not None:
                try:
                    values["WARNINGTIME"] = int(values["WARNINGTIME"])
                except (TypeError, ValueError):
                    raise BusinessException(
                        code=ErrorCode.PARAM_ERROR,
                        message="逾期提醒天數列必须为整数",
                        status_code=400,
                    )
            # CHAR 定长列防御：Excel 单元格可能带空格；日期单元格可能是 datetime
            cleaned = {}
            for k, v in values.items():
                if isinstance(v, str):
                    cleaned[k] = v.strip()
                elif isinstance(v, datetime):
                    cleaned[k] = v.strftime("%Y%m%d")  # 与生产库 yyyyMMdd 存储格式对齐
                else:
                    cleaned[k] = v
            # 日期列统一归一为 yyyyMMdd；无法识别的格式直接报错，避免脏数据入库
            for field, label in IMPORT_DATE_LABELS.items():
                value = cleaned.get(field)
                if isinstance(value, str) and value:
                    parsed = parse_date_loose(value)
                    if parsed is None:
                        raise BusinessException(
                            code=ErrorCode.PARAM_ERROR,
                            message=f"第 {row_no} 行「{label}」列日期格式无法识别：{value}，应为 20260101 形式",
                            status_code=400,
                        )
                    cleaned[field] = parsed.strftime("%Y%m%d")
            self.db.add(Sample(**cleaned, SAMP_ADDER=user, SAMP_SECTION=section,
                               SAMP_CTIME=datetime.now()))
            inserted += 1
        if inserted:
            await self.db.commit()
        return {"inserted_count": inserted, "user": user, "section": section}

    async def export_rows(self, section: str):
        """
        导出点检数据（替代旧 /line/sample/downloaddata）
        :return: (表头, 数据行)，列结构与旧项目导出保持一致
        """
        records = await self.get_sample(section)
        rows = [
            [
                r.SAMP_MODEL, r.SAMP_SN, r.SAMP_STATION, r.SAMP_RESULT,
                normalize_date_display(r.SAMP_BTIME), normalize_date_display(r.SAMP_ETIME),
                r.SAMP_OWNER, r.SAMP_STATE,
                r.WARNINGTIME, r.ID,
            ]
            for r in records
        ]
        return EXPORT_HEADERS, rows

    async def get_expiring(self, section: str, default_days: int = 30, view_type: str = "warning") -> dict:
        """
        到期提醒（前端“到期提醒”界面数据源）
        - view_type 三种视图：
          all      → 全部课别的全部记录（忽略 section 参数）
          section  → 指定课别的全部记录
          warning  → 指定课别中的告警记录（已过期 + 即将到期）
        - 以 SAMP_ETIME（使用有效期，兼容 yyyyMMdd/yyyy-MM-dd 等格式）计算剩余天数
        - 提醒阈值以记录自身 WARNINGTIME 为准；未设置时回退到全局默认 default_days
        - all/section 视图中未设置/解析不了有效期的记录以 status=未设置 返回
        - 按剩余天数升序（最紧急在前，未设置的排最后）
        :return: {expired_count, expiring_count, items}
        """
        if view_type == "all":
            result = await self.db.execute(select(Sample))
            records = result.scalars().all()
        else:
            records = await self.get_sample(section)
        warning_only = view_type == "warning"
        today = date.today()
        items: list[SampleExpiringItem] = []
        no_etime_count = 0
        bad_format_count = 0
        bad_format_samples: list[str] = []
        for r in records:
            etime = (r.SAMP_ETIME or "").strip()
            etime_date = parse_date_loose(etime) if etime else None
            if not etime:
                no_etime_count += 1
            elif etime_date is None:
                bad_format_count += 1
                if len(bad_format_samples) < 3:
                    bad_format_samples.append(repr(r.SAMP_ETIME))
            if etime_date is None:
                if warning_only:
                    continue  # 告警视图不返回无有效期/格式非法的记录
                items.append(self._build_item(r, etime, r.WARNINGTIME, None, "未设置"))
                continue
            remaining = (etime_date - today).days
            # 阈值以记录自身 WARNINGTIME 为准，未设置时回退全局默认
            threshold = r.WARNINGTIME or default_days
            if remaining < 0:
                status = "已过期"
            elif remaining <= threshold:
                status = "即将到期"
            else:
                status = "正常"
            if warning_only and status == "正常":
                continue  # 距离到期还早，告警视图不提醒
            items.append(self._build_item(r, etime, r.WARNINGTIME, remaining, status))
        # 按剩余天数升序；remaining_days 为 None（未设置）的排最后
        items.sort(key=lambda x: (x.remaining_days is None, x.remaining_days or 0))
        expired_count = sum(1 for i in items if i.status == "已过期")
        expiring_count = sum(1 for i in items if i.status == "即将到期")
        # 关键链路可观测：前端界面没数据时可直接从日志定位过滤原因
        logger.info(
            f"到期提醒 | view={view_type} section={section} 总记录={len(records)} "
            f"返回={len(items)} 已过期={expired_count} 即将到期={expiring_count} "
            f"无有效期={no_etime_count} 格式非法={bad_format_count}"
        )
        if bad_format_samples:
            logger.warning(f"到期提醒 | 非法 SAMP_ETIME 样例: {bad_format_samples}")
        return {
            "expired_count": expired_count,
            "expiring_count": expiring_count,
            "items": items,
        }

    @staticmethod
    def _build_item(r: Sample, etime: Optional[str], warningtime: Optional[int],
                    remaining_days: Optional[int], status: str) -> SampleExpiringItem:
        """数据库记录 → 到期提醒响应条目（日期统一 yyyyMMdd，nchar 定长列去尾部空格）"""
        return SampleExpiringItem(
            id=r.ID,
            model=(r.SAMP_MODEL or "").strip(),
            sn=(r.SAMP_SN or "").strip(),
            station=(r.SAMP_STATION or "").strip(),
            btime=normalize_date_display(r.SAMP_BTIME),
            etime=normalize_date_display(etime),
            owner=(r.SAMP_OWNER or "").strip(),
            state=(r.SAMP_STATE or "").strip(),
            vtime=normalize_date_display(r.SAMP_VTIME),
            warningtime=warningtime,
            remaining_days=remaining_days,
            status=status,
        )

    @staticmethod
    def dump_record(r: Sample) -> dict:
        """ORM 记录 → 响应 dict（日期列统一 yyyyMMdd）"""
        return normalize_record_dates(r.model_dump())

    @staticmethod
    def template_path():
        """导入模板文件路径（static/sample-template.xlsx）"""
        return STATIC_DIR / "sample-template.xlsx"
