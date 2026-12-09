"""
日常点检服务层
==============
提供 /api/v1/inspection* 资源的业务逻辑。

本地 JSON 存储（storage/inspection/data.json），结构：
{
  "items":   [{id, name, description, sort_order, status,
               steps: [{id, step_name, step_order, sample_image_url,
                        key_points, check_standard}]}],
  "records": [{id, item_id, employee_id, results, submitted_at}]
}

旧项目 APP 端与管理端两套接口已合并，角色区分由路由层的管理员依赖承担。
"""
import asyncio
import json
import uuid
from datetime import datetime
from typing import List, Optional

from app.core.storage import INSPECTION_DATA_FILE
from app.schemas.inspection import (
    InspectionItemCreate,
    InspectionItemUpdate,
    InspectionRecordSubmit,
    InspectionStepCreate,
    InspectionStepUpdate,
)
from app.schemas.exception import BusinessException, ErrorCode

# 数据文件写入互斥锁（单进程部署下防止并发写坏 JSON）
_data_lock = asyncio.Lock()

_EMPTY = {"items": [], "records": []}


class InspectionService:
    """日常点检：检查项 / 步骤 / 点检记录"""

    # ---------- 数据读写 ----------

    def _read(self) -> dict:
        if not INSPECTION_DATA_FILE.exists():
            return {"items": [], "records": []}
        try:
            data = json.loads(INSPECTION_DATA_FILE.read_text(encoding="utf-8"))
            return {"items": data.get("items", []), "records": data.get("records", [])}
        except (json.JSONDecodeError, OSError):
            return {"items": [], "records": []}

    async def _write(self, data: dict) -> None:
        async with _data_lock:
            INSPECTION_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = INSPECTION_DATA_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(INSPECTION_DATA_FILE)

    def _find_item(self, data: dict, item_id: str) -> dict:
        for item in data["items"]:
            if item["id"] == item_id:
                return item
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"检查项不存在: {item_id}",
            status_code=404,
        )

    def _find_step(self, data: dict, step_id: str) -> tuple:
        """全局定位步骤（步骤 ID 全局唯一），返回 (所属检查项, 步骤)"""
        for item in data["items"]:
            for step in item.get("steps", []):
                if step["id"] == step_id:
                    return item, step
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message=f"检查步骤不存在: {step_id}",
            status_code=404,
        )

    # ---------- 查询 ----------

    async def list_records(self) -> List[dict]:
        """Web 端点检记录列表（替代旧 /line/pointcheck/getlist）"""
        return self._read()["records"]

    async def list_items(self) -> dict:
        """
        所有检查项含步骤（合并旧 APP 端 items 与管理端 admin/items）
        返回 {total, items}，与列表类接口统一
        """
        items = self._read()["items"]
        items.sort(key=lambda i: i.get("sort_order", 0))
        return {"total": len(items), "items": items}

    async def get_steps(self, item_id: str) -> List[dict]:
        """检查项步骤（替代旧 /api/inspection/items/<id>/steps）"""
        data = self._read()
        item = self._find_item(data, item_id)
        steps = item.get("steps", [])
        steps.sort(key=lambda s: s.get("step_order", 0))
        return steps

    # ---------- 点检记录 ----------

    async def submit_record(self, payload: InspectionRecordSubmit) -> dict:
        """提交点检结果（替代旧 /api/inspection/submit）"""
        data = self._read()
        self._find_item(data, payload.item_id)  # 检查项必须存在
        for result in payload.results:
            if not result.get("step_id"):
                raise BusinessException(
                    code=ErrorCode.PARAM_ERROR,
                    message="results 每项必须包含 step_id",
                    status_code=400,
                )
        record = {
            "id": uuid.uuid4().hex,
            "item_id": payload.item_id,
            "employee_id": payload.employee_id,
            "results": payload.results,
            "submitted_at": datetime.now().strftime("%Y%m%d"),
        }
        data["records"].append(record)
        await self._write(data)
        return record

    # ---------- 检查项管理（管理员） ----------

    async def create_item(self, payload: InspectionItemCreate) -> dict:
        """创建检查项（替代旧 /api/inspection/admin/item）"""
        data = self._read()
        item = {
            "id": uuid.uuid4().hex,
            "name": payload.name,
            "description": payload.description,
            "sort_order": payload.sort_order or 0,
            "status": 1,
            "steps": [],
        }
        data["items"].append(item)
        await self._write(data)
        return item

    async def update_item(self, item_id: str, payload: InspectionItemUpdate) -> dict:
        """更新检查项（替代旧 PUT /api/inspection/admin/item/<id>），只改传入字段"""
        data = self._read()
        item = self._find_item(data, item_id)
        for key in ("name", "description", "sort_order", "status"):
            value = getattr(payload, key)
            if value is not None:
                item[key] = value
        await self._write(data)
        return item

    async def delete_item(self, item_id: str) -> None:
        """删除检查项及关联步骤（替代旧 DELETE /api/inspection/admin/item/<id>）"""
        data = self._read()
        self._find_item(data, item_id)  # 不存在抛 404
        data["items"] = [i for i in data["items"] if i["id"] != item_id]
        await self._write(data)

    # ---------- 步骤管理（管理员） ----------

    async def add_step(self, item_id: str, payload: InspectionStepCreate) -> dict:
        """添加步骤（替代旧 /api/inspection/admin/item/<id>/step）"""
        data = self._read()
        item = self._find_item(data, item_id)
        step = {
            "id": uuid.uuid4().hex,
            "step_name": payload.step_name,
            "step_order": payload.step_order or 0,
            "sample_image_url": payload.sample_image_url,
            "key_points": payload.key_points,
            "check_standard": payload.check_standard,
        }
        item.setdefault("steps", []).append(step)
        await self._write(data)
        return step

    async def update_step(self, step_id: str, payload: InspectionStepUpdate) -> dict:
        """更新步骤（替代旧 PUT /api/inspection/admin/step/<id>），只改传入字段"""
        data = self._read()
        _, step = self._find_step(data, step_id)
        for key in ("step_name", "step_order", "sample_image_url", "key_points", "check_standard"):
            value = getattr(payload, key)
            if value is not None:
                step[key] = value
        await self._write(data)
        return step

    async def delete_step(self, step_id: str) -> None:
        """删除步骤（替代旧 DELETE /api/inspection/admin/step/<id>）"""
        data = self._read()
        item, _ = self._find_step(data, step_id)
        item["steps"] = [s for s in item.get("steps", []) if s["id"] != step_id]
        await self._write(data)
