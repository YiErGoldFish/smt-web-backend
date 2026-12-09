"""Pure scheduling: fixed Shanghai offset, fixed anchor, no database or config imports."""
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterator

from app.schemas.check import ScheduleInput

SHANGHAI = timezone(timedelta(hours=8))
UTC = timezone.utc


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(microsecond=0)


def effective_after(value: datetime) -> datetime:
    """A write cannot change any opening in its current second (DATETIME2(0))."""
    return as_utc(value) + timedelta(seconds=1)


def api_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return as_utc(value).replace(tzinfo=UTC).astimezone(SHANGHAI).isoformat(timespec="seconds")


def local_date(value: datetime) -> date:
    return as_utc(value).replace(tzinfo=UTC).astimezone(SHANGHAI).date()


def latest_generation_at(value: datetime) -> datetime:
    local = as_utc(value).replace(tzinfo=UTC).astimezone(SHANGHAI)
    if local.hour >= 19:
        boundary = datetime.combine(local.date(), time(19), SHANGHAI)
    elif local.hour >= 7:
        boundary = datetime.combine(local.date(), time(7), SHANGHAI)
    else:
        boundary = datetime.combine(local.date() - timedelta(days=1), time(19), SHANGHAI)
    return as_utc(boundary)


def next_generation_at(value: datetime) -> datetime:
    return latest_generation_at(value) + timedelta(hours=12)


def expand(schedule: ScheduleInput, from_date: date, to_date: date) -> Iterator[dict]:
    """Yield chronological windows with UTC-naive timestamps; both dates inclusive."""
    excluded = set(schedule.excluded_dates)
    anchor = date.fromisoformat(schedule.start_date)
    start = max(anchor, from_date)
    stop = min(date.fromisoformat(schedule.end_date), to_date) if schedule.end_date else to_date
    # Round forward from the immutable anchor, never from today or last submission.
    remainder = (start - anchor).days % schedule.interval_days
    if remainder:
        start += timedelta(days=schedule.interval_days - remainder)
    while start <= stop:
        if start.isoformat() not in excluded:
            for slot in sorted(schedule.slots, key=lambda item: (item.start_time, item.slot_id)):
                opens = datetime.combine(start, time.fromisoformat(slot.start_time), SHANGHAI)
                due = datetime.combine(start + timedelta(days=slot.due_day_offset), time.fromisoformat(slot.due_time), SHANGHAI)
                yield {
                    "business_date": start.isoformat(), "slot_id": slot.slot_id,
                    "slot_name": slot.name, "opens_at": as_utc(opens), "due_at": as_utc(due),
                }
        if (stop - start).days < schedule.interval_days:
            break
        start += timedelta(days=schedule.interval_days)


def date_ranges_overlap(first: dict, second: dict) -> bool:
    """Plan conflict is date-range overlap, not matching slots or interval residues."""
    return max(first["start_date"], second["start_date"]) <= min(
        first.get("end_date") or "9999-12-31", second.get("end_date") or "9999-12-31"
    )
