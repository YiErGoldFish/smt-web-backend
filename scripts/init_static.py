"""初始化 static 目录：Excel 模板 + 目标值表 + markdown 示例（执行后可删除）

模板特性：
- 表头加粗 + 浅蓝背景 + 边框，列宽自适应
- 示例数据行以灰色斜体标注，便于用户区分
- glass-template / sample-template 含第二个 sheet 填写说明
"""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
STATIC.mkdir(exist_ok=True)
(STATIC / "markdown").mkdir(exist_ok=True)

# ── 样式常量 ──────────────────────────────────────────────
_HEADER_FONT = Font(bold=True, size=11)
_HEADER_FILL = PatternFill("solid", fgColor="D6EAF8")   # 浅蓝背景
_HEADER_ALIGN = Alignment(horizontal="center", vertical="center")
_THIN_BORDER = Border(
    left=Side(style="thin"), right=Side(style="thin"),
    top=Side(style="thin"), bottom=Side(style="thin"),
)
_EXAMPLE_FONT = Font(italic=True, color="808080")         # 灰色斜体
_SECTION_FONT = Font(bold=True, size=12, color="2C3E50")  # 说明页小标题
_NOTE_FONT = Font(size=11, color="333333")                 # 说明页正文
_WARN_FILL = PatternFill("solid", fgColor="FFF3CD")       # 浅黄背景（注意行）


def make(path: Path, headers: list, rows: list = None,
         col_widths: list = None, example_count: int = 0,
         extra_sheets=None):
    """
    生成带格式的 Excel 模板。
    :param example_count: 前 N 行数据视为示例行，以灰色斜体显示
    :param extra_sheets: 可选回调 (wb) -> None，用于添加额外 sheet
    """
    wb = Workbook()
    ws = wb.active

    # ── 表头行 ──
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGN
        cell.border = _THIN_BORDER

    # ── 数据行 ──
    for row_idx, row_data in enumerate(rows or [], start=2):
        is_example = row_idx - 1 <= example_count
        for col_idx, val in enumerate(row_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.border = _THIN_BORDER
            if is_example:
                cell.font = _EXAMPLE_FONT

    # ── 列宽：优先使用指定值，否则按表头/数据最大长度估算 ──
    for col_idx in range(1, len(headers) + 1):
        if col_widths and col_idx - 1 < len(col_widths):
            ws.column_dimensions[get_column_letter(col_idx)].width = col_widths[col_idx - 1]
        else:
            max_len = len(str(headers[col_idx - 1]))
            for row_data in (rows or []):
                if col_idx - 1 < len(row_data) and row_data[col_idx - 1] is not None:
                    max_len = max(max_len, len(str(row_data[col_idx - 1])))
            # 中文字符约占 2 倍宽度，简单 ×1.8 估算
            ws.column_dimensions[get_column_letter(col_idx)].width = max(max_len * 1.8 + 2, 10)

    if extra_sheets:
        extra_sheets(wb)

    # 先写临时文件再覆盖，避免目标文件被占用时直接写入失败
    import tempfile
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".xlsx", dir=str(path.parent))
    import os
    os.close(tmp_fd)
    wb.save(tmp_path)
    try:
        os.replace(tmp_path, str(path))
    except PermissionError:
        # 目标文件被占用，保留临时文件并提示
        fallback = path.with_suffix(".xlsx.new")
        os.replace(tmp_path, str(fallback))
        print(f"WARNING: {path} 被占用，已写入 {fallback}，请关闭后手动重命名")
        return
    print("created:", path)


# ── 点检导入模板（列与旧项目导出列一致，ID 列导入时忽略） ──

def _add_sample_help_sheet(wb):
    """点检模板第二个 sheet：填写说明"""
    ws = wb.create_sheet("填写说明")

    def section(row_idx, text):
        cell = ws.cell(row=row_idx, column=1, value=text)
        cell.font = _SECTION_FONT

    def note(row_idx, text, warn=False):
        cell = ws.cell(row=row_idx, column=1, value=text)
        cell.font = _NOTE_FONT
        if warn:
            cell.fill = _WARN_FILL
            ws.merge_cells(start_row=row_idx, start_column=1,
                           end_row=row_idx, end_column=4)

    r = 1
    section(r, "一、导入规则"); r += 1
    note(r, "1. Sample SN 为唯一必填列，缺失该列表头将报错")
    r += 1
    note(r, "2. 列顺序任意，系统按表头名称自动映射（支持简繁体）")
    r += 1
    note(r, "3. 未知列自动忽略，空行自动跳过")
    r += 1
    note(r, "4. 课别（section）和操作人（user）由前端表单传入，不在模板中填写")
    r += 2

    section(r, "二、日期格式说明"); r += 1
    note(r, "支持以下日期格式（自动识别）：")
    r += 1
    date_fmts = [
        "yyyy-MM-dd        例：2026-08-21",
        "yyyy/MM/dd        例：2026/08/21",
        "yyyyMMdd          例：20260821",
        "yyyy-MM-dd HH:mm:ss  例：2026-08-21 08:00:00",
        "yyyy/MM/dd HH:mm:ss  例：2026/08/21 08:00:00",
    ]
    for fmt in date_fmts:
        note(r, f"   {fmt}")
        r += 1
    note(r, "Excel 日期单元格会自动转为 yyyyMMdd 格式存储", warn=True)
    r += 2

    section(r, "三、逾期提醒天数"); r += 1
    note(r, "1. 必须为正整数，如 7、14、30")
    r += 1
    note(r, "2. 到期提醒功能会以此天数为阈值，在结束时间前 N 天发出告警")
    r += 1
    note(r, "3. 未填写则使用系统默认阈值（30 天）")
    r += 2

    section(r, "四、各列说明"); r += 1
    col_notes = [
        "Sample機種名稱：选填，最长 20 字符",
        "Sample SN：必填，最长 20 字符，点检样品序列号",
        "站點：选填，最长 20 字符（如 SMT-1、ICT-2）",
        "點檢結果：选填，最长 20 字符（如 OK、NG）",
        "開始使用時間：选填，日期格式（见上方）",
        "結束使用時間：选填，日期格式（见上方），到期提醒的依据",
        "負責人：选填，最长 20 字符（工号或姓名）",
        "狀態：选填，最长 40 字符（自由文本，如 正常、維修中）",
        "逾期提醒天數：选填，正整数（如 30），缺省 30 天",
    ]
    for t in col_notes:
        note(r, t)
        r += 1

    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 40
    ws.column_dimensions["D"].width = 10


make(STATIC / "sample-template.xlsx",
     ["Sample機種名稱", "Sample SN", "站點", "點檢結果", "開始使用時間",
      "結束使用時間", "負責人", "狀態", "逾期提醒天數"],
     rows=[
         ["SAMPLE-A", "SN20260001", "SMT-1", "OK", "2026-01-01", "2026-06-30", "U001", "正常", 30],
         ["SAMPLE-B", "SN20260002", "ICT-2", "OK", "2026-03-01", "2026-09-01", "U002", "正常", 14],
     ],
     example_count=2,
     extra_sheets=_add_sample_help_sheet)

# ── 玻璃导入模板（含狀態列 + 填写说明 sheet） ──

def _add_glass_help_sheet(wb):
    """玻璃模板第二个 sheet：填写说明 + 状态码对照表"""
    ws = wb.create_sheet("填写说明")

    def section(row_idx, text):
        cell = ws.cell(row=row_idx, column=1, value=text)
        cell.font = _SECTION_FONT

    def note(row_idx, text, warn=False):
        cell = ws.cell(row=row_idx, column=1, value=text)
        cell.font = _NOTE_FONT
        if warn:
            cell.fill = _WARN_FILL
            ws.merge_cells(start_row=row_idx, start_column=1,
                           end_row=row_idx, end_column=4)

    r = 1
    section(r, "一、条码填写规则"); r += 1
    note(r, "1. 数量=1 且条码长度>8位 → 视为【完整条码】，直接使用（如 GL0100001）")
    r += 1
    note(r, "2. 数量>1 或 条码长度≤8位 → 视为【前缀】，系统自动补5位序号")
    r += 1
    note(r, "   例：前缀 GL01，数量 3 → 生成 GL0100001、GL0100002、GL0100003")
    r += 1
    note(r, "3. 条码含括号说明的行（如 GL(6位前缀+序号)）视为模板示例，自动跳过", warn=True)
    r += 1
    note(r, "4. 条码总长上限 13 位，前缀上限 8 字符")
    r += 2

    section(r, "二、状态码对照表"); r += 1
    state_headers = ["状态码", "含义", "说明"]
    for ci, h in enumerate(state_headers, 1):
        cell = ws.cell(row=r, column=ci, value=h)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.border = _THIN_BORDER
    r += 1
    states = [
        (0, "待入库", "默认状态，登记后等待入库操作"),
        (1, "在库", "已入库，可执行出库或报废"),
        (2, "出库", "已出库"),
        (3, "报废", "已报废（导入时同步写入报废日期）"),
        (4, "审核中", "已申请，等待审核通过"),
        (5, "过审核", "审核通过，可执行入库"),
    ]
    for code, name, desc in states:
        ws.cell(row=r, column=1, value=code).border = _THIN_BORDER
        ws.cell(row=r, column=2, value=name).border = _THIN_BORDER
        ws.cell(row=r, column=3, value=desc).border = _THIN_BORDER
        r += 1
    r += 1

    section(r, "三、各列说明"); r += 1
    col_notes = [
        "玻璃編碼：必填。完整条码或前缀（见上方规则）",
        "機種：选填，最长 15 字符",
        "面板ID：选填，最长 15 字符",
        "面板描述：选填，最长 13 字符",
        "庫位：选填，最长 6 字符",
        "數量：选填，正整数（1~99999），缺省为 1",
        "狀態：选填，0~5 状态码（见上方对照表），缺省为 0（待入库）",
    ]
    for t in col_notes:
        note(r, t)
        r += 1

    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 40
    ws.column_dimensions["D"].width = 10


make(STATIC / "glass-template.xlsx",
     ["玻璃編碼", "機種", "面板ID", "面板描述", "庫位", "數量", "狀態"],
     rows=[
         ["GL(6位前缀+序号)", "MODEL_A", "P001", "描述信息", "A01", 1, 0],
         ["GL0100001", "MODEL_B", "P002", "另一描述", "B02", 1, 1],
         ["GL02", "MODEL_C", "P003", "批量示例", "C03", 3, 0],
     ],
     example_count=3,
     extra_sheets=_add_glass_help_sheet)

# ── 目标值配置表（ZDH 自动线 / SDX 手动线） ──
make(STATIC / "TargetSetting_ZDH.xlsx",
     ["線體", "機種", "目標產量", "目標良率"],
     [["ZDH-1", "SAMPLE", 1000, 98.5]],
     example_count=1)
make(STATIC / "TargetSetting_SDX.xlsx",
     ["線體", "機種", "目標產量", "目標良率"],
     [["SDX-1", "SAMPLE", 500, 97.0]],
     example_count=1)

# markdown 示例内容
(STATIC / "markdown" / "readme.md").write_text(
    "# 示例文档\n\n这是 `GET /api/v1/files/markdown/readme` 返回的示例内容。\n",
    encoding="utf-8",
)
print("created:", STATIC / "markdown" / "readme.md")
