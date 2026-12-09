"""Strict input DTOs for /check; display-only snapshot fields are never accepted."""
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def uuid_text(value: str) -> str:
    return str(UUID(value))


def date_text(value: str) -> str:
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("日期必须为 YYYY-MM-DD")
    return value


def time_text(value: str) -> str:
    if len(value) != 5 or value[2] != ":":
        raise ValueError("钟点必须为 HH:mm")
    hour, minute = value.split(":")
    if not hour.isdigit() or not minute.isdigit() or not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59):
        raise ValueError("钟点必须为 HH:mm")
    return value


def instant_text(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.microsecond:
        raise ValueError("时间戳必须带时区并精确到秒")
    return parsed.astimezone(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


UUIDText = Annotated[str, AfterValidator(uuid_text)]
DateText = Annotated[str, AfterValidator(date_text)]
TimeText = Annotated[str, AfterValidator(time_text)]
InstantText = Annotated[str, AfterValidator(instant_text)]
ID = Annotated[str, Field(min_length=1, max_length=40)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Text100 = Annotated[str, Field(max_length=100)]
DeviceIDs = Annotated[list[ID], Field(min_length=1, max_length=1000)]


class StrictDTO(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def strip_strings(cls, value):
        def clean(item):
            if isinstance(item, str):
                return item.strip()
            if isinstance(item, dict):
                return {key: clean(val) for key, val in item.items()}
            if isinstance(item, list):
                return [clean(val) for val in item]
            return item
        return clean(value)


class RevisionInput(StrictDTO):
    expected_revision: int = Field(ge=1)


class DeviceInput(StrictDTO):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    name: Name
    section: Optional[Text100] = None
    line: Optional[Text100] = None
    location: Optional[Text100] = None
    status: Literal["active", "inactive"] = "active"

    @model_validator(mode="after")
    def uppercase_code(self):
        self.code = self.code.upper()
        return self


class DeviceBatch(StrictDTO):
    items: list[DeviceInput] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique_codes(self):
        if len({item.code for item in self.items}) != len(self.items):
            raise ValueError("批量编号重复")
        return self


class PatchInput(RevisionInput):
    @model_validator(mode="after")
    def reject_null(self):
        for name in self.model_fields_set - {"section", "line", "location"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} 不允许为 null")
        return self


class DevicePatch(PatchInput):
    name: Optional[Name] = None
    section: Optional[Text100] = None
    line: Optional[Text100] = None
    location: Optional[Text100] = None
    status: Optional[Literal["active", "inactive"]] = None


class TemplateCreate(StrictDTO):
    name: Name
    description: Optional[str] = Field(default=None, max_length=2000)


class StepInput(StrictDTO):
    step_id: UUIDText
    name: str = Field(max_length=100)
    sop: str = Field(max_length=8000)
    acceptance_criteria: str = Field(max_length=4000)
    standard_image_ids: list[ID] = Field(default_factory=list, max_length=10)
    min_photo_count: int = Field(default=1, ge=0, le=10)

    @model_validator(mode="after")
    def unique_images(self):
        if len(set(self.standard_image_ids)) != len(self.standard_image_ids):
            raise ValueError("标准图片不能重复")
        return self


class DraftInput(TemplateCreate, RevisionInput):
    description: Optional[str] = Field(max_length=2000)
    steps: list[StepInput] = Field(max_length=100)

    @model_validator(mode="after")
    def unique_steps(self):
        if len({item.step_id for item in self.steps}) != len(self.steps):
            raise ValueError("步骤 ID 不能重复")
        return self


class TemplatePatch(RevisionInput):
    archived: bool


class SlotInput(StrictDTO):
    slot_id: UUIDText
    name: str = Field(min_length=1, max_length=50)
    start_time: TimeText
    due_time: TimeText
    due_day_offset: int = Field(ge=0, le=1)


class ScheduleInput(StrictDTO):
    mode: Literal["shift", "day_interval"]
    timezone: Literal["Asia/Shanghai"]
    start_date: DateText
    end_date: Optional[DateText] = None
    interval_days: int = Field(ge=1, le=365)
    slots: list[SlotInput] = Field(min_length=1, max_length=8)
    excluded_dates: list[DateText] = Field(default_factory=list, max_length=3660)

    @model_validator(mode="after")
    def valid_windows(self):
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("结束日不能早于起始日")
        if len(set(self.excluded_dates)) != len(self.excluded_dates):
            raise ValueError("休假日期不能重复")
        if any(day < self.start_date or self.end_date and day > self.end_date for day in self.excluded_dates):
            raise ValueError("休假日期必须位于计划日期范围内")
        self.excluded_dates.sort()
        if self.mode == "shift" and self.interval_days != 1:
            raise ValueError("shift 的 interval_days 必须为 1")
        if self.mode == "day_interval" and len(self.slots) != 1:
            raise ValueError("day_interval 必须只有一个时段")
        if len({slot.slot_id for slot in self.slots}) != len(self.slots):
            raise ValueError("时段 ID 不能重复")
        windows = []
        for slot in self.slots:
            start = int(slot.start_time[:2]) * 60 + int(slot.start_time[3:])
            end = int(slot.due_time[:2]) * 60 + int(slot.due_time[3:]) + slot.due_day_offset * 1440
            if not 0 < end - start <= 1440:
                raise ValueError("窗口必须大于 0 且不超过 24 小时")
            windows.append((start, end))
        # Include the adjacent effective date, unless the schedule ends earlier.
        if not self.end_date or (date.fromisoformat(self.end_date) - date.fromisoformat(self.start_date)).days >= self.interval_days:
            windows += [(a + self.interval_days * 1440, b + self.interval_days * 1440) for a, b in windows[:]]
        windows.sort()
        if any(current[0] < previous[1] for previous, current in zip(windows, windows[1:])):
            raise ValueError("同一计划时段不能重叠（含跨日）")
        return self


class PlanCreate(StrictDTO):
    name: Name
    template_id: ID
    template_version_id: ID
    device_ids: DeviceIDs
    schedule: ScheduleInput
    status: Literal["paused"] = "paused"

    @model_validator(mode="after")
    def unique_devices(self):
        if len(set(self.device_ids)) != len(self.device_ids):
            raise ValueError("设备 ID 不能重复")
        return self


class PlanConfig(PlanCreate):
    status: Literal["active", "paused"] = "paused"


class PlanPatch(PatchInput):
    name: Optional[Name] = None
    template_id: Optional[ID] = None
    template_version_id: Optional[ID] = None
    device_ids: Optional[DeviceIDs] = None
    schedule: Optional[ScheduleInput] = None
    status: Optional[Literal["active", "paused"]] = None


class PreviewInput(StrictDTO):
    schedule: ScheduleInput
    device_ids: DeviceIDs
    from_date: DateText
    to_date: DateText

    @model_validator(mode="after")
    def validate_range(self):
        days = (date.fromisoformat(self.to_date) - date.fromisoformat(self.from_date)).days
        if not 0 <= days < 31:
            raise ValueError("预览日期跨度为 1～31 天")
        if len(set(self.device_ids)) != len(self.device_ids):
            raise ValueError("设备 ID 不能重复")
        return self


class TaskCancel(RevisionInput):
    status: Literal["cancelled"]
    reason: str = Field(min_length=1, max_length=500)


class StepResult(StrictDTO):
    step_id: UUIDText
    result: Literal["pass", "fail", "undetermined"]
    note: Optional[str] = Field(default=None, max_length=2000)
    image_ids: list[ID] = Field(max_length=10)
    captured_at: Optional[InstantText] = None

    @model_validator(mode="after")
    def reason_and_images(self):
        if self.result != "pass" and not self.note:
            raise ValueError("fail/undetermined 必须填写原因")
        if len(set(self.image_ids)) != len(self.image_ids):
            raise ValueError("现场图片不能重复")
        return self


class SubmissionInput(StrictDTO):
    client_request_id: UUIDText
    source: Literal["web", "android"]
    results: list[StepResult] = Field(min_length=1, max_length=100)


class ImageUploadInput(StrictDTO):
    purpose: Literal["standard", "evidence"]
    template_id: Optional[ID] = None
    task_id: Optional[ID] = None

    @model_validator(mode="after")
    def exclusive_scope(self):
        if self.purpose == "standard" and (not self.template_id or self.task_id is not None):
            raise ValueError("标准图仅允许 template_id")
        if self.purpose == "evidence" and (not self.task_id or self.template_id is not None):
            raise ValueError("现场图仅允许 task_id")
        return self


class PageQuery(StrictDTO):
    # Query strings are text on the wire; JSON bodies remain strictly typed.
    model_config = ConfigDict(strict=False, extra="forbid", str_strip_whitespace=True)
    page_number: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=500)


class DeviceQuery(PageQuery):
    keyword: Optional[Text100] = None
    section: Optional[Text100] = None
    line: Optional[Text100] = None
    status: Optional[Literal["active", "inactive"]] = None


class TemplateQuery(PageQuery):
    keyword: Optional[Text100] = None
    archived: Optional[bool] = None


class PlanQuery(PageQuery):
    keyword: Optional[Text100] = None
    status: Optional[Literal["active", "paused"]] = None
    template_id: Optional[ID] = None
    device_id: Optional[ID] = None


class DateResourceQuery(StrictDTO):
    model_config = ConfigDict(strict=False, extra="forbid", str_strip_whitespace=True)
    date_from: Optional[DateText] = None
    date_to: Optional[DateText] = None
    plan_id: Optional[ID] = None
    device_id: Optional[ID] = None
    template_id: Optional[ID] = None
    section: Optional[Text100] = None
    line: Optional[Text100] = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.date_from and self.date_to:
            days = (date.fromisoformat(self.date_to) - date.fromisoformat(self.date_from)).days
            if not 0 <= days < 366:
                raise ValueError("日期跨度为 1～366 天")
        return self


class TaskQuery(DateResourceQuery, PageQuery):
    status: Optional[Literal["pending", "completed", "cancelled"]] = None
    overdue_only: bool = False

    @model_validator(mode="after")
    def overdue_status(self):
        if self.overdue_only and self.status not in (None, "pending"):
            raise ValueError("overdue_only 仅可筛选 pending")
        return self


class RecordQuery(DateResourceQuery, PageQuery):
    submitted_by: Optional[str] = Field(default=None, min_length=1, max_length=8)
    overall_result: Optional[Literal["pass", "fail", "undetermined"]] = None
    is_late: Optional[bool] = None
