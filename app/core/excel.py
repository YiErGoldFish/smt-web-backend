"""
Excel 工具
=========
基于 openpyxl 的读写助手，供生产目标值 / ICT / 点检导入导出共用。
约束：openpyxl 是同步库，调用方若在 async 端点中应控制文件规模（本项目均为小型配置表）。
"""
from io import BytesIO
from pathlib import Path
from typing import List, Optional, Tuple

from openpyxl import Workbook, load_workbook


def read_sheet(path: Path) -> Tuple[List[str], List[list]]:
    """
    读取工作簿第一个 sheet
    :return: (表头列表, 数据行列表)；文件不存在时返回 ([], [])
    """
    if not path.exists():
        return [], []
    wb = load_workbook(path, read_only=True)
    ws = wb.active
    rows = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
    wb.close()
    if not rows:
        return [], []
    headers = [str(h) if h is not None else "" for h in rows[0]]
    return headers, [list(r) for r in rows[1:]]


def rows_to_records(headers: List[str], rows: List[list]) -> List[dict]:
    """把 (表头, 行) 转成字典列表，供 JSON 响应"""
    return [
        {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers))}
        for row in rows
        if any(v is not None and str(v).strip() != "" for v in row)
    ]


def build_workbook_bytes(headers: List[str], rows: List[list]) -> BytesIO:
    """
    在内存中构建工作簿并返回字节流（用于导出/下载响应）
    """
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(list(row))
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def write_sheet(path: Path, headers: List[str], rows: List[list]) -> None:
    """整体重写工作簿（表头 + 数据行）"""
    buffer = build_workbook_bytes(headers, rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(buffer.getvalue())
