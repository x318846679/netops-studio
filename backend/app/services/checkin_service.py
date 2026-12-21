"""周期任务打卡业务逻辑：周期计算、今日打卡与 GitHub 风格日历数据。"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.checkins import PeriodicTask, PeriodicTaskCheckin
from app.schemas.checkins import (
    CalendarDayOut,
    CalendarOut,
    CheckinOut,
    PeriodicCheckinCreate,
    PeriodicTaskCreate,
    PeriodicTaskOut,
    PeriodicTaskUpdate,
)

DEFAULT_CALENDAR_DAYS = 365
MAX_CALENDAR_DAYS = 366


def _get_task(db: Session, task_id: int) -> PeriodicTask:
    task = db.get(PeriodicTask, task_id)
    if task is None:
        raise NotFoundError(f"周期任务不存在：{task_id}")
    return task


def _clean_weekdays(value: list[int] | None) -> list[int]:
    return sorted({int(item) for item in (value or []) if 1 <= int(item) <= 7})


def _validate_schedule(
    frequency: str,
    weekdays: list[int] | None,
    month_day: int | None,
    start_date: date,
    end_date: date | None,
) -> tuple[list[int], int | None]:
    if frequency == "daily":
        return [], None
    if frequency == "weekly":
        cleaned = _clean_weekdays(weekdays)
        if not cleaned:
            raise ConflictError("每周任务至少选择一个星期")
        return cleaned, None
    if frequency == "monthly":
        if month_day is None or not 1 <= int(month_day) <= 31:
            raise ConflictError("每月任务必须指定打卡日（1-31）")
        return [], int(month_day)
    raise ConflictError("不支持的周期类型")


def is_due_on(task: PeriodicTask, day: date) -> bool:
    """判断任务计划是否覆盖指定日期（不检查 enabled）。"""
    if day < task.start_date:
        return False
    if task.end_date is not None and day > task.end_date:
        return False
    if task.frequency == "daily":
        return True
    if task.frequency == "weekly":
        return day.isoweekday() in set(_clean_weekdays(task.weekdays))
    if task.frequency == "monthly":
        if not task.month_day:
            return False
        last_day = calendar.monthrange(day.year, day.month)[1]
        return day.day == min(int(task.month_day), last_day)
    return False


def _to_out(task: PeriodicTask, today: date, checked_ids: set[int]) -> PeriodicTaskOut:
    data = PeriodicTaskOut.model_validate(task)
    due_today = bool(task.enabled and is_due_on(task, today))
    return data.model_copy(update={
        "weekdays": _clean_weekdays(task.weekdays),
        "due_today": due_today,
        "checked_today": task.id in checked_ids,
    })


def list_tasks(db: Session, today: date | None = None) -> list[PeriodicTaskOut]:
    current = today or date.today()
    tasks = list(db.scalars(select(PeriodicTask).order_by(PeriodicTask.id.desc())))
    if not tasks:
        return []
    ids = [task.id for task in tasks]
    checked_ids = {
        row[0] for row in db.execute(
            select(PeriodicTaskCheckin.task_id).where(
                PeriodicTaskCheckin.task_id.in_(ids),
                PeriodicTaskCheckin.checkin_date == current,
            )
        ).all()
    }
    return [_to_out(task, current, checked_ids) for task in tasks]


def create_task(db: Session, payload: PeriodicTaskCreate, user_id: int | None) -> PeriodicTask:
    start = payload.start_date or date.today()
    if payload.end_date is not None and payload.end_date < start:
        raise ConflictError("结束日期不能早于开始日期")
    weekdays, month_day = _validate_schedule(
        payload.frequency, payload.weekdays, payload.month_day, start, payload.end_date
    )
    task = PeriodicTask(
        name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
        frequency=payload.frequency,
        weekdays=weekdays,
        month_day=month_day,
        start_date=start,
        end_date=payload.end_date,
        enabled=payload.enabled,
        created_by_id=user_id,
    )
    db.add(task)
    db.flush()
    return task


def update_task(db: Session, task_id: int, payload: PeriodicTaskUpdate) -> PeriodicTask:
    task = _get_task(db, task_id)
    data = payload.model_dump(exclude_unset=True)
    merged_frequency = data.get("frequency") or task.frequency
    merged_weekdays = data.get("weekdays", task.weekdays)
    merged_month_day = data.get("month_day", task.month_day)
    merged_start = data.get("start_date") or task.start_date
    merged_end = data.get("end_date", task.end_date)
    if merged_end is not None and merged_end < merged_start:
        raise ConflictError("结束日期不能早于开始日期")
    weekdays, month_day = _validate_schedule(
        merged_frequency, merged_weekdays, merged_month_day, merged_start, merged_end
    )
    task.frequency = merged_frequency
    task.weekdays = weekdays
    task.month_day = month_day
    if "name" in data and data["name"] is not None:
        task.name = data["name"].strip()
    if "description" in data:
        task.description = (data["description"] or "").strip() or None
    if "start_date" in data and data["start_date"] is not None:
        task.start_date = data["start_date"]
    if "end_date" in data:
        task.end_date = data["end_date"]
    if "enabled" in data and data["enabled"] is not None:
        task.enabled = bool(data["enabled"])
    db.flush()
    return task


def delete_task(db: Session, task_id: int) -> None:
    task = _get_task(db, task_id)
    db.delete(task)
    db.flush()


def _find_checkin(db: Session, task_id: int, day: date) -> PeriodicTaskCheckin | None:
    return db.scalar(
        select(PeriodicTaskCheckin).where(
            PeriodicTaskCheckin.task_id == task_id,
            PeriodicTaskCheckin.checkin_date == day,
        )
    )


def checkin_task(
    db: Session,
    task_id: int,
    payload: PeriodicCheckinCreate,
    user_id: int | None,
    today: date | None = None,
) -> PeriodicTaskCheckin:
    task = _get_task(db, task_id)
    day = payload.checkin_date or today or date.today()
    if not task.enabled:
        raise ConflictError("周期任务已停用，无法打卡")
    if not is_due_on(task, day):
        raise ConflictError("该日期不在周期任务的打卡计划内")
    existing = _find_checkin(db, task_id, day)
    if existing is not None:
        if payload.note is not None:
            existing.note = payload.note
        db.flush()
        return existing
    record = PeriodicTaskCheckin(
        task_id=task_id,
        checkin_date=day,
        checked_by_id=user_id,
        note=payload.note,
    )
    db.add(record)
    db.flush()
    return record


def delete_checkin(db: Session, task_id: int, day: date | None = None) -> None:
    _get_task(db, task_id)
    target = day or date.today()
    record = _find_checkin(db, task_id, target)
    if record is None:
        raise NotFoundError("该日期尚未打卡")
    db.delete(record)
    db.flush()


def calendar_days(
    db: Session,
    *,
    task_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    today: date | None = None,
) -> CalendarOut:
    current = today or date.today()
    end = end_date or current
    start = start_date or (end - timedelta(days=DEFAULT_CALENDAR_DAYS - 1))
    if start > end:
        raise ConflictError("开始日期不能晚于结束日期")
    if (end - start).days + 1 > MAX_CALENDAR_DAYS:
        raise ConflictError(f"日历范围不能超过 {MAX_CALENDAR_DAYS} 天")

    if task_id is not None:
        tasks = [_get_task(db, task_id)]
    else:
        tasks = list(db.scalars(select(PeriodicTask).order_by(PeriodicTask.id)))
    enabled_tasks = [task for task in tasks if task.enabled]
    task_ids = [task.id for task in tasks]

    checkins: set[tuple[int, date]] = set()
    if task_ids:
        rows = db.execute(
            select(PeriodicTaskCheckin.task_id, PeriodicTaskCheckin.checkin_date).where(
                PeriodicTaskCheckin.task_id.in_(task_ids),
                PeriodicTaskCheckin.checkin_date >= start,
                PeriodicTaskCheckin.checkin_date <= end,
            )
        ).all()
        checkins = {(int(row[0]), row[1]) for row in rows}

    days: list[CalendarDayOut] = []
    total_expected = total_checked = total_missed = 0
    cursor = start
    while cursor <= end:
        due_tasks = [task for task in enabled_tasks if is_due_on(task, cursor)]
        due_ids = [task.id for task in due_tasks]
        checked_ids = [task_id_item for task_id_item in due_ids if (task_id_item, cursor) in checkins]
        future = cursor > current
        expected = bool(due_ids)
        missed = expected and not future and len(checked_ids) < len(due_ids)
        total_expected += len(due_ids)
        total_checked += len(checked_ids)
        if not future:
            total_missed += max(0, len(due_ids) - len(checked_ids))
        days.append(CalendarDayOut(
            date=cursor,
            expected=expected,
            expected_count=len(due_ids),
            checked_count=len(checked_ids),
            missed=missed,
            future=future,
            task_ids=due_ids,
            checked_task_ids=checked_ids,
        ))
        cursor += timedelta(days=1)

    return CalendarOut(
        start_date=start,
        end_date=end,
        today=current,
        task_id=task_id,
        total_expected=total_expected,
        total_checked=total_checked,
        total_missed=total_missed,
        days=days,
    )


def checkin_to_out(record: PeriodicTaskCheckin) -> CheckinOut:
    return CheckinOut.model_validate(record)


__all__ = [
    "calendar_days", "checkin_task", "checkin_to_out", "create_task",
    "delete_checkin", "delete_task", "is_due_on", "list_tasks", "update_task",
]
