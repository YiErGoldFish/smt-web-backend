import asyncio
import json
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlmodel import SQLModel, select

from app.models.check_db import CheckTask
from app.models.message_db import Message
from app.models.user_db import User
from app.services import notification_service


class _Session:
    """把同步 Session 包成 notification_service 需要的最小异步接口。"""

    def __init__(self, engine):
        self.sync = Session(engine, expire_on_commit=False)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.sync.close()

    async def execute(self, statement):
        return self.sync.execute(statement)

    async def get(self, model, identifier):
        return self.sync.get(model, identifier)

    def add(self, obj):
        self.sync.add(obj)

    async def commit(self):
        self.sync.commit()

    async def rollback(self):
        self.sync.rollback()


def _database(tables):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine, tables=tables)
    return engine, lambda: _Session(engine)


def _users(engine):
    with Session(engine) as session:
        session.add_all([
            User(USERID="admin", USERNAME="管理员", USERPASS="x", USERGRANT="admin", USERSECTION="TEST"),
            User(USERID="alice", USERNAME="执行甲", USERPASS="x", USERGRANT="user",
                 USERSECTION="SMT", CHECKGRANT=2, SAMPLEGRANT=1, GLASSGRANT=2,
                 ICTADDGRANT=2, KNOWLEDGEGRANT=2),
            User(USERID="review", USERNAME="审核员", USERPASS="x", USERGRANT="user",
                 USERSECTION="SMT", GLASSGRANT=3, ICTADDGRANT=1, KNOWLEDGEGRANT=1),
            User(USERID="bob", USERNAME="他课成员", USERPASS="x", USERGRANT="user",
                 USERSECTION="PE", KNOWLEDGEGRANT=1),
        ])
        session.commit()


def _messages(engine):
    with Session(engine) as session:
        return session.execute(select(Message)).scalars().all()


def test_check_digest_targets_section_and_dedupes(monkeypatch):
    monkeypatch.setattr(notification_service.settings, "CHECK_NOTIFY_ENABLED", True)
    engine, factory = _database([User.__table__, Message.__table__])
    _users(engine)
    groups = [{
        "section": "SMT", "business_date": "2026-12-08", "slot_id": "s1",
        "slot_name": "早班", "due_at": "2026-12-08T09:00:00+08:00", "devices": ["设备1", "设备2"],
    }]

    assert asyncio.run(notification_service.notify_check_digest(factory, groups)) == 1
    assert asyncio.run(notification_service.notify_check_digest(factory, groups)) == 0
    rows = _messages(engine)
    assert [(row.TARGET_USERID, row.MSG_TYPE, row.REF_ID) for row in rows] == [
        ("alice", "check", "2026-12-08:s1")]


def test_check_ng_notifies_section_and_admins_but_not_submitter(monkeypatch):
    monkeypatch.setattr(notification_service.settings, "CHECK_NOTIFY_ENABLED", True)
    tables = [t for t in SQLModel.metadata.sorted_tables
              if t.name.startswith("Check_") or t.name in ("ICT_ADDUSER", "MESSAGE")]
    engine, factory = _database(tables)
    _users(engine)
    snapshot = {"device_name": "贴片机", "device_code": "A1", "section": "SMT", "line": "L01",
                "business_date": "2026-12-08", "slot_name": "早班", "slot_id": "s1"}
    with Session(engine) as session:
        session.add(CheckTask(
            id="task_1", plan_id="p", device_id="d", template_id="t", template_version_id="v",
            business_date=datetime(2026, 12, 8).date(), slot_id="s1",
            opens_at=datetime(2026, 12, 8, 8), due_at=datetime(2026, 12, 8, 9),
            snapshot_json=json.dumps(snapshot, ensure_ascii=False)))
        session.commit()

    sent = asyncio.run(notification_service.notify_check_ng(
        factory, task_id="task_1", record_id="rec_1", submitted_by="alice",
        submitted_name="执行甲", submitted_at="2026-12-08T08:30:00+08:00"))
    assert sent == 1
    assert [row.TARGET_USERID for row in _messages(engine)] == ["admin"]


def test_glass_applicant_is_recovered_from_apply_message(monkeypatch):
    monkeypatch.setattr(notification_service.settings, "GLASS_NOTIFY_ENABLED", True)
    engine, factory = _database([User.__table__, Message.__table__])
    _users(engine)

    async def flow():
        async with factory() as db:
            assert await notification_service.notify_glass_applied(
                db, code_id="G1", section="SMT", applicant_id="alice", applicant_name="执行甲") == 1
            applicant = await notification_service.find_glass_applicant(db, "G1")
            assert await notification_service.notify_glass_result(
                db, code_id="G1", approved=True, applicant_id=applicant,
                operator_id="review", operator_name="审核员") == 1
            return applicant

    assert asyncio.run(flow()) == "alice"
    rows = _messages(engine)
    assert {(row.TARGET_USERID, row.REF_TYPE) for row in rows} == {
        ("review", "glass_apply"), ("alice", "glass")}


def test_ict_update_notifies_ict_users_and_keeps_each_update(monkeypatch):
    monkeypatch.setattr(notification_service.settings, "ICT_NOTIFY_ENABLED", True)
    engine, factory = _database([User.__table__, Message.__table__])
    _users(engine)

    async def send():
        async with factory() as db:
            return await notification_service.notify_ict_updated(
                db, model="M1", station="S1", action="資料變更（覆蓋匯入）",
                imported=10, operator_id="alice", operator_name="执行甲")

    assert asyncio.run(send()) == 2
    assert asyncio.run(send()) == 2
    rows = _messages(engine)
    assert len(rows) == 4
    assert {row.TARGET_USERID for row in rows} == {"admin", "review"}
    assert {row.MSG_TYPE for row in rows} == {"ict"}
    assert {row.REF_TYPE for row in rows} == {"ict"}


def test_knowledge_upload_notifies_same_section_only(monkeypatch):
    monkeypatch.setattr(notification_service.settings, "KNOWLEDGE_NOTIFY_ENABLED", True)
    engine, factory = _database([User.__table__, Message.__table__])
    _users(engine)

    async def send():
        async with factory() as db:
            return await notification_service.notify_knowledge_uploaded(
                db, file_id=7, filename="作业指导书.pdf", section="SMT",
                uploader_id="alice", uploader_name="执行甲", file_class="SOP")

    assert asyncio.run(send()) == 1
    assert asyncio.run(send()) == 0
    rows = _messages(engine)
    assert [(row.TARGET_USERID, row.MSG_TYPE, row.REF_ID) for row in rows] == [
        ("review", "knowledge", "7")]
