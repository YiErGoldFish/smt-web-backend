"""Check persistence. UTC, second precision; create tables using docs/sql/Check.sql.

The singleton state UPDATE is the cross-process write mutex. Never create tables
from application startup. JSON is Unicode MAX on SQL Server, TEXT on SQLite.
"""
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import CHAR, Column, Date, DateTime, ForeignKey, Text, UniqueConstraint, Unicode
from sqlalchemy.dialects.mssql import DATE, DATETIME2, NVARCHAR
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel


class UserID(TypeDecorator):
    impl = CHAR(8)
    cache_ok = True

    def process_result_value(self, value, dialect):
        return value.rstrip() if value is not None else None


class UTCDatetime(TypeDecorator):
    """DATETIME2 stores no zone. The legacy 'SQL Server' ODBC driver hands
    DATETIME2/DATE results back as str instead of datetime; normalize both
    directions to naive UTC seconds, which is the representation the Check
    service layer compares against. Per-dialect impl must be swapped in
    load_dialect_impl: with_variant() replaces the decorator itself on mssql
    and silently bypasses these processors."""
    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mssql":
            return dialect.type_descriptor(DATETIME2(precision=0))
        return dialect.type_descriptor(DateTime())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.replace(tzinfo=None, microsecond=0)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value.strip())
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.replace(tzinfo=None, microsecond=0)


class UTCDate(TypeDecorator):
    """Same str read-back problem for DATE columns; keep plain date semantics."""
    impl = Date
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mssql":
            return dialect.type_descriptor(DATE())
        return dialect.type_descriptor(Date())

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            value = date.fromisoformat(value.strip()[:10])
        return value


def text_column():
    return Column(Text().with_variant(NVARCHAR(None), "mssql"), nullable=False)


def timestamp(nullable=False):
    return Column(UTCDatetime(), nullable=nullable)


def calendar_date():
    return Column(UTCDate(), nullable=False)


def string(length, *, nullable=False, unique=False):
    return Column(Unicode(length), nullable=nullable, unique=unique)


def user_column(*, nullable=False, primary_key=False):
    # Existing SQL Server ICT_ADDUSER.USERID is CHAR(8), not VARCHAR(8).
    return Column(UserID(), ForeignKey("ICT_ADDUSER.USERID"), nullable=nullable, primary_key=primary_key)


class CheckState(SQLModel, table=True):
    __tablename__ = "Check_State"
    id: int = Field(primary_key=True)
    revision: int = 0
    generation_checked_through: Optional[datetime] = Field(default=None, sa_column=timestamp(True))


class CheckDevice(SQLModel, table=True):
    __tablename__ = "Check_Device"
    id: str = Field(max_length=40, primary_key=True)
    code: str = Field(sa_column=string(64, unique=True))
    name: str = Field(sa_column=string(100))
    section: Optional[str] = Field(default=None, sa_column=string(100, nullable=True))
    line: Optional[str] = Field(default=None, sa_column=string(100, nullable=True))
    location: Optional[str] = Field(default=None, sa_column=string(100, nullable=True))
    status: str = Field(max_length=10)
    revision: int = 1
    created_by: str = Field(sa_column=user_column())
    created_at: datetime = Field(sa_column=timestamp())
    updated_at: datetime = Field(sa_column=timestamp())


class CheckDeviceEvent(SQLModel, table=True):
    __tablename__ = "Check_DeviceEvent"
    device_id: str = Field(max_length=40, foreign_key="Check_Device.id", primary_key=True)
    revision: int = Field(primary_key=True)
    effective_at: datetime = Field(sa_column=timestamp())
    snapshot_json: str = Field(sa_column=text_column())


class CheckTemplate(SQLModel, table=True):
    __tablename__ = "Check_Template"
    id: str = Field(max_length=40, primary_key=True)
    revision: int = 1
    archived: bool = False
    draft_json: str = Field(sa_column=text_column())
    latest_version_id: Optional[str] = Field(default=None, max_length=40)
    latest_version_number: int = 0
    created_by: str = Field(sa_column=user_column())
    created_at: datetime = Field(sa_column=timestamp())
    updated_at: datetime = Field(sa_column=timestamp())


class CheckTemplateVersion(SQLModel, table=True):
    __tablename__ = "Check_TemplateVersion"
    __table_args__ = (UniqueConstraint("template_id", "version_number", name="UQ_Check_VersionNumber"),)
    id: str = Field(max_length=40, primary_key=True)
    template_id: str = Field(max_length=40, foreign_key="Check_Template.id")
    version_number: int
    content_json: str = Field(sa_column=text_column())
    published_by: str = Field(sa_column=user_column())
    published_at: datetime = Field(sa_column=timestamp())


class CheckPlan(SQLModel, table=True):
    __tablename__ = "Check_Plan"
    id: str = Field(max_length=40, primary_key=True)
    revision: int = 1
    template_id: str = Field(max_length=40, foreign_key="Check_Template.id")
    template_version_id: str = Field(max_length=40, foreign_key="Check_TemplateVersion.id")
    status: str = Field(max_length=10)
    config_json: str = Field(sa_column=text_column())
    effective_at: datetime = Field(sa_column=timestamp())
    created_by: str = Field(sa_column=user_column())
    created_at: datetime = Field(sa_column=timestamp())
    updated_at: datetime = Field(sa_column=timestamp())


class CheckPlanEvent(SQLModel, table=True):
    __tablename__ = "Check_PlanEvent"
    plan_id: str = Field(max_length=40, foreign_key="Check_Plan.id", primary_key=True)
    revision: int = Field(primary_key=True)
    effective_at: datetime = Field(sa_column=timestamp())
    config_json: str = Field(sa_column=text_column())


class CheckTask(SQLModel, table=True):
    __tablename__ = "Check_Task"
    __table_args__ = (UniqueConstraint("plan_id", "device_id", "business_date", "slot_id", name="UQ_Check_TaskWindow"),)
    id: str = Field(max_length=40, primary_key=True)
    plan_id: str = Field(max_length=40, foreign_key="Check_Plan.id")
    device_id: str = Field(max_length=40, foreign_key="Check_Device.id")
    template_id: str = Field(max_length=40, foreign_key="Check_Template.id")
    template_version_id: str = Field(max_length=40, foreign_key="Check_TemplateVersion.id")
    business_date: date = Field(sa_column=calendar_date())
    slot_id: str = Field(max_length=36)
    status: str = Field(default="pending", max_length=10)
    revision: int = 1
    opens_at: datetime = Field(sa_column=timestamp())
    due_at: datetime = Field(sa_column=timestamp())
    snapshot_json: str = Field(sa_column=text_column())
    completed_at: Optional[datetime] = Field(default=None, sa_column=timestamp(True))
    record_id: Optional[str] = Field(default=None, max_length=40)
    is_late: Optional[bool] = None
    cancelled_by: Optional[str] = Field(default=None, sa_column=user_column(nullable=True))
    cancelled_at: Optional[datetime] = Field(default=None, sa_column=timestamp(True))
    cancel_reason: Optional[str] = Field(default=None, sa_column=string(500, nullable=True))


class CheckRecord(SQLModel, table=True):
    __tablename__ = "Check_Record"
    __table_args__ = (
        UniqueConstraint("task_id", name="UQ_Check_RecordTask"),
        UniqueConstraint("submitted_by", "client_request_id", name="UQ_Check_Request"),
    )
    id: str = Field(max_length=40, primary_key=True)
    task_id: str = Field(max_length=40, foreign_key="Check_Task.id")
    submitted_by: str = Field(sa_column=user_column())
    submitted_by_name: str = Field(sa_column=string(20))
    client_request_id: str = Field(max_length=36)
    payload_hash: str = Field(max_length=64)
    source: str = Field(max_length=10)
    overall_result: str = Field(max_length=20)
    is_late: bool
    submitted_at: datetime = Field(sa_column=timestamp())
    snapshot_json: str = Field(sa_column=text_column())
    results_json: str = Field(sa_column=text_column())


class CheckImage(SQLModel, table=True):
    __tablename__ = "Check_Image"
    id: str = Field(max_length=40, primary_key=True)
    purpose: str = Field(max_length=10)
    template_id: Optional[str] = Field(default=None, max_length=40, foreign_key="Check_Template.id")
    task_id: Optional[str] = Field(default=None, max_length=40, foreign_key="Check_Task.id")
    filename: str = Field(sa_column=string(255))
    storage_name: str = Field(max_length=80)
    content_type: str = Field(max_length=30)
    size_bytes: int
    width: int
    height: int
    state: str = Field(default="ready", max_length=10)
    uploaded_by: str = Field(sa_column=user_column())
    uploaded_at: datetime = Field(sa_column=timestamp())
    expires_at: datetime = Field(sa_column=timestamp())


class CheckImageReference(SQLModel, table=True):
    __tablename__ = "Check_ImageReference"
    # One row per image/owner; reuse in multiple steps is represented by the JSON.
    image_id: str = Field(max_length=40, foreign_key="Check_Image.id", primary_key=True)
    owner_kind: str = Field(max_length=10, primary_key=True)
    owner_id: str = Field(max_length=40, primary_key=True)
    template_id: Optional[str] = Field(default=None, max_length=40, foreign_key="Check_Template.id")
    version_id: Optional[str] = Field(default=None, max_length=40, foreign_key="Check_TemplateVersion.id")
    task_id: Optional[str] = Field(default=None, max_length=40, foreign_key="Check_Task.id")
    record_id: Optional[str] = Field(default=None, max_length=40, foreign_key="Check_Record.id")
