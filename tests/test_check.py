"""Offline Check contract tests. Never import app.main/config/auth/database.

aiosqlite is not required: a deliberately small async-shaped synchronous SQLite
adapter exercises the service's real SQL statements/transactions. Threaded tests
use separate connections and SQLite's database write lock, not a process mutex.
Production AsyncSession/SQL Server integration still requires deployment testing.
"""
import asyncio
import copy
import importlib.util
import io
import json
import sys
import types
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlmodel import SQLModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.models.check_db import (  # noqa: E402
    CheckState, CheckTask, CheckRecord, CheckImage, CheckImageReference,
    CheckPlanEvent, CheckDeviceEvent, CheckDevice,
)
from app.models.user_db import User  # noqa: E402
from app.schemas import check as dto  # noqa: E402
from app.schemas.exception import BusinessException  # noqa: E402
from app.services.check_service import CheckService  # noqa: E402
from app.services.check_schedule import expand, as_utc  # noqa: E402
from app.services.check_worker import run_worker  # noqa: E402


def uid():
    return str(uuid4())


def clock(value):
    return as_utc(datetime.fromisoformat(value))


def schedule(start="2026-09-23", *, time="08:00", due="09:00", offset=0, interval=1, slot_id=None):
    return {"mode": "shift" if interval == 1 else "day_interval", "timezone": "Asia/Shanghai",
            "start_date": start, "end_date": None, "interval_days": interval,
            "slots": [{"slot_id": slot_id or uid(), "name": "早班", "start_time": time,
                       "due_time": due, "due_day_offset": offset}]}


def png_bytes():
    stream = io.BytesIO()
    Image.new("RGB", (12, 8), "blue").save(stream, format="PNG")
    return stream.getvalue()


def upload(data=None, filename="photo.png"):
    return UploadFile(file=io.BytesIO(png_bytes() if data is None else data), filename=filename)


class OfflineSession:
    def __init__(self, engine):
        self.sync = Session(engine, expire_on_commit=False)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.sync.close()

    @asynccontextmanager
    async def begin(self):
        with self.sync.begin():
            yield self

    async def execute(self, statement):
        return self.sync.execute(statement)

    async def get(self, model, identifier):
        return self.sync.get(model, identifier)

    def add(self, obj):
        self.sync.add(obj)

    async def flush(self):
        self.sync.flush()


class Harness:
    def __init__(self, root):
        self.root = root / "images"
        self.now = clock("2026-09-22T07:00:00+08:00")
        self.engine = create_engine("sqlite:///" + str(root / "check.sqlite"), connect_args={"timeout": 30, "check_same_thread": False})

        @event.listens_for(self.engine, "connect")
        def foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        tables = [table for table in SQLModel.metadata.sorted_tables if table.name.startswith("Check_") or table.name == "ICT_ADDUSER"]
        SQLModel.metadata.create_all(self.engine, tables=tables)
        with Session(self.engine) as session:
            session.add_all([
                User(USERID="admin", USERNAME="管理员   ", USERPASS="test", USERGRANT="admin     ", USERSECTION="TEST"),
                User(USERID="alice", USERNAME="执行甲", USERPASS="test", USERGRANT="user", USERSECTION="TEST", CHECKGRANT=2),
                User(USERID="bob", USERNAME="执行乙", USERPASS="test", USERGRANT="user", USERSECTION="TEST", CHECKGRANT=2),
                User(USERID="carol", USERNAME="只读丙", USERPASS="test", USERGRANT="user", USERSECTION="TEST", CHECKGRANT=1),
                User(USERID="dave", USERNAME="无权丁", USERPASS="test", USERGRANT="user", USERSECTION="TEST", CHECKGRANT=0),
                CheckState(id=1, revision=0),
            ])
            session.commit()

    def service(self, user="admin"):
        return CheckService(user_id=user, session_factory=lambda: OfflineSession(self.engine), now=lambda: self.now, image_root=self.root)

    def at(self, value):
        self.now = clock(value)

    def rows(self, model):
        with Session(self.engine) as session:
            return session.execute(select(model)).scalars().all()

    async def setup_plan(self, *, count=1, min_photos=1, schedule_data=None):
        service = self.service()
        devices = (await service.create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code=f"A{n + 1}", name=f"设备{n + 1}", section="SMT", line="L01", location="一楼") for n in range(count)])))["items"]
        template = await service.create_template(dto.TemplateCreate(name="开班模板", description="描述"))
        image = await service.upload_image(dto.ImageUploadInput(purpose="standard", template_id=template["id"]), upload())
        step = {"step_id": uid(), "name": "外观", "sop": "观察外观", "acceptance_criteria": "无破损",
                "standard_image_ids": [image["id"]], "min_photo_count": min_photos}
        draft = await service.save_draft(template["id"], dto.DraftInput(expected_revision=1, name="开班模板", description="描述", steps=[step]))
        version = await service.publish_version(template["id"], dto.RevisionInput(expected_revision=draft["revision"]))
        plan = await service.create_plan(dto.PlanCreate(name="早班计划", template_id=template["id"], template_version_id=version["id"], device_ids=[obj["id"] for obj in devices], schedule=schedule_data or schedule()))
        plan = await service.patch_plan(plan["id"], dto.PlanPatch(expected_revision=1, status="active"))
        return {"devices": devices, "template": template, "image": image, "step": step, "version": version, "plan": plan}

    async def task(self, setup=None, *, at="2026-09-23T08:00:00+08:00"):
        setup = setup or await self.setup_plan()
        self.at(at)
        await self.service().generate()
        tasks = await self.service("alice").list_tasks(dto.TaskQuery())
        return setup, tasks["items"][0]

    async def submission(self, task, step, user="alice", result="pass"):
        image = await self.service(user).upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), upload())
        payload = dto.SubmissionInput(client_request_id=uid(), source="android", results=[dto.StepResult(
            step_id=step["step_id"], result=result, note="原因" if result != "pass" else None,
            image_ids=[image["id"]], captured_at="2026-09-23T08:01:00+08:00")])
        return payload, image


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.engine.dispose()


@asynccontextmanager
async def raises_error(status, key=None):
    with pytest.raises(BusinessException) as caught:
        yield
    assert caught.value.status_code == status
    if key:
        assert caught.value.data["error_key"] == key


@pytest.mark.asyncio
async def test_full_happy_path_and_statistics(h):
    setup, task = await h.task(await h.setup_plan(count=3))
    alice = h.service("alice")
    assert (await alice.access())["can_manage"] is False
    detail = await alice.get_task(task["id"])
    assert detail["revision"] == 1 and detail["generation_delayed"] is False
    assert detail["steps"][0]["step_order"] == 1
    assert detail["steps"][0]["standard_images"][0] == setup["image"]
    assert "steps" not in task
    assert "draft" not in await alice.get_template(setup["template"]["id"])
    payload, image = await h.submission(task, setup["step"])
    async with raises_error(403, "PERMISSION_DENIED"):
        await h.service("bob").image_content(image["id"])
    h.at("2026-09-23T09:00:00+08:00")  # Exactly due is on time.
    result = await alice.submit(task["id"], payload)
    assert result["is_late"] is False and result["overall_result"] == "pass"
    assert await alice.submit(task["id"], payload) == result
    assert (await alice.get_task(task["id"]))["revision"] == 2
    record = await h.service("bob").get_record(result["record_id"])
    assert record["results"][0]["images"] == [image]
    assert record["task_snapshot"]["steps"][0]["standard_images"] == [setup["image"]]
    assert "generation_delayed" not in record["task_snapshot"]
    assert "revision" not in record["task_snapshot"]
    assert record["submitted_by_name"] == "执行甲"
    await h.service("bob").image_content(image["id"])
    async with raises_error(409, "IMAGE_IN_USE"):
        await alice.delete_image(image["id"])
    tasks = (await alice.list_tasks(dto.TaskQuery()))["items"]
    remaining = [obj for obj in tasks if obj["id"] != task["id"]]
    h.at("2026-09-23T09:00:01+08:00")
    late_payload, _ = await h.submission(remaining[0], setup["step"], result="undetermined")
    await alice.submit(remaining[0]["id"], late_payload)
    await h.service().cancel_task(remaining[1]["id"], dto.TaskCancel(expected_revision=1, status="cancelled", reason="停线"))
    stats = await alice.statistics(dto.DateResourceQuery())
    assert {key: stats[key] for key in ("expected_count", "completed_count", "cancelled_count", "late_count", "pass_count", "undetermined_count")} == {
        "expected_count": 2, "completed_count": 2, "cancelled_count": 1, "late_count": 1, "pass_count": 1, "undetermined_count": 1}
    assert stats["completion_rate"] == 1
    page = await alice.list_records(dto.RecordQuery(page_size=1))
    assert page["total"] == 2 and len(page["items"]) == 1 and "results" not in page["items"][0]
    assert (await alice.statistics(dto.DateResourceQuery(date_from="2026-09-24")))["completion_rate"] is None


@pytest.mark.asyncio
async def test_check_grant_gradient_is_reloaded_per_request(h):
    setup, task = await h.task(await h.setup_plan(count=2))
    payload, _ = await h.submission(task, setup["step"])
    alice, carol, dave = h.service("alice"), h.service("carol"), h.service("dave")
    assert await carol.access() == {"can_view": True, "can_execute": False, "can_manage": False}
    assert await dave.access() == {"can_view": False, "can_execute": False, "can_manage": False}
    assert (await alice.access())["can_execute"] is True
    async with raises_error(403, "PERMISSION_DENIED"):
        await dave.list_tasks(dto.TaskQuery())
    async with raises_error(403):
        await dave.get_task(task["id"])
    assert (await carol.list_tasks(dto.TaskQuery()))["total"] == 2
    async with raises_error(403):
        await carol.submit(task["id"], payload)
    async with raises_error(403):
        await carol.upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), upload())
    async with raises_error(403):
        await alice.create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code="Z9", name="机器")]))
    assert (await alice.submit(task["id"], payload))["task_status"] == "completed"
    with Session(h.engine) as session:
        session.execute(update(User).where(User.USERID == "alice").values(CHECKGRANT=3))
        session.commit()
    assert (await alice.access())["can_manage"] is True  # No cached grant.
    await alice.create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code="Z9", name="机器")]))
    async with raises_error(401):
        await h.service("missing").access()
    with Session(h.engine) as session:
        session.execute(update(User).where(User.USERID == "admin").values(USERGRANT="user"))
        session.commit()
    async with raises_error(403):
        await h.service().create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code="Z8", name="机器2")]))


@pytest.mark.asyncio
async def test_device_atomic_revision_and_filters(h):
    admin = h.service()
    data = await admin.create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code=" ab.1 ", name=" 机器 ")]))
    device = data["items"][0]
    assert device["code"] == "AB.1" and device["name"] == "机器"
    async with raises_error(409, "DEVICE_CODE_EXISTS"):
        await admin.create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code="new", name="新设备"), dto.DeviceInput(code="ab.1", name="重复")]))
    assert len(h.rows(CheckDevice)) == 1
    await admin.patch_device(device["id"], dto.DevicePatch(expected_revision=1, status="inactive", location="车间"))
    async with raises_error(409, "REVISION_CONFLICT"):
        await admin.patch_device(device["id"], dto.DevicePatch(expected_revision=1, name="覆盖"))
    changed = await admin.patch_device(device["id"], dto.DevicePatch(expected_revision=2, location=None))
    assert changed["location"] is None and changed["status"] == "inactive"
    assert (await admin.list_devices(dto.DeviceQuery(keyword="ab", status="inactive")))["total"] == 1
    assert len(h.rows(CheckDeviceEvent)) == 3


@pytest.mark.asyncio
async def test_template_visibility_publish_freeze_archive(h):
    admin, alice = h.service(), h.service("alice")
    empty = await admin.create_template(dto.TemplateCreate(name="草稿"))
    async with raises_error(404):
        await alice.get_template(empty["id"])
    assert (await alice.list_templates(dto.TemplateQuery()))["total"] == 0
    async with raises_error(400, "INCOMPLETE_STEPS"):
        await admin.publish_version(empty["id"], dto.RevisionInput(expected_revision=1))
    setup = await h.setup_plan()
    template_id = setup["template"]["id"]
    async with raises_error(409, "INVALID_STATE"):
        await admin.patch_template(template_id, dto.TemplatePatch(expected_revision=3, archived=True))
    saved = await admin.save_draft(template_id, dto.DraftInput(expected_revision=3, name="新版名称", description=None, steps=[]))
    assert saved["revision"] == 4
    old = await alice.get_version(template_id, setup["version"]["id"])
    assert old["name"] == "开班模板" and old["steps"]
    async with raises_error(404):
        await admin.get_version(empty["id"], old["id"])
    versions = await alice.list_versions(template_id, dto.PageQuery())
    assert versions["total"] == 1 and "steps" not in versions["items"][0]
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=2, status="paused"))
    await admin.patch_template(template_id, dto.TemplatePatch(expected_revision=4, archived=True))
    async with raises_error(409):
        await admin.save_draft(template_id, dto.DraftInput(expected_revision=5, name="不能编辑", description=None, steps=[]))
    assert await alice.get_version(template_id, old["id"])
    assert (await admin.patch_template(template_id, dto.TemplatePatch(expected_revision=5, archived=False)))["revision"] == 6


def test_pure_schedule_cross_midnight_interval_and_overlap():
    data = schedule(time="22:00", due="01:00", offset=1, interval=2)
    windows = list(expand(dto.ScheduleInput.model_validate(data), date(2026, 9, 24), date(2026, 9, 29)))
    assert [item["business_date"] for item in windows] == ["2026-09-25", "2026-09-27", "2026-09-29"]
    assert windows[0]["due_at"] == clock("2026-09-26T01:00:00+08:00")
    assert windows[0]["opens_at"] == clock("2026-09-25T22:00:00+08:00")
    overlap = schedule(time="22:00", due="01:00", offset=1)
    overlap["slots"].append(dict(slot_id=uid(), name="凌晨", start_time="00:30", due_time="02:00", due_day_offset=0))
    with pytest.raises(ValidationError):
        dto.ScheduleInput.model_validate(overlap)
    overlap["slots"][1]["start_time"] = "01:00"
    dto.ScheduleInput.model_validate(overlap)  # Touching windows allowed.
    one_day = copy.deepcopy(overlap)
    one_day["slots"][1]["start_time"] = "00:30"
    one_day["end_date"] = one_day["start_date"]
    dto.ScheduleInput.model_validate(one_day)  # No adjacent effective day exists.


@pytest.mark.parametrize("model,payload", [
    (dto.DeviceInput, {"code": "a", "name": " "}),
    (dto.DeviceInput, {"code": "a", "name": "x", "employee_id": "forged"}),
    (dto.DevicePatch, {"expected_revision": "1", "status": "active"}),
    (dto.DevicePatch, {"expected_revision": 1, "name": None}),
    (dto.DeviceBatch, {"items": [{"code": "a", "name": "a"}, {"code": "A", "name": "b"}]}),
    (dto.TemplatePatch, {"expected_revision": 1, "archived": "false"}),
    (dto.StepInput, {"step_id": uid(), "name": "", "sop": "", "acceptance_criteria": "", "step_order": 1}),
    (dto.TaskQuery, {"date_from": "2026-01-01", "date_to": "2027-01-02"}),
    (dto.TaskQuery, {"overdue_only": True, "status": "completed"}),
    (dto.DateResourceQuery, {"status": "pending"}),
    (dto.PageQuery, {"page_size": 501}),
    (dto.ImageUploadInput, {"purpose": "standard", "template_id": "x", "task_id": "y"}),
    (dto.PlanPatch, {"expected_revision": 1, "schedule": None}),
])
def test_strict_validation(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)


@pytest.mark.asyncio
async def test_preview_plan_conflicts_and_no_read_writes(h):
    setup = await h.setup_plan()
    service = h.service()
    before = h.rows(CheckState)[0].revision
    request = dto.PreviewInput(schedule=setup["plan"]["schedule"], device_ids=[obj["id"] for obj in setup["devices"]], from_date="2026-09-23", to_date="2026-09-25")
    preview = await service.preview(request)
    assert preview["expected_task_count"] == 3
    assert len(h.rows(CheckTask)) == 0
    assert h.rows(CheckState)[0].revision == before
    plan2 = await service.create_plan(dto.PlanCreate(name="重复", template_id=setup["template"]["id"], template_version_id=setup["version"]["id"], device_ids=setup["plan"]["device_ids"], schedule=schedule(time="20:00", due="21:00")))
    async with raises_error(409, "PLAN_CONFLICT"):
        await service.patch_plan(plan2["id"], dto.PlanPatch(expected_revision=1, status="active"))
    assert (await service.get_plan(plan2["id"]))["revision"] == 1
    assert (await service.list_plans(dto.PlanQuery(device_id=setup["devices"][0]["id"], status="active")))["total"] == 1
    assert "device_ids" not in (await service.list_plans(dto.PlanQuery()))["items"][0]
    h.at("2026-09-23T09:05:00+08:00")
    empty = await service.list_tasks(dto.TaskQuery())
    assert empty["total"] == 0 and empty["generation_delayed"] is True
    assert len(h.rows(CheckTask)) == 0  # No GET-driven lazy generation.


@pytest.mark.asyncio
async def test_delayed_generation_earliest_legal_snapshot_and_history(h):
    setup = await h.setup_plan()
    admin = h.service()
    h.at("2026-09-23T08:30:00+08:00")
    changed = copy.deepcopy(setup["plan"]["schedule"])
    changed["slots"][0].update(start_time="09:00", due_time="10:00")
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=2, schedule=changed, name="推迟后计划"))
    await admin.patch_device(setup["devices"][0]["id"], dto.DevicePatch(expected_revision=1, name="后来设备名称"))
    h.at("2026-09-23T09:30:00+08:00")
    assert (await admin.generate())["created_count"] == 1
    task = (await admin.list_tasks(dto.TaskQuery()))["items"][0]
    assert task["opens_at"] == "2026-09-23T08:00:00+08:00" and task["plan_revision"] == 2
    assert task["plan_name"] == "早班计划" and task["device_name"] == "设备1"
    assert (await admin.generate())["created_count"] == 0
    h.at("2026-09-24T08:00:00+08:00")
    await admin.patch_device(setup["devices"][0]["id"], dto.DevicePatch(expected_revision=2, status="inactive"))
    h.at("2026-09-25T08:00:00+08:00")
    await admin.patch_device(setup["devices"][0]["id"], dto.DevicePatch(expected_revision=3, status="active"))
    h.at("2026-09-25T10:00:00+08:00")
    assert (await admin.generate())["created_count"] == 1
    h.at("2026-09-26T08:00:00+08:00")
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=3, status="paused"))
    h.at("2026-09-27T09:30:00+08:00")
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=4, status="active"))
    h.at("2026-09-28T09:30:00+08:00")
    assert (await admin.generate())["created_count"] == 1
    tasks = await admin.list_tasks(dto.TaskQuery(date_from="2026-09-23", date_to="2026-09-28"))
    assert [item["business_date"] for item in tasks["items"]] == ["2026-09-23", "2026-09-25", "2026-09-28"]
    assert len(h.rows(CheckPlanEvent)) == 5
    assert len(h.rows(CheckDeviceEvent)) == 4


@pytest.mark.asyncio
async def test_same_second_revisions_and_interval_backfill(h):
    setup = await h.setup_plan(schedule_data=schedule(time="22:00", due="01:00", offset=1, interval=2))
    admin = h.service()
    h.at("2026-09-23T21:00:00+08:00")
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=2, status="paused"))
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=3, status="active"))
    h.at("2026-09-28T02:00:00+08:00")
    assert (await admin.generate())["created_count"] == 3
    tasks = await admin.list_tasks(dto.TaskQuery(date_from="2026-09-23", date_to="2026-09-28"))
    assert [item["business_date"] for item in tasks["items"]] == ["2026-09-23", "2026-09-25", "2026-09-27"]
    assert all(item["plan_revision"] == 4 for item in tasks["items"])
    assert tasks["items"][0]["due_at"] == "2026-09-24T01:00:00+08:00"


@pytest.mark.asyncio
@pytest.mark.parametrize("generate_first", [False, True])
async def test_opening_second_plan_edit_independent_of_generation_order(h, generate_first):
    setup = await h.setup_plan()
    admin = h.service()
    h.at("2026-09-23T08:00:00+08:00")
    if generate_first:
        await admin.generate()
    # Production storage remains whole seconds even when the injected clock has
    # fractions. Both histories must keep the old 08:00 opening, not take 09:00.
    h.now = h.now.replace(microsecond=900000)
    changed = copy.deepcopy(setup["plan"]["schedule"])
    changed["slots"][0].update(start_time="09:00", due_time="10:00")
    patched = await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=2, schedule=changed))
    assert patched["effective_at"] == "2026-09-23T08:00:01+08:00"
    assert patched["updated_at"] == "2026-09-23T08:00:00+08:00"
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=3, name="同秒最终修订"))
    revisions = sorted(h.rows(CheckPlanEvent), key=lambda row: row.revision)
    assert revisions[-1].effective_at == revisions[-2].effective_at == clock("2026-09-23T08:00:01+08:00")
    h.at("2026-09-23T09:30:00+08:00")
    await admin.generate()
    tasks = (await admin.list_tasks(dto.TaskQuery()))["items"]
    assert len(tasks) == 1
    assert {key: tasks[0][key] for key in ("opens_at", "plan_revision", "plan_name")} == {
        "opens_at": "2026-09-23T08:00:00+08:00", "plan_revision": 2, "plan_name": "早班计划"}
    h.at("2026-09-24T09:00:00+08:00")
    await admin.generate()
    next_task = (await admin.list_tasks(dto.TaskQuery()))["items"][0]
    assert next_task["plan_revision"] == 4 and next_task["plan_name"] == "同秒最终修订"
    assert next_task["opens_at"] == "2026-09-24T09:00:00+08:00"


@pytest.mark.asyncio
@pytest.mark.parametrize("generate_first", [False, True])
async def test_opening_second_device_changes_independent_of_generation_order(h, generate_first):
    setup = await h.setup_plan()
    admin = h.service()
    old_device = setup["devices"][0]
    h.at("2026-09-23T08:00:00+08:00")
    if generate_first:
        await admin.generate()
    await admin.patch_device(old_device["id"], dto.DevicePatch(expected_revision=1, status="inactive"))
    new_device = (await admin.create_devices(dto.DeviceBatch(items=[dto.DeviceInput(code="NEW", name="新设备")])))["items"][0]
    await admin.patch_device(new_device["id"], dto.DevicePatch(expected_revision=1, name="新设备最终修订"))
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(
        expected_revision=2, device_ids=[old_device["id"], new_device["id"]]))
    changed_events = [row for row in h.rows(CheckDeviceEvent) if row.device_id == new_device["id"] or row.revision == 2]
    assert all(row.effective_at == clock("2026-09-23T08:00:01+08:00") for row in changed_events)
    assert new_device["created_at"] == new_device["updated_at"] == "2026-09-23T08:00:00+08:00"
    h.at("2026-09-23T08:00:01+08:00")
    await admin.generate()
    tasks = (await admin.list_tasks(dto.TaskQuery()))["items"]
    assert len(tasks) == 1 and tasks[0]["device_id"] == old_device["id"]
    assert tasks[0]["device_name"] == "设备1" and tasks[0]["plan_revision"] == 2
    h.at("2026-09-24T08:00:00+08:00")
    await admin.generate()
    tasks = (await admin.list_tasks(dto.TaskQuery()))["items"]
    assert len(tasks) == 1 and tasks[0]["device_id"] == new_device["id"]
    assert tasks[0]["device_name"] == "新设备最终修订" and tasks[0]["plan_revision"] == 3


@pytest.mark.asyncio
async def test_plan_created_at_opening_cannot_backdate_that_window(h):
    h.at("2026-09-23T08:00:00+08:00")
    setup = await h.setup_plan()
    assert setup["plan"]["effective_at"] == "2026-09-23T08:00:01+08:00"
    assert setup["plan"]["created_at"] == setup["plan"]["updated_at"] == "2026-09-23T08:00:00+08:00"
    events = h.rows(CheckPlanEvent)
    assert len(events) == 2 and all(row.effective_at == h.now + timedelta(seconds=1) for row in events)
    assert (await h.service().generate())["created_count"] == 0
    h.at("2026-09-23T08:00:01+08:00")
    assert (await h.service().generate())["created_count"] == 0
    h.at("2026-09-24T08:00:00+08:00")
    assert (await h.service().generate())["created_count"] == 1


@pytest.mark.asyncio
async def test_task_idempotency_scope_and_cancel(h):
    setup, task = await h.task(await h.setup_plan(count=2))
    alice = h.service("alice")
    payload, _ = await h.submission(task, setup["step"])
    first = await alice.submit(task["id"], payload)
    changed = payload.model_copy(deep=True)
    changed.results[0].note = "不同内容"
    async with raises_error(409, "IDEMPOTENCY_CONFLICT"):
        await alice.submit(task["id"], changed)
    other = [obj for obj in (await alice.list_tasks(dto.TaskQuery()))["items"] if obj["id"] != task["id"]][0]
    async with raises_error(409, "IDEMPOTENCY_CONFLICT"):
        await alice.submit(other["id"], payload)
    changed.client_request_id = uid()
    async with raises_error(409, "TASK_ALREADY_COMPLETED"):
        await alice.submit(task["id"], changed)
    async with raises_error(409, "REVISION_CONFLICT"):
        await h.service().cancel_task(task["id"], dto.TaskCancel(expected_revision=1, status="cancelled", reason="取消"))
    async with raises_error(409, "TASK_ALREADY_COMPLETED"):
        await h.service().cancel_task(task["id"], dto.TaskCancel(expected_revision=2, status="cancelled", reason="取消"))
    other_payload, _ = await h.submission(other, setup["step"])
    await h.service().cancel_task(other["id"], dto.TaskCancel(expected_revision=1, status="cancelled", reason="取消"))
    async with raises_error(409, "TASK_CANCELLED"):
        await alice.submit(other["id"], other_payload)
    assert len(h.rows(CheckRecord)) == 1
    assert await alice.submit(task["id"], payload) == first


async def in_thread(factory):
    return await asyncio.to_thread(lambda: asyncio.run(factory()))


@pytest.mark.asyncio
async def test_database_serialized_same_key_replay_and_different_payload(h):
    setup, task = await h.task()
    payload, _ = await h.submission(task, setup["step"])
    replies = await asyncio.gather(*[in_thread(lambda: h.service("alice").submit(task["id"], payload)) for _ in range(4)])
    assert all(reply == replies[0] for reply in replies)
    assert len(h.rows(CheckRecord)) == 1
    assert (await h.service().get_task(task["id"]))["revision"] == 2
    changed = payload.model_copy(deep=True)
    changed.source = "web"
    replies = await asyncio.gather(in_thread(lambda: h.service("alice").submit(task["id"], payload)), in_thread(lambda: h.service("alice").submit(task["id"], changed)), return_exceptions=True)
    assert replies[0]["record_id"] and isinstance(replies[1], BusinessException)
    assert replies[1].data["error_key"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.asyncio
async def test_cancel_and_submission_database_race(h):
    setup, task = await h.task()
    payload, _ = await h.submission(task, setup["step"])
    replies = await asyncio.gather(
        in_thread(lambda: h.service("alice").submit(task["id"], payload)),
        in_thread(lambda: h.service().cancel_task(task["id"], dto.TaskCancel(expected_revision=1, status="cancelled", reason="取消"))),
        return_exceptions=True)
    assert sum(isinstance(reply, dict) for reply in replies) == 1
    failure = next(reply for reply in replies if isinstance(reply, BusinessException))
    assert failure.status_code == 409
    final = await h.service().get_task(task["id"])
    assert final["revision"] == 2 and final["status"] in ("completed", "cancelled")
    assert len(h.rows(CheckRecord)) == int(final["status"] == "completed")


@pytest.mark.asyncio
async def test_multigenerator_unique_keys_and_watermark(h):
    await h.setup_plan(count=2)
    h.at("2026-09-23T08:30:00+08:00")
    replies = await asyncio.gather(*[in_thread(lambda: h.service().generate()) for _ in range(3)])
    assert sorted(reply["created_count"] for reply in replies) == [0, 0, 2]
    assert len(h.rows(CheckTask)) == 2
    assert h.rows(CheckState)[0].generation_checked_through == h.now
    h.at("2026-09-23T08:32:01+08:00")
    assert (await h.service().list_tasks(dto.TaskQuery()))["generation_delayed"] is False
    h.at("2026-09-23T19:02:01+08:00")
    assert (await h.service().list_tasks(dto.TaskQuery()))["generation_delayed"] is True


@pytest.mark.asyncio
async def test_bad_images_scopes_expiry_and_no_partial_files(h, monkeypatch):
    setup, task = await h.task(await h.setup_plan(count=2))
    alice = h.service("alice")
    before = set(h.root.iterdir())
    async with raises_error(400, "VALIDATION_ERROR"):
        await alice.upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), upload(b"not a JPEG", "evil.jpg"))
    async with raises_error(413, "IMAGE_TOO_LARGE"):
        await alice.upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), upload(b"x" * (10 * 1024 * 1024 + 1)))
    assert set(h.root.iterdir()) == before
    async with raises_error(403):
        await alice.upload_image(dto.ImageUploadInput(purpose="standard", template_id=setup["template"]["id"]), upload())
    image = await h.service("bob").upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), upload())
    payload = dto.SubmissionInput(client_request_id=uid(), source="web", results=[dto.StepResult(step_id=setup["step"]["step_id"], result="pass", image_ids=[image["id"]])])
    async with raises_error(403):
        await alice.submit(task["id"], payload)
    payload.results[0].image_ids = [setup["image"]["id"]]
    async with raises_error(400, "IMAGE_SCOPE_MISMATCH"):
        await alice.submit(task["id"], payload)
    others = [obj for obj in (await alice.list_tasks(dto.TaskQuery()))["items"] if obj["id"] != task["id"]]
    cross = await alice.upload_image(dto.ImageUploadInput(purpose="evidence", task_id=others[0]["id"]), upload())
    payload.results[0].image_ids = [cross["id"]]
    async with raises_error(400, "IMAGE_SCOPE_MISMATCH"):
        await alice.submit(task["id"], payload)
    own_payload, own = await h.submission(task, setup["step"])
    h.now += timedelta(days=7)
    async with raises_error(404):
        await alice.submit(task["id"], own_payload)
    await h.service().cleanup_images()
    assert (h.root / (own["id"] + ".png")).exists() is False
    assert (h.root / (setup["image"]["id"] + ".png")).exists() is True
    assert len(h.rows(CheckRecord)) == 0
    assert (await alice.get_task(task["id"]))["status"] == "pending"


@pytest.mark.asyncio
async def test_pixel_limit_checked_before_decode(h, monkeypatch):
    setup = await h.setup_plan()
    from app.services import check_images
    monkeypatch.setattr(check_images, "MAX_PIXELS", 50)
    before = set(h.root.iterdir())
    async with raises_error(413):
        await h.service().upload_image(dto.ImageUploadInput(purpose="standard", template_id=setup["template"]["id"]), upload())
    assert set(h.root.iterdir()) == before


@pytest.mark.asyncio
async def test_image_reference_delete_race_and_delete_first(h):
    admin = h.service()
    template = await admin.create_template(dto.TemplateCreate(name="模板"))
    image = await admin.upload_image(dto.ImageUploadInput(purpose="standard", template_id=template["id"]), upload())
    step = dto.StepInput(step_id=uid(), name="", sop="", acceptance_criteria="", standard_image_ids=[image["id"]])
    payload = dto.DraftInput(expected_revision=1, name="模板", description=None, steps=[step])
    replies = await asyncio.gather(
        in_thread(lambda: h.service().save_draft(template["id"], payload)),
        in_thread(lambda: h.service().delete_image(image["id"])), return_exceptions=True)
    errors = [reply for reply in replies if isinstance(reply, BusinessException)]
    assert len(errors) == 1 and errors[0].status_code in (404, 409)
    row = h.rows(CheckImage)[0]
    refs = h.rows(CheckImageReference)
    assert (row.state == "ready" and len(refs) == 1) or (row.state == "deleting" and not refs)
    fresh = await admin.upload_image(dto.ImageUploadInput(purpose="standard", template_id=template["id"]), upload())
    await admin.delete_image(fresh["id"])
    current = await admin.get_template(template["id"])
    step.standard_image_ids = [fresh["id"]]
    async with raises_error(404):
        await admin.save_draft(template["id"], dto.DraftInput(expected_revision=current["revision"], name="模板", description=None, steps=[step]))


@pytest.mark.asyncio
async def test_upload_race_task_cancel_cleans_final_file(h, monkeypatch):
    setup, task = await h.task()
    from app.services import check_images
    original = check_images.receive_image
    before = set(h.root.iterdir())

    async def cancel_before_registration(upload_file, root):
        prepared = await original(upload_file, root)
        await h.service().cancel_task(task["id"], dto.TaskCancel(expected_revision=1, status="cancelled", reason="停线"))
        return prepared

    monkeypatch.setattr(check_images, "receive_image", cancel_before_registration)
    async with raises_error(409, "TASK_CANCELLED"):
        await h.service("alice").upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), upload())
    assert set(h.root.iterdir()) == before
    assert len(h.rows(CheckImage)) == 1


@pytest.mark.asyncio
async def test_upload_stream_cancellation_removes_temp(h):
    setup, task = await h.task()
    before = set(h.root.iterdir())

    class CancelUpload:
        filename = "photo.png"
        closed = False
        count = 0

        async def read(self, _):
            self.count += 1
            if self.count == 1:
                return b"partial bytes"
            raise asyncio.CancelledError()

        async def close(self):
            self.closed = True

    file = CancelUpload()
    with pytest.raises(asyncio.CancelledError):
        await h.service("alice").upload_image(dto.ImageUploadInput(purpose="evidence", task_id=task["id"]), file)
    assert file.closed and set(h.root.iterdir()) == before


@pytest.mark.asyncio
async def test_missing_state_service_unavailable_does_not_touch_caller(h):
    # Caller has an unrelated uncommitted ORM change. A separate read session must
    # never roll it back, including on missing Check state / SQL failures.
    with Session(h.engine) as session:
        state = session.get(CheckState, 1)
        session.delete(state)
        session.commit()
    with Session(h.engine) as caller:
        user = caller.get(User, "alice")
        user.USERNAME = "尚未提交"
        async with raises_error(503, "SERVICE_UNAVAILABLE"):
            await h.service("alice").access()
        assert user in caller.dirty and user.USERNAME == "尚未提交"
    async with raises_error(503, "SERVICE_UNAVAILABLE"):
        await h.service().generate()


@pytest.mark.asyncio
async def test_generator_failure_rolls_back_tasks_and_watermark(h, monkeypatch):
    await h.setup_plan(count=2)
    h.at("2026-09-23T08:30:00+08:00")
    original = CheckService._reference
    count = 0

    async def broken(self, *args, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            raise RuntimeError("simulated failure during scan")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(CheckService, "_reference", broken)
    with pytest.raises(RuntimeError):
        await h.service().generate()
    assert not h.rows(CheckTask)
    assert h.rows(CheckState)[0].generation_checked_through is None


def shift_schedule():
    data = schedule(time="07:00", due="08:00")
    data.update(end_date="2026-09-25", excluded_dates=["2026-09-24"])
    data["slots"][0]["name"] = "白班"
    data["slots"].append(dict(slot_id=uid(), name="夜班", start_time="19:00", due_time="20:00", due_day_offset=0))
    return data


@pytest.mark.parametrize("value,latest,following", [
    ("2026-09-23T06:59:59+08:00", "2026-09-22T19:00:00+08:00", "2026-09-23T07:00:00+08:00"),
    ("2026-09-23T07:00:00+08:00", "2026-09-23T07:00:00+08:00", "2026-09-23T19:00:00+08:00"),
    ("2026-09-23T18:59:59+08:00", "2026-09-23T07:00:00+08:00", "2026-09-23T19:00:00+08:00"),
    ("2026-09-23T19:00:00+08:00", "2026-09-23T19:00:00+08:00", "2026-09-24T07:00:00+08:00"),
    ("2026-12-31T23:59:59+08:00", "2026-12-31T19:00:00+08:00", "2027-01-01T07:00:00+08:00"),
])
def test_shift_generation_boundaries(value, latest, following):
    from app.services.check_schedule import latest_generation_at, next_generation_at
    assert latest_generation_at(clock(value)) == clock(latest)
    assert next_generation_at(clock(value)) == clock(following)
    assert next_generation_at(datetime.fromisoformat(value)) == clock(following)


@pytest.mark.parametrize("excluded", [
    ["2026-09-24", "2026-09-24"], ["2026-09-22"], ["2026-09-26"], ["2026-02-30"], ["2026/09/24"], None,
])
def test_excluded_date_validation(excluded):
    data = shift_schedule()
    data["excluded_dates"] = excluded
    with pytest.raises(ValidationError):
        dto.ScheduleInput.model_validate(data)


def test_holidays_preserve_interval_anchor_and_night_business_date():
    data = schedule(time="19:00", due="08:00", offset=1, interval=2)
    data.update(end_date="2026-09-29", excluded_dates=["2026-09-25", "2026-09-24"])
    parsed = dto.ScheduleInput.model_validate(data)
    assert parsed.excluded_dates == ["2026-09-24", "2026-09-25"]
    windows = list(expand(parsed, date(2026, 9, 20), date(2026, 10, 1)))
    assert [row["business_date"] for row in windows] == ["2026-09-23", "2026-09-27", "2026-09-29"]
    assert windows[0]["due_at"] == clock("2026-09-24T08:00:00+08:00")
    assert dto.ScheduleInput.model_validate(schedule()).excluded_dates == []
    data["excluded_dates"] = ["2026-09-23", "2026-09-25", "2026-09-27", "2026-09-29"]
    assert not list(expand(dto.ScheduleInput.model_validate(data), date(2026, 9, 20), date(2026, 10, 1)))


@pytest.mark.asyncio
async def test_shift_preview_generation_early_submission_and_backfill(h):
    setup = await h.setup_plan(schedule_data=shift_schedule(), min_photos=0)
    service = h.service()
    preview = await service.preview(dto.PreviewInput(
        schedule=setup["plan"]["schedule"], device_ids=setup["plan"]["device_ids"],
        from_date="2026-09-22", to_date="2026-09-26"))
    assert preview["expected_task_count"] == 4
    assert [row["business_date"] for row in preview["items"]] == ["2026-09-23", "2026-09-23", "2026-09-25", "2026-09-25"]
    h.at("2026-09-23T06:59:59+08:00")
    assert (await service.generate())["created_count"] == 0
    h.at("2026-09-23T07:00:00+08:00")
    assert (await service.generate())["created_count"] == 1
    task = (await service.list_tasks(dto.TaskQuery()))["items"][0]
    assert task["opens_at"] == "2026-09-23T07:00:00+08:00"
    assert task["due_at"] == "2026-09-23T08:00:00+08:00"
    h.at("2026-09-23T07:45:00+08:00")
    result = await h.service("alice").submit(task["id"], dto.SubmissionInput(
        client_request_id=uid(), source="web", results=[dto.StepResult(
            step_id=setup["step"]["step_id"], result="pass", image_ids=[])]))
    assert result["is_late"] is False
    h.at("2026-09-23T19:00:00+08:00")
    assert (await service.generate())["created_count"] == 1
    h.at("2026-09-24T19:00:00+08:00")
    assert (await service.generate())["created_count"] == 0
    h.at("2026-09-26T10:00:00+08:00")
    assert (await service.generate())["created_count"] == 2
    assert (await service.generate())["created_count"] == 0
    assert len(h.rows(CheckTask)) == 4
    assert all(row.business_date != date(2026, 9, 24) for row in h.rows(CheckTask))


@pytest.mark.asyncio
async def test_holiday_edit_keeps_opened_tasks_and_blocks_future_shift(h):
    data = shift_schedule()
    data["excluded_dates"] = []
    setup = await h.setup_plan(schedule_data=data)
    h.at("2026-09-23T07:00:00+08:00")
    assert (await h.service().generate())["created_count"] == 1
    original = h.rows(CheckTask)[0]
    h.at("2026-09-23T08:00:00+08:00")
    data["excluded_dates"] = ["2026-09-23"]
    await h.service().patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=2, schedule=data))
    h.at("2026-09-23T19:00:00+08:00")
    assert (await h.service().generate())["created_count"] == 0
    assert len(h.rows(CheckTask)) == 1
    unchanged = h.rows(CheckTask)[0]
    assert unchanged.id == original.id and unchanged.snapshot_json == original.snapshot_json
    assert unchanged.status == "pending"


@pytest.mark.asyncio
async def test_shift_generation_delay_only_after_missed_batch(h):
    h.at("2026-09-23T07:00:00+08:00")
    await h.service().generate()
    for value in ["2026-09-23T07:45:00+08:00", "2026-09-23T18:59:59+08:00", "2026-09-23T19:02:00+08:00"]:
        h.at(value)
        assert (await h.service().statistics(dto.DateResourceQuery()))["generation_delayed"] is False
    h.at("2026-09-23T19:02:01+08:00")
    assert (await h.service().statistics(dto.DateResourceQuery()))["generation_delayed"] is True
    await h.service().generate()
    h.at("2026-09-24T06:59:59+08:00")
    assert (await h.service().statistics(dto.DateResourceQuery()))["generation_delayed"] is False


@pytest.mark.asyncio
async def test_generation_delay_does_not_hide_an_older_missed_batch(h):
    h.at("2026-09-22T07:00:00+08:00")
    await h.service().generate()
    for value in ["2026-09-23T06:59:59+08:00", "2026-09-23T07:00:00+08:00", "2026-09-23T07:02:00+08:00"]:
        h.at(value)
        assert (await h.service().statistics(dto.DateResourceQuery()))["generation_delayed"] is True


@pytest.mark.asyncio
async def test_worker_sleeps_until_shift_batches(monkeypatch):
    from app.services.check_worker import _generate_tasks
    current = clock("2026-09-23T06:30:00+08:00")
    generated, sleeps = [], []

    class Service:
        async def generate(self):
            generated.append(current)
            return {"created_count": 0, "generation_checked_through": current.isoformat()}

    async def sleep(seconds):
        nonlocal current
        sleeps.append(seconds)
        if len(sleeps) == 4:
            raise asyncio.CancelledError
        current += timedelta(seconds=seconds)

    monkeypatch.setattr("app.services.check_worker.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await _generate_tasks(Service(), lambda: current)
    assert sleeps == [1800, 43200, 43200, 43200]
    assert generated == [clock(value) for value in [
        "2026-09-23T06:30:00+08:00", "2026-09-23T07:00:00+08:00",
        "2026-09-23T19:00:00+08:00", "2026-09-24T07:00:00+08:00"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("job", ["generate", "cleanup"])
async def test_worker_jobs_retry_then_return_to_schedule(monkeypatch, job):
    from app.services.check_worker import _generate_tasks, _cleanup_images
    current = clock("2026-09-23T07:00:00+08:00")
    calls, sleeps = [], []

    async def run():
        calls.append(current)
        if len(calls) == 1:
            raise RuntimeError("offline failure")
        return {"created_count": 0, "generation_checked_through": current.isoformat()}

    service = types.SimpleNamespace(generate=run, cleanup_images=run)

    async def sleep(seconds):
        nonlocal current
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError
        current += timedelta(seconds=seconds)

    monkeypatch.setattr("app.services.check_worker.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        if job == "generate":
            await _generate_tasks(service, lambda: current)
        else:
            await _cleanup_images(service, 86400)
    assert sleeps == [300, 42900 if job == "generate" else 86400]
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_slow_cleanup_does_not_block_generation_and_shutdown_awaits_both(monkeypatch):
    current = clock("2026-09-23T06:59:50+08:00")
    cleaning, sleeping, proceed, second_batch = [asyncio.Event() for _ in range(4)]
    stopped = set()
    calls = []

    class Service:
        def __init__(self, **kwargs):
            pass

        async def generate(self):
            calls.append(current)
            if len(calls) == 2:
                second_batch.set()
            return {"created_count": 0, "generation_checked_through": current.isoformat()}

        async def cleanup_images(self):
            cleaning.set()
            try:
                await asyncio.Future()
            finally:
                stopped.add("cleanup")

    async def sleep(seconds):
        nonlocal current
        sleeping.set()
        try:
            if len(calls) == 1:
                assert seconds == 10
                await proceed.wait()
                current += timedelta(seconds=seconds)
            else:
                await asyncio.Future()
        finally:
            if len(calls) > 1:
                stopped.add("generation")

    monkeypatch.setattr("app.services.check_worker.asyncio.sleep", sleep)
    worker = asyncio.create_task(run_worker(None, service_factory=Service, now=lambda: current))
    try:
        await asyncio.wait_for(cleaning.wait(), 2)
        await asyncio.wait_for(sleeping.wait(), 2)
        proceed.set()
        await asyncio.wait_for(second_batch.wait(), 2)
        assert calls[-1] == clock("2026-09-23T07:00:00+08:00")
    finally:
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
    assert stopped == {"generation", "cleanup"}


@pytest.mark.asyncio
@pytest.mark.parametrize("job", ["generate", "cleanup"])
async def test_worker_diagnostic_files_include_results_without_sql_secrets(tmp_path, monkeypatch, job):
    from loguru import logger
    from sqlalchemy.exc import OperationalError
    from app.services.check_worker import _generate_tasks, _cleanup_images

    daily, errors = tmp_path / "daily.log", tmp_path / "error.log"
    sink_ids = [logger.add(path, level=level, format="{level} | {name}:{line} | {message}", enqueue=True, diagnose=False)
                for path, level in [(daily, "INFO"), (errors, "ERROR")]]
    current = clock("2026-09-23T07:00:00+08:00")
    calls, sleeps = [], []

    async def run():
        calls.append(current)
        if len(calls) == 1:
            raise OperationalError("SELECT private_sql_marker", {"password": "private_parameter_marker"}, RuntimeError("private_driver_marker"))
        return {"created_count": 2, "generation_checked_through": "2026-09-23T07:05:00+08:00"}

    async def sleep(seconds):
        nonlocal current
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError
        current += timedelta(seconds=seconds)

    monkeypatch.setattr("app.services.check_worker.asyncio.sleep", sleep)
    service = types.SimpleNamespace(generate=run, cleanup_images=run)
    try:
        with pytest.raises(asyncio.CancelledError):
            if job == "generate":
                await _generate_tasks(service, lambda: current)
            else:
                await _cleanup_images(service, 86400)
        await logger.complete()
    finally:
        for sink_id in sink_ids:
            logger.remove(sink_id)
    text, error_text = daily.read_text(encoding="utf-8"), errors.read_text(encoding="utf-8")
    label = "Check generation" if job == "generate" else "Check image cleanup"
    assert f"{label} started" in text and f"{label} finished" in text
    assert f"{label} failed" in error_text
    assert "duration=" in text and "retry_in=300s" in error_text
    assert "error_type=OperationalError" in error_text and "stack=" in error_text
    assert "test_worker_diagnostic_files_include_results_without_sql_secrets" not in error_text
    assert ":run" in error_text
    assert "finished" not in error_text
    assert all(secret not in text for secret in ["private_sql_marker", "private_parameter_marker", "private_driver_marker"])
    if job == "generate":
        assert "created_count=2" in text and "generation_checked_through=2026-09-23T07:05:00+08:00" in text
        assert "next_run_utc=2026-09-23T11:00:00Z" in text
    else:
        assert "next_run_in=86400s" in text
    assert sleeps == [300, 42900 if job == "generate" else 86400]


@pytest.mark.asyncio
async def test_worker_startup_failure_isolated_and_cancel_awaited():
    entered = asyncio.Event()

    class Unavailable:
        def __init__(self, **kwargs):
            pass

        async def generate(self):
            entered.set()
            raise BusinessException(503, "unavailable", status_code=503)

        async def cleanup_images(self):
            pass

    worker = asyncio.create_task(run_worker(None, service_factory=Unavailable))
    await asyncio.wait_for(entered.wait(), 2)
    assert not worker.done()
    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker


@pytest.fixture
def offline_app(h, monkeypatch):
    # Load only the new router. The repository's routers/__init__ eagerly imports
    # network-enabled modules, so production dependency imports are stubbed here.
    fake_db = types.ModuleType("app.dependencies.db")
    fake_auth = types.ModuleType("app.dependencies.auth")
    fake_auth.CurrentUser = type("CurrentUser", (), {})

    def unused():
        raise AssertionError("Production dependency must not execute in offline tests")

    fake_db.get_db = unused
    fake_auth.get_current_user_info = unused
    monkeypatch.setitem(sys.modules, "app.dependencies.db", fake_db)
    monkeypatch.setitem(sys.modules, "app.dependencies.auth", fake_auth)
    spec = importlib.util.spec_from_file_location("offline_check_api", ROOT / "app" / "routers" / "check_api.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = FastAPI()

    @app.exception_handler(BusinessException)
    async def business_error(request, exc):
        return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "message": exc.message, "data": exc.data})

    def injected_service(request: Request):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise HTTPException(status_code=401)
        return h.service(header[7:])

    app.dependency_overrides[module.get_check_service] = injected_service
    app.include_router(module.check_api)
    assert len(module.check_api.routes) == 28
    return app


@pytest.mark.asyncio
async def test_independent_app_all_routes_schema_and_errors(h, offline_app):
    async with AsyncClient(transport=ASGITransport(app=offline_app), base_url="http://offline", headers={"Authorization": "Bearer admin"}) as client:
        prefix = "/api/v1/check"
        assert len([path for path in offline_app.openapi()["paths"] if path.startswith(prefix)]) == 20
        response = await client.get(prefix + "/access", headers={"Authorization": ""})
        assert response.status_code == 401
        assert (await client.get(prefix + "/access?token=admin")).status_code == 400
        response = await client.post(prefix + "/devices", json={"items": [{"code": "x", "name": "x", "employee_id": "forged"}]})
        assert response.status_code == 400 and response.json()["data"]["error_key"] == "VALIDATION_ERROR"
        assert (await client.post(prefix + "/devices", json={"items": [{"code": "x", "name": "x"}]}, headers={"Authorization": "Bearer alice"})).status_code == 403
        assert (await client.get(prefix + "/devices?page_size=501")).status_code == 400
        assert (await client.get(prefix + "/statistics?status=pending")).status_code == 400
        assert (await client.get(prefix + "/tasks?overdue_only=true&status=completed")).status_code == 400
        setup, task = await h.task()
        ids = {"device_id": setup["devices"][0]["id"], "template_id": setup["template"]["id"], "version_id": setup["version"]["id"], "plan_id": setup["plan"]["id"], "task_id": task["id"]}
        for path in ("/access", "/devices", "/devices/{device_id}", "/templates", "/templates/{template_id}", "/templates/{template_id}/versions", "/templates/{template_id}/versions/{version_id}", "/plans", "/plans/{plan_id}", "/tasks", "/tasks/{task_id}", "/statistics", "/records"):
            response = await client.get(prefix + path.format(**ids))
            assert response.status_code == 200, (path, response.text)
        assert (await client.get(prefix + "/devices?page_size=1&status=active")).json()["data"]["total"] == 1
        standard = await client.get(prefix + "/images/" + setup["image"]["id"] + "/content", headers={"Authorization": "Bearer alice"})
        assert standard.status_code == 200 and standard.content == png_bytes()
        assert standard.headers["x-content-type-options"] == "nosniff"
        assert standard.headers["cache-control"] == "private, no-store"
        response = await client.post(prefix + "/images", data={"purpose": "evidence", "task_id": task["id"], "extra": "forged"}, files={"file": ("photo.png", png_bytes(), "image/png")})
        assert response.status_code == 400
        image = await client.post(prefix + "/images", data={"purpose": "evidence", "task_id": task["id"]}, files={"file": ("photo.png", png_bytes(), "image/png")})
        assert image.status_code == 200, image.text
        payload = {"client_request_id": uid(), "source": "web", "results": [{"step_id": setup["step"]["step_id"], "result": "pass", "image_ids": [image.json()["data"]["id"]]}]}
        submit = await client.post(prefix + f"/tasks/{task['id']}/submissions", json=payload)
        assert submit.status_code == 200, submit.text
        record = await client.get(prefix + "/records/" + submit.json()["data"]["record_id"])
        assert record.status_code == 200 and record.json()["data"]["results"][0]["images"]
        assert (await client.delete(prefix + "/images/" + image.json()["data"]["id"])).status_code == 409
        assert (await client.get(prefix + "/tasks?date_from=2026-09-23&overdue_only=false&page_size=1")).status_code == 200


@pytest.mark.asyncio
async def test_all_28_endpoints_successful_http_flow(h, offline_app):
    import re
    calls = set()
    prefix = "/api/v1/check"
    paths = offline_app.openapi()["paths"]
    async with AsyncClient(transport=ASGITransport(app=offline_app), base_url="http://offline", headers={"Authorization": "Bearer admin"}) as client:
        async def request(method, path, **kwargs):
            response = await client.request(method, prefix + path, **kwargs)
            assert response.status_code == 200, (method, path, response.text)
            matched = next(route for route in paths if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", route), prefix + path))
            calls.add((method.lower(), matched))
            return response.json()["data"] if "/content" not in path else response.content

        await request("GET", "/access")
        devices = (await request("POST", "/devices", json={"items": [{"code": "A1", "name": "设备一"}, {"code": "A2", "name": "设备二"}]}))["items"]
        await request("GET", "/devices")
        await request("GET", f"/devices/{devices[0]['id']}")
        await request("PATCH", f"/devices/{devices[0]['id']}", json={"expected_revision": 1, "section": "SMT"})
        template = await request("POST", "/templates", json={"name": "新模板"})
        await request("GET", "/templates")
        await request("GET", f"/templates/{template['id']}")
        image = await request("POST", "/images", data={"purpose": "standard", "template_id": template["id"]}, files={"file": ("standard.png", png_bytes(), "image/png")})
        await request("GET", f"/images/{image['id']}/content")
        step = {"step_id": uid(), "name": "检查", "sop": "SOP", "acceptance_criteria": "完好", "standard_image_ids": [image["id"]]}
        await request("PUT", f"/templates/{template['id']}/draft", json={"expected_revision": 1, "name": "新模板", "description": None, "steps": [step]})
        version = await request("POST", f"/templates/{template['id']}/versions", json={"expected_revision": 2})
        await request("GET", f"/templates/{template['id']}/versions")
        await request("GET", f"/templates/{template['id']}/versions/{version['id']}")
        plan = await request("POST", "/plans", json={"name": "计划", "template_id": template["id"], "template_version_id": version["id"], "device_ids": [device["id"] for device in devices], "schedule": schedule()})
        await request("GET", "/plans")
        await request("GET", f"/plans/{plan['id']}")
        await request("POST", "/schedule-previews", json={"schedule": plan["schedule"], "device_ids": plan["device_ids"], "from_date": "2026-09-23", "to_date": "2026-09-23"})
        await request("PATCH", f"/plans/{plan['id']}", json={"expected_revision": 1, "status": "active"})
        h.at("2026-09-23T08:10:00+08:00")
        await h.service().generate()
        tasks = (await request("GET", "/tasks"))["items"]
        await request("GET", f"/tasks/{tasks[0]['id']}")
        await request("PATCH", f"/tasks/{tasks[1]['id']}", json={"expected_revision": 1, "status": "cancelled", "reason": "停线"})
        evidence = await request("POST", "/images", data={"purpose": "evidence", "task_id": tasks[0]["id"]}, files={"file": ("evidence.png", png_bytes(), "image/png")})
        submission = await request("POST", f"/tasks/{tasks[0]['id']}/submissions", json={"client_request_id": uid(), "source": "web", "results": [{"step_id": step["step_id"], "result": "fail", "note": "破损", "image_ids": [evidence["id"]]}]})
        await request("GET", "/records")
        await request("GET", f"/records/{submission['record_id']}")
        stats = await request("GET", "/statistics")
        assert stats["fail_count"] == 1 and stats["expected_count"] == 1 and stats["cancelled_count"] == 1
        await request("PATCH", f"/plans/{plan['id']}", json={"expected_revision": 2, "status": "paused"})
        await request("PATCH", f"/templates/{template['id']}", json={"expected_revision": 3, "archived": True})
        await request("PATCH", f"/templates/{template['id']}", json={"expected_revision": 4, "archived": False})
        unused_image = await request("POST", "/images", data={"purpose": "standard", "template_id": template["id"]}, files={"file": ("unused.png", png_bytes(), "image/png")})
        await request("DELETE", f"/images/{unused_image['id']}")
    assert len(calls) == 28


@pytest.mark.asyncio
async def test_http_upload_transport_size_limit(h, offline_app):
    setup, task = await h.task()
    before = set(h.root.iterdir())
    async with AsyncClient(transport=ASGITransport(app=offline_app), base_url="http://offline", headers={"Authorization": "Bearer admin"}) as client:
        response = await client.post("/api/v1/check/images", data={"purpose": "evidence", "task_id": task["id"]}, files={"file": ("large.png", b"x" * (11 * 1024 * 1024), "image/png")})
    assert response.status_code == 413, response.text
    assert response.json()["data"]["error_key"] == "IMAGE_TOO_LARGE"
    assert set(h.root.iterdir()) == before


@pytest.mark.asyncio
async def test_incomplete_steps_duplicate_evidence_and_old_task_submission(h):
    setup = await h.setup_plan(min_photos=0)
    admin = h.service()
    # Publish two steps, then explicitly bind the new version before any opening.
    second = dict(setup["step"], step_id=uid(), name="第二步")
    template_id = setup["template"]["id"]
    await admin.save_draft(template_id, dto.DraftInput(expected_revision=3, name="二步模板", description=None, steps=[setup["step"], second]))
    version = await admin.publish_version(template_id, dto.RevisionInput(expected_revision=4))
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=2, template_version_id=version["id"]))
    _, task = await h.task(setup)
    alice = h.service("alice")
    payload, image = await h.submission(task, setup["step"])
    async with raises_error(400, "INCOMPLETE_STEPS"):
        await alice.submit(task["id"], payload)
    payload.results.append(dto.StepResult(step_id=second["step_id"], result="pass", image_ids=[image["id"]]))
    async with raises_error(400, "IMAGE_SCOPE_MISMATCH"):
        await alice.submit(task["id"], payload)
    payload.results[1].image_ids = []
    h.at("2026-09-23T10:00:00+08:00")
    await admin.patch_plan(setup["plan"]["id"], dto.PlanPatch(expected_revision=3, status="paused"))
    await admin.patch_device(setup["devices"][0]["id"], dto.DevicePatch(expected_revision=1, status="inactive"))
    stats = await alice.statistics(dto.DateResourceQuery())
    assert stats["pending_count"] == stats["overdue_count"] == 1
    assert (await alice.list_tasks(dto.TaskQuery(overdue_only=True)))["total"] == 1
    response = await alice.submit(task["id"], payload)
    assert response["is_late"] is True  # Old tasks remain executable after pause/disable.
    payload.results.reverse()
    assert await alice.submit(task["id"], payload) == response
    assert (await alice.list_records(dto.RecordQuery(submitted_by="alice", is_late=True, overall_result="pass")))["total"] == 1


@pytest.mark.asyncio
async def test_unpublished_image_acl_and_committed_delete_retry(h, monkeypatch):
    admin = h.service()
    template = await admin.create_template(dto.TemplateCreate(name="草稿"))
    image = await admin.upload_image(dto.ImageUploadInput(purpose="standard", template_id=template["id"]), upload())
    async with raises_error(403):
        await h.service("alice").image_content(image["id"])
    from app.services import check_images
    original = check_images.unlink_file

    async def deferred(path):
        # This function is called only after the deleting state is committed.
        assert h.rows(CheckImage)[0].state == "deleting"

    monkeypatch.setattr(check_images, "unlink_file", deferred)
    await admin.delete_image(image["id"])
    async with raises_error(404):
        await admin.image_content(image["id"])
    path = h.root / (image["id"] + ".png")
    assert path.exists()
    monkeypatch.setattr(check_images, "unlink_file", original)
    await admin.cleanup_images()
    assert not path.exists()


def test_ddl_types_unique_constraints_and_no_destructive_sql():
    from sqlalchemy.dialects import mssql
    from sqlalchemy.schema import CreateTable
    ddl = (ROOT / "docs" / "sql" / "Check.sql").read_text(encoding="utf-8")
    assert "DROP TABLE" not in ddl.upper()
    assert "UQ_Check_TaskWindow" in ddl and "UQ_Check_Request" in ddl
    assert "IF OBJECT_ID" in ddl and "IF NOT EXISTS" in ddl
    for table in SQLModel.metadata.tables.values():
        if not table.name.startswith("Check_"):
            continue
        assert f"CREATE TABLE dbo.{table.name}" in ddl
        compiled = str(CreateTable(table).compile(dialect=mssql.dialect()))
        for column in table.columns:
            if column.name.endswith("_json"):
                assert "NVARCHAR(max)" in compiled
            if column.name in ("opens_at", "due_at", "effective_at", "uploaded_at", "submitted_at"):
                assert "DATETIME2(0)" in compiled
            if column.name in ("created_by", "uploaded_by", "submitted_by", "granted_by", "cancelled_by", "user_id"):
                assert "CHAR(8)" in str(column.type.compile(dialect=mssql.dialect()))
