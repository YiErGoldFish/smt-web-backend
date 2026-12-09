"""Transactional Check business operations; no engine/config imports or implicit I/O.

Every operation uses an isolated session bound to the injected get_db session.
Reads never mutate state or roll back a caller's unrelated transaction. Every
mutation starts with the singleton database UPDATE, so SQL Server workers share
one lock (not an asyncio lock). Authentication is re-read under that lock.
"""
import copy
import hashlib
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.check_db import (
    CheckState, CheckDevice, CheckDeviceEvent, CheckTemplate,
    CheckTemplateVersion, CheckPlan, CheckPlanEvent, CheckTask, CheckRecord,
    CheckImage, CheckImageReference,
)
from app.models.user_db import User
from app.schemas.check import (
    DeviceBatch, DevicePatch, TemplateCreate, DraftInput, TemplatePatch,
    RevisionInput, PlanCreate, PlanConfig, PlanPatch, ScheduleInput, PreviewInput,
    TaskCancel, SubmissionInput, ImageUploadInput,
)
from app.schemas.exception import BusinessException
from app.services.check_schedule import (
    api_time, as_utc, utc_now, local_date, expand, date_ranges_overlap, effective_after,
    latest_generation_at,
)

logger = logging.getLogger(__name__)


def fail(status, key, message, **data):
    raise BusinessException(1007 if status == 403 else status, message,
                            data={"error_key": key, **data}, status_code=status)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def new_id(prefix):
    return f"{prefix}_{uuid4().hex}"


def operation(*, write=False, manage=False, execute=False, public=False, system=False):
    def decorate(method):
        @wraps(method)
        async def wrapped(self, *args, **kwargs):
            try:
                async with self.session_factory() as db:
                    service = copy.copy(self)
                    service.db = db
                    # 事务提交后执行（如消息中心提醒）；回调自身负责吞掉异常
                    service._post_commit = []
                    async with db.begin():
                        if write:
                            result = await db.execute(update(CheckState).where(CheckState.id == 1).values(
                                revision=CheckState.revision + 1))
                            if result.rowcount != 1:
                                fail(503, "SERVICE_UNAVAILABLE", "点检数据库尚未部署，请先由管理员执行 Check.sql")
                        service.now = as_utc(self.clock())
                        service.state = await db.get(CheckState, 1)
                        if service.state is None:
                            fail(503, "SERVICE_UNAVAILABLE", "点检数据库尚未初始化")
                        if not system:
                            await service._authenticate(manage=manage, execute=execute, public=public)
                        result = await method(service, *args, **kwargs)
                    for callback in service._post_commit:
                        try:
                            await callback()
                        except Exception as exc:
                            logger.warning("Check post-commit callback failed (%s)", type(exc).__name__)
                    return result
            except SQLAlchemyError as exc:
                logger.warning("Check database operation failed (%s)", type(exc).__name__)
                fail(503, "SERVICE_UNAVAILABLE", "点检数据库暂不可用或尚未部署，请联系管理员后重试")
        return wrapped
    return decorate


class CheckService:
    # 未引用图片的默认保留天数；生产环境由 CHECK_IMAGE_RETENTION_DAYS 覆盖
    DEFAULT_RETENTION_DAYS = 7

    def __init__(self, db=None, user_id=None, *, session_factory=None, now=utc_now, image_root=None,
                 retention_days=None):
        self.session_factory = session_factory or async_sessionmaker(
            bind=db.bind, class_=AsyncSession, expire_on_commit=False)
        self.user_id = user_id.strip() if user_id else None
        self.clock = now
        self.retention_days = retention_days or self.DEFAULT_RETENTION_DAYS
        self.image_root = Path(image_root) if image_root else Path(__file__).resolve().parents[2] / "storage" / "check" / "images"

    async def _authenticate(self, *, manage=False, execute=False, public=False):
        user = (await self.db.execute(select(
            User.USERID, User.USERNAME, User.USERGRANT, User.CHECKGRANT).where(
            User.USERID == self.user_id))).first()
        if user is None:
            raise BusinessException(1001, "当前用户不存在，请重新登录", status_code=401)
        self.username = (user.USERNAME or user.USERID).strip()
        # CHECKGRANT 是可空整数列：0 不可访问，1 只读，2 可执行，3 可维护。
        # 只有 USERGRANT='admin' 才额外拥有处理他人证据图片的能力，与梯度无关。
        self.is_admin = (user.USERGRANT or "").strip() == "admin"
        grant = 3 if self.is_admin else int(user.CHECKGRANT or 0)
        self.can_view = grant >= 1
        self.can_execute = grant >= 2
        self.can_manage = grant >= 3
        if not public and not self.can_view:
            fail(403, "PERMISSION_DENIED", "没有开班点检访问权限，请联系管理员调整 ICT_ADDUSER.CHECKGRANT")
        if execute and not self.can_execute:
            fail(403, "PERMISSION_DENIED", "没有点检执行权限")
        if manage and not self.can_manage:
            fail(403, "PERMISSION_DENIED", "没有点检维护权限")

    async def _get(self, model, identifier):
        obj = await self.db.get(model, identifier)
        if obj is None:
            fail(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return obj

    async def _rows(self, statement):
        return (await self.db.execute(statement)).scalars().all()

    @staticmethod
    def _revision(obj, expected):
        if obj.revision != expected:
            fail(409, "REVISION_CONFLICT", "资源已被其他人修改，请刷新", current_revision=obj.revision)

    @staticmethod
    def _page(items, query):
        start = (query.page_number - 1) * query.page_size
        return {"total": len(items), "items": items[start:start + query.page_size]}

    def _generation(self):
        checked = self.state.generation_checked_through
        expected = latest_generation_at(self.now)
        delayed = (checked is None or checked < expected - timedelta(hours=12)
                   or checked < expected and (self.now - expected).total_seconds() > 120)
        return {"generation_checked_through": api_time(checked), "generation_delayed": delayed}

    @operation(public=True)
    async def access(self):
        return {"can_view": self.can_view, "can_execute": self.can_execute, "can_manage": self.can_manage}

    @staticmethod
    def _device_dto(obj):
        data = obj.model_dump()
        data.update(created_at=api_time(obj.created_at), updated_at=api_time(obj.updated_at))
        return data

    async def _device_event(self, obj):
        self.db.add(CheckDeviceEvent(device_id=obj.id, revision=obj.revision,
                                    effective_at=effective_after(self.now), snapshot_json=encode(self._device_dto(obj))))
        await self.db.flush()

    @operation()
    async def list_devices(self, query):
        rows = await self._rows(select(CheckDevice).order_by(CheckDevice.code))
        items = [self._device_dto(obj) for obj in rows if
                 (not query.keyword or query.keyword.casefold() in (obj.code + " " + obj.name).casefold()) and
                 all(getattr(query, key) is None or getattr(obj, key) == getattr(query, key)
                     for key in ("section", "line", "status"))]
        return self._page(items, query)

    @operation()
    async def get_device(self, device_id):
        return self._device_dto(await self._get(CheckDevice, device_id))

    @operation(write=True, manage=True)
    async def create_devices(self, payload: DeviceBatch):
        codes = [item.code for item in payload.items]
        if (await self.db.execute(select(CheckDevice.id).where(CheckDevice.code.in_(codes)))).first():
            fail(409, "DEVICE_CODE_EXISTS", "设备编号已存在（含已停用设备）")
        items = []
        for item in payload.items:
            obj = CheckDevice(id=new_id("dev"), **item.model_dump(), revision=1,
                              created_by=self.user_id, created_at=self.now, updated_at=self.now)
            self.db.add(obj)
            await self.db.flush()
            await self._device_event(obj)
            items.append(self._device_dto(obj))
        return {"created_count": len(items), "items": items}

    @operation(write=True, manage=True)
    async def patch_device(self, device_id, payload: DevicePatch):
        obj = await self._get(CheckDevice, device_id)
        self._revision(obj, payload.expected_revision)
        for key, value in payload.model_dump(exclude_unset=True, exclude={"expected_revision"}).items():
            setattr(obj, key, value)
        obj.revision += 1
        obj.updated_at = self.now
        self.db.add(obj)
        await self.db.flush()
        await self._device_event(obj)
        return self._device_dto(obj)

    async def _steps_dto(self, steps):
        result = []
        for order, step in enumerate(steps, 1):
            item = dict(step, step_order=order)
            item["standard_images"] = [self._image_dto(await self._get(CheckImage, image_id))
                                       for image_id in item["standard_image_ids"]]
            result.append(item)
        return result

    async def _template_dto(self, obj):
        if self.can_manage:
            content = json.loads(obj.draft_json)
        else:
            if obj.latest_version_id is None or obj.archived:
                fail(404, "RESOURCE_NOT_FOUND", "模板尚未发布或已归档")
            version = await self._get(CheckTemplateVersion, obj.latest_version_id)
            content = json.loads(version.content_json)
        result = {"id": obj.id, "revision": obj.revision, "archived": obj.archived,
                  "latest_version_id": obj.latest_version_id,
                  "latest_version_number": obj.latest_version_number or None,
                  "name": content["name"], "description": content["description"],
                  "created_by": obj.created_by, "created_at": api_time(obj.created_at),
                  "updated_at": api_time(obj.updated_at)}
        if self.can_manage:
            result["draft"] = dict(content, steps=await self._steps_dto(content["steps"]))
        return result

    async def _version_dto(self, obj, *, detail=True):
        content = json.loads(obj.content_json)
        if detail:
            content["steps"] = await self._steps_dto(content["steps"])
        else:
            content.pop("steps")
        return dict(content, id=obj.id, template_id=obj.template_id, version_number=obj.version_number,
                    published_by=obj.published_by, published_at=api_time(obj.published_at))

    @operation()
    async def list_templates(self, query):
        rows = await self._rows(select(CheckTemplate).order_by(CheckTemplate.updated_at.desc(), CheckTemplate.id))
        items = []
        for obj in rows:
            if not self.can_manage and (obj.archived or not obj.latest_version_id):
                continue
            if query.archived is not None and obj.archived != query.archived:
                continue
            content = json.loads(obj.draft_json) if self.can_manage else json.loads(
                (await self._get(CheckTemplateVersion, obj.latest_version_id)).content_json)
            if query.keyword and query.keyword.casefold() not in content["name"].casefold():
                continue
            items.append(obj)
        page = self._page(items, query)
        page["items"] = [await self._template_dto(obj) for obj in page["items"]]
        return page

    @operation(write=True, manage=True)
    async def create_template(self, payload: TemplateCreate):
        obj = CheckTemplate(id=new_id("tpl"), draft_json=encode(dict(payload.model_dump(), steps=[])),
                            created_by=self.user_id, created_at=self.now, updated_at=self.now)
        self.db.add(obj)
        await self.db.flush()
        return await self._template_dto(obj)

    @operation()
    async def get_template(self, template_id):
        return await self._template_dto(await self._get(CheckTemplate, template_id))

    @staticmethod
    def _editable(obj):
        if obj.archived:
            fail(409, "INVALID_STATE", "归档模板不可编辑或发布")

    async def _reference(self, image_ids, kind, owner_id, **scope):
        # At most 200 * 7 bind values per flush, even for a multi-VALUES insert;
        # never depend on the SQL Server driver's 2100-parameter splitting.
        for index, image_id in enumerate(set(image_ids), 1):
            self.db.add(CheckImageReference(image_id=image_id, owner_kind=kind, owner_id=owner_id, **scope))
            if index % 200 == 0:
                await self.db.flush()
        await self.db.flush()

    async def _usable_image(self, image_id, purpose, scope_id, *, uploader=False):
        obj = await self._get(CheckImage, image_id)
        referenced = (await self.db.execute(select(CheckImageReference.image_id).where(
            CheckImageReference.image_id == image_id))).first() is not None
        if obj.state != "ready" or (not referenced and self.now >= obj.expires_at):
            fail(404, "RESOURCE_NOT_FOUND", "图片已删除或过期，请重新上传")
        if obj.purpose != purpose or (obj.template_id if purpose == "standard" else obj.task_id) != scope_id:
            fail(400, "IMAGE_SCOPE_MISMATCH", "图片用途或所属资源不匹配")
        if uploader and obj.uploaded_by != self.user_id:
            fail(403, "PERMISSION_DENIED", "只能提交本人上传的现场图")
        if not (self.image_root / obj.storage_name).is_file():
            fail(404, "RESOURCE_NOT_FOUND", "图片文件不存在，请重新上传")
        return obj

    @operation(write=True, manage=True)
    async def save_draft(self, template_id, payload: DraftInput):
        obj = await self._get(CheckTemplate, template_id)
        self._revision(obj, payload.expected_revision)
        self._editable(obj)
        content = payload.model_dump(exclude={"expected_revision"})
        image_ids = [identifier for step in content["steps"] for identifier in step["standard_image_ids"]]
        for image_id in set(image_ids):
            await self._usable_image(image_id, "standard", template_id)
        await self.db.execute(delete(CheckImageReference).where(
            CheckImageReference.owner_kind == "draft", CheckImageReference.owner_id == template_id))
        await self._reference(image_ids, "draft", template_id, template_id=template_id)
        obj.draft_json = encode(content)
        obj.revision += 1
        obj.updated_at = self.now
        self.db.add(obj)
        await self.db.flush()
        return await self._template_dto(obj)

    @operation(write=True, manage=True)
    async def patch_template(self, template_id, payload: TemplatePatch):
        obj = await self._get(CheckTemplate, template_id)
        self._revision(obj, payload.expected_revision)
        if payload.archived and (await self.db.execute(select(CheckPlan.id).where(
                CheckPlan.template_id == template_id, CheckPlan.status == "active"))).first():
            fail(409, "INVALID_STATE", "模板被启用计划使用，不能归档")
        obj.archived = payload.archived
        obj.revision += 1
        obj.updated_at = self.now
        self.db.add(obj)
        await self.db.flush()
        return await self._template_dto(obj)

    @operation()
    async def list_versions(self, template_id, query):
        obj = await self._get(CheckTemplate, template_id)
        if not self.can_manage and not obj.latest_version_id:
            fail(404, "RESOURCE_NOT_FOUND", "模板尚未发布")
        rows = await self._rows(select(CheckTemplateVersion).where(CheckTemplateVersion.template_id == template_id)
                                .order_by(CheckTemplateVersion.version_number.desc()))
        page = self._page(rows, query)
        page["items"] = [await self._version_dto(obj, detail=False) for obj in page["items"]]
        return page

    @operation()
    async def get_version(self, template_id, version_id):
        obj = await self._get(CheckTemplateVersion, version_id)
        if obj.template_id != template_id:
            fail(404, "RESOURCE_NOT_FOUND", "版本不属于指定模板")
        return await self._version_dto(obj)

    @operation(write=True, manage=True)
    async def publish_version(self, template_id, payload: RevisionInput):
        obj = await self._get(CheckTemplate, template_id)
        self._revision(obj, payload.expected_revision)
        self._editable(obj)
        content = json.loads(obj.draft_json)
        if not content["steps"] or any(not all(step[key] for key in (
                "name", "sop", "acceptance_criteria", "standard_image_ids")) for step in content["steps"]):
            fail(400, "INCOMPLETE_STEPS", "发布需要至少一步且每步名称、SOP、标准和标准图完整")
        image_ids = [identifier for step in content["steps"] for identifier in step["standard_image_ids"]]
        for image_id in set(image_ids):
            await self._usable_image(image_id, "standard", template_id)
        version = CheckTemplateVersion(id=new_id("ver"), template_id=template_id,
                                       version_number=obj.latest_version_number + 1,
                                       content_json=encode(content), published_by=self.user_id, published_at=self.now)
        self.db.add(version)
        await self.db.flush()
        await self._reference(image_ids, "version", version.id, version_id=version.id, template_id=template_id)
        obj.latest_version_id = version.id
        obj.latest_version_number = version.version_number
        obj.revision += 1
        obj.updated_at = self.now
        self.db.add(obj)
        await self.db.flush()
        return dict(await self._version_dto(version), template_revision=obj.revision)

    async def _devices(self, identifiers):
        rows = await self._rows(select(CheckDevice).where(CheckDevice.id.in_(identifiers)))
        if len(rows) != len(identifiers):
            fail(404, "RESOURCE_NOT_FOUND", "关联设备不存在")
        return rows

    async def _plan_dto(self, obj, *, detail=True):
        data = json.loads(obj.config_json)
        data["schedule"] = ScheduleInput.model_validate(data["schedule"]).model_dump()
        devices = await self._devices(data["device_ids"])
        data.update(id=obj.id, revision=obj.revision, effective_at=api_time(obj.effective_at),
                    created_by=obj.created_by, created_at=api_time(obj.created_at), updated_at=api_time(obj.updated_at),
                    device_count=len(devices), active_device_count=sum(item.status == "active" for item in devices))
        if not detail:
            data.pop("device_ids")
        return data

    async def _validate_plan(self, config, plan_id=None):
        devices = await self._devices(config["device_ids"])
        template = await self._get(CheckTemplate, config["template_id"])
        version = await self._get(CheckTemplateVersion, config["template_version_id"])
        if version.template_id != template.id:
            fail(404, "RESOURCE_NOT_FOUND", "版本不属于指定模板")
        if config["status"] == "active":
            if template.archived or not any(item.status == "active" for item in devices):
                fail(409, "INVALID_STATE", "启用计划需要未归档模板和至少一台启用设备")
            others = await self._rows(select(CheckPlan).where(CheckPlan.status == "active", CheckPlan.template_id == template.id))
            for other in others:
                other_config = json.loads(other.config_json)
                if other.id != plan_id and set(config["device_ids"]) & set(other_config["device_ids"]) and date_ranges_overlap(
                        config["schedule"], other_config["schedule"]):
                    fail(409, "PLAN_CONFLICT", "同设备和模板在有效日期范围内已有启用计划")

    async def _plan_event(self, obj):
        self.db.add(CheckPlanEvent(plan_id=obj.id, revision=obj.revision,
                                  effective_at=obj.effective_at, config_json=obj.config_json))
        await self.db.flush()

    @operation()
    async def list_plans(self, query):
        rows = await self._rows(select(CheckPlan).order_by(CheckPlan.updated_at.desc(), CheckPlan.id))
        items = []
        for obj in rows:
            config = json.loads(obj.config_json)
            if query.keyword and query.keyword.casefold() not in config["name"].casefold():
                continue
            if query.status and obj.status != query.status or query.template_id and obj.template_id != query.template_id:
                continue
            if query.device_id and query.device_id not in config["device_ids"]:
                continue
            items.append(obj)
        page = self._page(items, query)
        page["items"] = [await self._plan_dto(obj, detail=False) for obj in page["items"]]
        return page

    @operation(write=True, manage=True)
    async def create_plan(self, payload: PlanCreate):
        config = payload.model_dump()
        await self._validate_plan(config)
        obj = CheckPlan(id=new_id("plan"), template_id=payload.template_id,
                        template_version_id=payload.template_version_id, status="paused",
                        config_json=encode(config), created_by=self.user_id,
                        effective_at=effective_after(self.now), created_at=self.now, updated_at=self.now)
        self.db.add(obj)
        await self.db.flush()
        await self._plan_event(obj)
        return await self._plan_dto(obj)

    @operation()
    async def get_plan(self, plan_id):
        return await self._plan_dto(await self._get(CheckPlan, plan_id))

    @operation(write=True, manage=True)
    async def patch_plan(self, plan_id, payload: PlanPatch):
        obj = await self._get(CheckPlan, plan_id)
        self._revision(obj, payload.expected_revision)
        config = json.loads(obj.config_json)
        config.update(payload.model_dump(exclude_unset=True, exclude={"expected_revision"}))
        # Full validation also catches duplicate IDs introduced by a PATCH.
        config = PlanConfig.model_validate(config).model_dump()
        await self._validate_plan(config, obj.id)
        obj.config_json = encode(config)
        obj.template_id = config["template_id"]
        obj.template_version_id = config["template_version_id"]
        obj.status = config["status"]
        obj.revision += 1
        obj.effective_at = effective_after(self.now)
        obj.updated_at = self.now
        self.db.add(obj)
        await self.db.flush()
        await self._plan_event(obj)
        return await self._plan_dto(obj)

    @operation(manage=True)
    async def preview(self, payload: PreviewInput):
        devices = await self._devices(payload.device_ids)
        count = sum(item.status == "active" for item in devices)
        items = [dict(window, opens_at=api_time(window["opens_at"]), due_at=api_time(window["due_at"]), device_count=count)
                 for window in expand(payload.schedule, date.fromisoformat(payload.from_date), date.fromisoformat(payload.to_date))]
        return {"timezone": "Asia/Shanghai", "active_device_count": count,
                "expected_task_count": len(items) * count, "items": items}

    def _date_range(self, query):
        today = local_date(self.now).isoformat()
        return date.fromisoformat(query.date_from or query.date_to or today), date.fromisoformat(query.date_to or query.date_from or today)

    async def _filtered_tasks(self, query):
        first, last = self._date_range(query)
        statement = select(CheckTask).where(CheckTask.business_date >= first, CheckTask.business_date <= last)
        for key in ("plan_id", "device_id", "template_id"):
            if getattr(query, key) is not None:
                statement = statement.where(getattr(CheckTask, key) == getattr(query, key))
        rows = await self._rows(statement.order_by(CheckTask.due_at, CheckTask.id))
        return [obj for obj in rows if all(getattr(query, key) is None or
                json.loads(obj.snapshot_json).get(key) == getattr(query, key) for key in ("section", "line"))]

    async def _task_dto(self, obj, *, detail=True):
        data = json.loads(obj.snapshot_json)
        data.pop("task_id", None)
        if detail:
            data["steps"] = await self._steps_dto(data["steps"])
        else:
            data.pop("steps")
            data.pop("device_location")
        data.update(id=obj.id, revision=obj.revision, status=obj.status,
                    is_overdue=obj.status == "pending" and self.now > obj.due_at,
                    completed_at=api_time(obj.completed_at), is_late=obj.is_late, record_id=obj.record_id,
                    cancelled_by=obj.cancelled_by, cancelled_at=api_time(obj.cancelled_at), cancel_reason=obj.cancel_reason)
        return data

    @operation()
    async def list_tasks(self, query):
        rows = [obj for obj in await self._filtered_tasks(query)
                if (query.status is None or obj.status == query.status) and
                (not query.overdue_only or obj.status == "pending" and self.now > obj.due_at)]
        page = self._page(rows, query)
        page["items"] = [await self._task_dto(obj, detail=False) for obj in page["items"]]
        return dict(page, **self._generation())

    @operation()
    async def get_task(self, task_id):
        return dict(await self._task_dto(await self._get(CheckTask, task_id)), **self._generation())

    @staticmethod
    def _pending(task):
        if task.status == "completed":
            fail(409, "TASK_ALREADY_COMPLETED", "任务已完成", existing_record_id=task.record_id)
        if task.status == "cancelled":
            fail(409, "TASK_CANCELLED", "任务已取消")
        if task.status != "pending":
            fail(409, "INVALID_STATE", "任务不可提交")

    @operation(write=True, manage=True)
    async def cancel_task(self, task_id, payload: TaskCancel):
        obj = await self._get(CheckTask, task_id)
        self._revision(obj, payload.expected_revision)
        self._pending(obj)
        obj.status = "cancelled"
        obj.revision += 1
        obj.cancelled_by, obj.cancelled_at, obj.cancel_reason = self.user_id, self.now, payload.reason
        self.db.add(obj)
        await self.db.flush()
        return dict(await self._task_dto(obj), **self._generation())

    @operation()
    async def statistics(self, query):
        tasks = await self._filtered_tasks(query)
        values = {f"{key}_count": 0 for key in ("expected", "pending", "overdue", "completed", "late", "pass", "fail", "undetermined", "cancelled")}
        completed_ids = [obj.id for obj in tasks if obj.status == "completed"]
        # Avoid SQL Server's 2100 parameter limit.
        records = []
        for start in range(0, len(completed_ids), 1000):
            records += await self._rows(select(CheckRecord).where(CheckRecord.task_id.in_(completed_ids[start:start + 1000])))
        for record in records:
            values[f"{record.overall_result}_count"] += 1
        for task in tasks:
            values[f"{task.status}_count"] += 1
            values["overdue_count"] += int(task.status == "pending" and self.now > task.due_at)
            values["late_count"] += int(task.status == "completed" and bool(task.is_late))
        values["expected_count"] = values["pending_count"] + values["completed_count"]
        values["completion_rate"] = values["completed_count"] / values["expected_count"] if values["expected_count"] else None
        return dict(values, **self._generation())

    @staticmethod
    def _submission_response(record):
        return {"task_id": record.task_id, "record_id": record.id, "task_status": "completed",
                "submitted_at": api_time(record.submitted_at), "is_late": record.is_late,
                "overall_result": record.overall_result}

    @operation(write=True, execute=True)
    async def submit(self, task_id, payload: SubmissionInput):
        normalized = payload.model_dump()
        # Step order is not execution content; photo array order remains meaningful.
        normalized["results"].sort(key=lambda item: item["step_id"])
        payload_hash = hashlib.sha256(encode(normalized).encode("utf-8")).hexdigest()
        existing = (await self.db.execute(select(CheckRecord).where(
            CheckRecord.submitted_by == self.user_id, CheckRecord.client_request_id == payload.client_request_id))).scalar_one_or_none()
        if existing:
            if existing.task_id != task_id or existing.payload_hash != payload_hash:
                fail(409, "IDEMPOTENCY_CONFLICT", "请求 ID 已用于其他任务或内容", existing_record_id=existing.id)
            return self._submission_response(existing)
        task = await self._get(CheckTask, task_id)
        self._pending(task)
        snapshot = json.loads(task.snapshot_json)
        steps = snapshot["steps"]
        results_by_id = {item.step_id: item for item in payload.results}
        if len(results_by_id) != len(payload.results) or set(results_by_id) != {step["step_id"] for step in steps}:
            fail(400, "INCOMPLETE_STEPS", "结果必须恰好覆盖全部步骤，不能缺步或重复")
        images = [image_id for item in payload.results for image_id in item.image_ids]
        if len(set(images)) != len(images):
            fail(400, "IMAGE_SCOPE_MISMATCH", "现场图不能在多个步骤重复使用")
        results = []
        for step in steps:
            item = results_by_id[step["step_id"]]
            if len(item.image_ids) < step["min_photo_count"]:
                fail(400, "INCOMPLETE_STEPS", "现场照片不足", field_errors=[{
                    "field": f"results[{len(results)}].image_ids", "message": "未达到步骤最低照片数量"}])
            for image_id in item.image_ids:
                await self._usable_image(image_id, "evidence", task_id, uploader=True)
            results.append(item.model_dump())
        overall = "fail" if any(item.result == "fail" for item in payload.results) else (
            "undetermined" if any(item.result == "undetermined" for item in payload.results) else "pass")
        # Use successful acceptance time, not time spent waiting for the mutex or
        # validating photos. It remains server-controlled and inside this transaction.
        self.now = as_utc(self.clock())
        record = CheckRecord(id=new_id("rec"), task_id=task_id, submitted_by=self.user_id,
                             submitted_by_name=self.username, client_request_id=payload.client_request_id,
                             payload_hash=payload_hash, source=payload.source, overall_result=overall,
                             is_late=self.now > task.due_at, submitted_at=self.now,
                             snapshot_json=task.snapshot_json, results_json=encode(results))
        self.db.add(record)
        await self.db.flush()
        await self._reference(images, "record", record.id, record_id=record.id, task_id=task_id)
        task.status, task.completed_at, task.record_id, task.is_late = "completed", self.now, record.id, record.is_late
        task.revision += 1
        self.db.add(task)
        await self.db.flush()
        if overall == "fail":
            from app.services.notification_service import notify_check_ng
            record_id, submitted_at = record.id, api_time(record.submitted_at)
            self._post_commit.append(lambda: notify_check_ng(
                self.session_factory, task_id=task_id, record_id=record_id,
                submitted_by=self.user_id, submitted_name=self.username,
                submitted_at=submitted_at))
        return self._submission_response(record)

    async def _record_dto(self, obj, *, detail=True):
        snapshot = json.loads(obj.snapshot_json)
        keys = ("task_id", "plan_id", "plan_name", "device_id", "device_code", "device_name", "section", "line",
                "template_id", "template_version_id", "template_name", "business_date", "slot_id", "slot_name", "due_at")
        data = {key: snapshot[key] for key in keys}
        data.update(id=obj.id, submitted_by=obj.submitted_by, submitted_by_name=obj.submitted_by_name,
                    submitted_at=api_time(obj.submitted_at), source=obj.source, is_late=obj.is_late, overall_result=obj.overall_result)
        if detail:
            snapshot["steps"] = await self._steps_dto(snapshot["steps"])
            results = json.loads(obj.results_json)
            for item in results:
                item["images"] = [self._image_dto(await self._get(CheckImage, identifier)) for identifier in item["image_ids"]]
            data.update(client_request_id=obj.client_request_id, task_snapshot=snapshot, results=results)
        return data

    @operation()
    async def list_records(self, query):
        tasks = await self._filtered_tasks(query)
        task_ids = {obj.id for obj in tasks}
        rows = []
        identifiers = sorted(task_ids)
        for start in range(0, len(identifiers), 1000):
            rows += await self._rows(select(CheckRecord).where(CheckRecord.task_id.in_(identifiers[start:start + 1000])))
        rows = [obj for obj in rows if all(getattr(query, key) is None or getattr(obj, key) == getattr(query, key)
                                         for key in ("submitted_by", "overall_result", "is_late"))]
        rows.sort(key=lambda obj: obj.id)
        rows.sort(key=lambda obj: obj.submitted_at, reverse=True)
        page = self._page(rows, query)
        page["items"] = [await self._record_dto(obj, detail=False) for obj in page["items"]]
        return page

    @operation()
    async def get_record(self, record_id):
        return await self._record_dto(await self._get(CheckRecord, record_id))

    @staticmethod
    def _image_dto(obj):
        return {"id": obj.id, "purpose": obj.purpose, "template_id": obj.template_id, "task_id": obj.task_id,
                "filename": obj.filename, "content_type": obj.content_type, "size_bytes": obj.size_bytes,
                "width": obj.width, "height": obj.height, "content_path": f"/api/v1/check/images/{obj.id}/content",
                "uploaded_by": obj.uploaded_by, "uploaded_at": api_time(obj.uploaded_at), "expires_at": api_time(obj.expires_at)}

    async def _upload_scope(self, payload):
        if payload.purpose == "standard":
            if not self.can_manage:
                fail(403, "PERMISSION_DENIED", "标准图上传需要维护权限")
            self._editable(await self._get(CheckTemplate, payload.template_id))
        else:
            if not self.can_execute:
                fail(403, "PERMISSION_DENIED", "证据图上传需要点检执行权限")
            self._pending(await self._get(CheckTask, payload.task_id))

    @operation()
    async def _check_upload(self, payload):
        await self._upload_scope(payload)

    @operation(write=True)
    async def _register_image(self, payload, prepared):
        await self._upload_scope(payload)  # Recheck after upload/decode, inside the mutex.
        obj = CheckImage(id=prepared["id"], purpose=payload.purpose, template_id=payload.template_id,
                         task_id=payload.task_id, uploaded_by=self.user_id, uploaded_at=self.now,
                         expires_at=self.now + timedelta(days=self.retention_days), **{k: v for k, v in prepared.items() if k != "id"})
        self.db.add(obj)
        await self.db.flush()
        return self._image_dto(obj)

    async def upload_image(self, payload: ImageUploadInput, upload):
        from app.services.check_images import receive_image, unlink_file
        prepared = None
        try:
            await self._check_upload(payload)
            prepared = await receive_image(upload, self.image_root)
            return await self._register_image(payload, prepared)
        except BaseException as exc:
            if prepared:
                # A connection failure while COMMIT returns can be ambiguous. Do not
                # unlink an entity that may have committed; only confirmed absence
                # is safe. Orphans are private and swept by the worker after retention.
                try:
                    if not await self._registered_image_exists(prepared["id"]):
                        await unlink_file(self.image_root / prepared["storage_name"])
                except BaseException:
                    logger.warning("Check upload cleanup deferred")
            if isinstance(exc, OSError):
                fail(503, "SERVICE_UNAVAILABLE", "图片存储暂不可用，请稍后重试")
            raise
        finally:
            await upload.close()

    @operation()
    async def _registered_image_exists(self, image_id):
        return await self.db.get(CheckImage, image_id) is not None

    @operation()
    async def image_content(self, image_id):
        obj = await self._get(CheckImage, image_id)
        refs = await self._rows(select(CheckImageReference).where(CheckImageReference.image_id == image_id))
        if obj.state != "ready" or (not refs and self.now >= obj.expires_at):
            fail(404, "RESOURCE_NOT_FOUND", "图片不存在或已过期")
        public = any(ref.owner_kind in ("version", "task", "record") for ref in refs)
        allowed = public or (self.can_manage if obj.purpose == "standard" else self.is_admin or obj.uploaded_by == self.user_id)
        if not allowed:
            fail(403, "PERMISSION_DENIED", "无权查看未发布/未提交的图片")
        path = self.image_root / obj.storage_name
        if not path.is_file():
            fail(404, "RESOURCE_NOT_FOUND", "图片文件不存在")
        return path, obj.content_type

    @operation(write=True)
    async def _mark_image_deleted(self, image_id):
        obj = await self._get(CheckImage, image_id)
        if obj.state != "ready":
            fail(404, "RESOURCE_NOT_FOUND", "图片已删除")
        if (not self.is_admin and obj.uploaded_by != self.user_id) or (obj.purpose == "standard" and not self.can_manage):
            fail(403, "PERMISSION_DENIED", "无权删除此图片")
        if (await self.db.execute(select(CheckImageReference.image_id).where(CheckImageReference.image_id == image_id))).first():
            fail(409, "IMAGE_IN_USE", "图片正在被草稿、版本、任务或记录引用")
        obj.state = "deleting"
        self.db.add(obj)
        await self.db.flush()
        return obj.storage_name

    async def delete_image(self, image_id):
        from app.services.check_images import unlink_file
        name = await self._mark_image_deleted(image_id)  # Committed before unlink.
        await unlink_file(self.image_root / name)
        return None

    @operation(write=True, system=True)
    async def generate(self):
        """Replay history, oldest legal opening wins, then advance watermark atomically.

        With a watermark, windows at that same second are revisited: writes ordered
        later in that second can establish a new legal opening. Existing task keys
        are never changed. For each plan all candidates are collected before any
        insert, so delayed generation cannot choose a later revision accidentally.
        """
        lower = self.state.generation_checked_through
        if lower and lower > self.now:
            fail(503, "SERVICE_UNAVAILABLE", "服务器时钟早于任务生成水位，请检查时钟")
        events = await self._rows(select(CheckPlanEvent).order_by(CheckPlanEvent.plan_id, CheckPlanEvent.effective_at, CheckPlanEvent.revision))
        device_events = await self._rows(select(CheckDeviceEvent).order_by(CheckDeviceEvent.device_id, CheckDeviceEvent.effective_at, CheckDeviceEvent.revision))
        by_plan, by_device = defaultdict(list), defaultdict(list)
        for event in events:
            by_plan[event.plan_id].append(event)
        for event in device_events:
            by_device[event.device_id].append(event)
        count = 0
        # (section, business_date, slot_id) → 开班待办摘要；同一班次跨计划合并
        digest = {}
        for plan_id, history in by_plan.items():
            candidates = {}
            # Read keys only, never every historical SOP/photo snapshot each tick.
            # Include the watermark's entire business day to catch earlier openings
            # of a slot whose later revision moves it to a time after the watermark.
            key_query = select(CheckTask.device_id, CheckTask.business_date, CheckTask.slot_id).where(
                CheckTask.plan_id == plan_id, CheckTask.business_date <= local_date(self.now))
            if lower:
                key_query = key_query.where(CheckTask.business_date >= local_date(lower))
            existing = {(row.device_id, row.business_date.isoformat(), row.slot_id)
                        for row in (await self.db.execute(key_query)).all()}
            for index, event in enumerate(history):
                until = history[index + 1].effective_at if index + 1 < len(history) else None
                if event.effective_at > self.now or until is not None and until <= event.effective_at:
                    continue  # Same-second higher revision is the effective state.
                config = json.loads(event.config_json)
                if config["status"] != "active":
                    continue
                if lower and until is not None and until < lower:
                    continue
                first = local_date(max(event.effective_at, lower) if lower else event.effective_at)
                last = local_date(min(self.now, until) if until else self.now)
                schedule = ScheduleInput.model_validate(config["schedule"])
                for window in expand(schedule, first, last):
                    opens = window["opens_at"]
                    if opens < event.effective_at or opens > self.now or until is not None and opens >= until or lower and opens < lower:
                        continue
                    for device_id in config["device_ids"]:
                        key = (device_id, window["business_date"], window["slot_id"])
                        if key in existing or key in candidates and candidates[key][0]["opens_at"] <= opens:
                            continue
                        device_state = None
                        for device_event in by_device[device_id]:
                            if device_event.effective_at > opens:
                                break
                            device_state = json.loads(device_event.snapshot_json)
                        if device_state is not None and device_state["status"] == "active":
                            candidates[key] = (window, event, config, device_state)
            for key, (window, event, config, device) in sorted(candidates.items(), key=lambda pair: (pair[1][0]["opens_at"], pair[0])):
                version = await self._get(CheckTemplateVersion, config["template_version_id"])
                content = json.loads(version.content_json)
                task_id = new_id("task")
                snapshot = dict(task_id=task_id, plan_id=plan_id, plan_revision=event.revision, plan_name=config["name"],
                                device_id=device["id"], device_code=device["code"], device_name=device["name"],
                                device_location=device["location"], section=device["section"], line=device["line"],
                                template_id=version.template_id, template_version_id=version.id, template_name=content["name"],
                                **window, steps=content["steps"])
                snapshot.update(opens_at=api_time(window["opens_at"]), due_at=api_time(window["due_at"]))
                task = CheckTask(id=task_id, plan_id=plan_id, device_id=device["id"], template_id=version.template_id,
                                 template_version_id=version.id, business_date=date.fromisoformat(window["business_date"]),
                                 slot_id=window["slot_id"], opens_at=window["opens_at"], due_at=window["due_at"], snapshot_json=encode(snapshot))
                self.db.add(task)
                await self.db.flush()
                await self._reference([identifier for step in content["steps"] for identifier in step["standard_image_ids"]],
                                      "task", task_id, task_id=task_id, version_id=version.id, template_id=version.template_id)
                count += 1
                key = (device.get("section"), window["business_date"], window["slot_id"])
                entry = digest.get(key)
                if entry is None:
                    entry = digest[key] = {
                        "section": device.get("section"),
                        "business_date": window["business_date"],
                        "slot_id": window["slot_id"],
                        "slot_name": window["slot_name"],
                        "due_at": api_time(window["due_at"]),
                        "devices": [],
                    }
                entry["devices"].append(device["name"])
        self.state.generation_checked_through = self.now
        self.db.add(self.state)
        await self.db.flush()
        groups = sorted(digest.values(), key=lambda item: (
            (item["section"] or ""), item["business_date"], item["slot_id"]))
        return {"created_count": count, "new_tasks": groups, **self._generation()}

    @operation(write=True, system=True)
    async def _expire_images(self):
        rows = await self._rows(select(CheckImage).where(CheckImage.expires_at <= self.now, CheckImage.state == "ready"))
        for obj in rows:
            if not (await self.db.execute(select(CheckImageReference.image_id).where(CheckImageReference.image_id == obj.id))).first():
                obj.state = "deleting"
                self.db.add(obj)
        await self.db.flush()
        return [obj.storage_name for obj in await self._rows(select(CheckImage).where(CheckImage.state == "deleting"))]

    @operation(system=True)
    async def _stored_names(self):
        return set((await self.db.execute(select(CheckImage.storage_name))).scalars().all())

    async def cleanup_images(self):
        from app.services.check_images import unlink_file, cleanup_orphans
        for name in await self._expire_images():
            await unlink_file(self.image_root / name)
        await cleanup_orphans(self.image_root, await self._stored_names(), as_utc(self.clock()), self.retention_days)
