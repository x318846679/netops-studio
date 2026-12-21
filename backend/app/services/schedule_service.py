"""排期服务：计划基线冻结、依赖冲突推演、日程健康度评估。

参考 Asana Timeline / Microsoft Planner Premium / ServiceNow schedule 模型：
- 基线冻结：首次设定计划时间时快照，之后改期不覆盖基线，用于计算「基线偏差」
- 冲突提示（保留缓冲策略）：前置延期时**不改写**下游计划日期，只产出冲突提示交由人工判断
  （Asana 官方认为一次延期不应静默改写大量下游日期）
- 日程健康度：按剩余工时与剩余有效工作时间推算预计完成日，输出预计延期天数
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tasks import TaskDependency, WorkTask
from app.services import calendar_service
from app.services.calendar_service import CalendarSpec, ScheduleResult

#: 健康度取值
HEALTHY_ON_TRACK = "on_track"
HEALTHY_AT_RISK = "at_risk"
HEALTHY_LATE = "late"
HEALTHY_NO_PLAN = "no_plan"

HEALTH_LABELS = {
    HEALTHY_ON_TRACK: "正常",
    HEALTHY_AT_RISK: "有风险",
    HEALTHY_LATE: "已延期",
    HEALTHY_NO_PLAN: "未排期",
}

#: 剩余余量低于该阈值（工作日）即判定为「有风险」
_AT_RISK_SLACK_DAYS = 1


def calendar_map(db: Session) -> dict[str, CalendarSpec]:
    """加载全部工作日历为纯数据字典。"""
    from app.models.tasks import WorkingCalendar

    rows = db.scalars(select(WorkingCalendar)).all()
    return {row.key: calendar_service.spec_from_row(row) for row in rows}


def ensure_working_calendars(db: Session) -> None:
    """首次启动时写入内置工作日历（已存在则保留管理员的调整）。"""
    from app.models.tasks import WorkingCalendar

    existing = {row.key for row in db.scalars(select(WorkingCalendar)).all()}
    created = False
    for item in calendar_service.DEFAULT_CALENDARS:
        if item["key"] in existing:
            continue
        db.add(WorkingCalendar(**item))
        created = True
    if created:
        db.flush()


def resolve_calendar_for(db: Session, task: WorkTask) -> CalendarSpec:
    """解析任务应使用的工作日历。"""
    calendars = calendar_map(db)
    return calendar_service.resolve_calendar(calendars, task.calendar_key, task.task_type)


def duration_of(task: WorkTask) -> float:
    """任务的工期（工作日）。

    优先使用显式工期；否则按估算工时与日历每日工时折算；里程碑为 0。
    """
    if task.is_milestone:
        return 0.0
    if task.duration_days is not None:
        return max(0.0, float(task.duration_days))
    if task.estimate_hours:
        hours_per_day = 8.0
        try:
            spec = resolve_calendar_for_spec(task)
            hours_per_day = spec.hours_per_day or 8.0
        except Exception:  # noqa: BLE001 - 折算失败不应阻断主流程
            hours_per_day = 8.0
        return round(float(task.estimate_hours) / hours_per_day, 3)
    return 0.0


def resolve_calendar_for_spec(task: WorkTask) -> CalendarSpec:
    """无数据库上下文时的日历解析（按内置默认日历推断）。"""
    key = task.calendar_key
    if key:
        for item in calendar_service.DEFAULT_CALENDARS:
            if item["key"] == key:
                return calendar_service.spec_from_row(_CalendarRow(item))
    mapped = calendar_service.TASK_TYPE_CALENDAR.get(task.task_type or "task")
    if mapped:
        for item in calendar_service.DEFAULT_CALENDARS:
            if item["key"] == mapped:
                return calendar_service.spec_from_row(_CalendarRow(item))
    for item in calendar_service.DEFAULT_CALENDARS:
        if item["key"] == calendar_service.CALENDAR_STANDARD:
            return calendar_service.spec_from_row(_CalendarRow(item))
    return CalendarSpec(key=calendar_service.CALENDAR_STANDARD, label="标准工作日 5×8")


class _CalendarRow:
    """轻量行适配器：把内置日历字典包装成 spec_from_row 需要的形状。"""

    def __init__(self, data: dict[str, Any]) -> None:
        self.key = data["key"]
        self.label = data["label"]
        self.description = data.get("description")
        self.weekdays = data.get("weekdays")
        self.time_windows = data.get("time_windows")
        self.holidays = data.get("holidays")
        self.hours_per_day = data.get("hours_per_day", 8.0)


# ---------------------------------------------------------------- 基线冻结

def freeze_baseline(task: WorkTask) -> None:
    """首次设定计划时间时冻结基线；已有基线时不覆盖。

    保留基线的意义在于：改期后仍可对比「原计划 vs 现计划」，得出基线偏差天数。
    """
    if task.baseline_start_date is not None or task.baseline_due_date is not None:
        return
    if task.start_date is not None:
        task.baseline_start_date = task.start_date
    if task.due_date is not None:
        task.baseline_due_date = task.due_date


def baseline_variance_days(task: WorkTask) -> int | None:
    """基线偏差（天）：当前截止日期相对基线的推迟天数，未设基线时返回 None。"""
    if task.baseline_due_date is None or task.due_date is None:
        return None
    return (task.due_date - task.baseline_due_date).days


# ---------------------------------------------------------------- 冲突推演

def _dependency_rows(db: Session, task_id: int) -> list[TaskDependency]:
    return list(db.scalars(select(TaskDependency).where(TaskDependency.task_id == task_id)).all())


def _planned_end(task: WorkTask) -> date | None:
    """任务当前的计划完成日（优先截止日期，其次由计划开始 + 工期推算）。"""
    if task.due_date is not None:
        return task.due_date
    if task.start_date is not None:
        spec = resolve_calendar_for_spec(task)
        duration = duration_of(task)
        if duration > 0:
            return calendar_service.add_working_days(spec, task.start_date, int(duration) - 1)
        return task.start_date
    return None


def _projected_end(db: Session, task: WorkTask, today: date | None = None) -> date | None:
    """任务的**预计**完成时点。

    - 未开工（无开始日期或开始日期在未来）：取计划完成日
    - 已开工未完成：按剩余工作量沿工作日历推算，并与计划完成日取较晚者
    - 已完成：取计划完成日
    """
    today = today or date.today()
    planned = _planned_end(task)
    if task.status == "done":
        return planned
    if task.start_date is None or task.start_date > today:
        return planned
    remaining_hours = max(0.0, float(task.estimate_hours or 0) - float(task.spent_hours or 0))
    if remaining_hours <= 0:
        return planned
    spec = resolve_calendar_for(db, task)
    hours_per_day = spec.hours_per_day or 8.0
    needed_days = max(1, math.ceil(remaining_hours / hours_per_day))
    projected = calendar_service.add_working_days(spec, today, needed_days - 1)
    if planned is None:
        return projected
    return max(planned, projected)


def schedule_conflicts(db: Session, task: WorkTask) -> list[str]:
    """检测任务与其前置依赖之间的排期冲突（保留缓冲策略，不改写计划日期）。

    判定口径：前置任务的**预计完成时点**晚于本任务**计划开始时点**时，
    两者重叠的工作日数即顶推量；顶推量超出缓冲期才算冲突（缓冲内的延期可被吸收）。
    """
    spec = resolve_calendar_for(db, task)
    own_start = task.start_date or task.due_date
    if own_start is None:
        return []
    duration = duration_of(task)

    predecessors: list[tuple[date | None, str, float]] = []
    for dep in _dependency_rows(db, task.id):
        prerequisite = db.get(WorkTask, dep.depends_on_id)
        if prerequisite is None:
            continue
        dep_type = (dep.dep_type or "FS").upper()
        buffer_days = float(dep.buffer_days or 0)
        if dep_type in {"SS", "SF"}:
            # 开始类依赖：约束点取前置的开始时点
            point = prerequisite.start_date
            if point is None:
                point = date.today() if prerequisite.status != "done" else _planned_end(prerequisite)
            predecessors.append((point, dep_type, buffer_days))
        else:
            # 完成类依赖：约束点取前置的预计完成时点
            predecessors.append((_projected_end(db, prerequisite), dep_type, buffer_days))

    result: ScheduleResult = calendar_service.schedule_task(
        spec, own_start, duration, predecessors
    )
    return result.conflicts


def schedule_projection(db: Session, task: WorkTask) -> dict[str, Any]:
    """任务的排期推演结果：推算窗口 + 冲突列表。"""
    spec = resolve_calendar_for(db, task)
    own_start = task.start_date or task.due_date
    duration = duration_of(task)
    conflicts = schedule_conflicts(db, task)
    if own_start is None:
        return {
            "calendar_key": spec.key,
            "calendar_label": spec.label,
            "duration_days": duration,
            "projected_start": None,
            "projected_end": None,
            "conflicts": conflicts,
        }
    result = calendar_service.schedule_task(spec, own_start, duration, [])
    return {
        "calendar_key": spec.key,
        "calendar_label": spec.label,
        "duration_days": duration,
        "projected_start": result.start_date.isoformat(),
        "projected_end": result.end_date.isoformat(),
        "conflicts": conflicts,
    }


# ---------------------------------------------------------------- 健康度

def schedule_health(db: Session, task: WorkTask, today: date | None = None) -> dict[str, Any]:
    """评估任务的日程健康度。

    推算方式：剩余工时 ÷ 日历每日有效工时 = 剩余所需工作日，再按日历顺延得到预计完成日，
    与计划截止日期比较得出预计延期天数。

    判定口径：
    - **已延期（late）**：预计完成日晚于计划截止日
    - **有风险（at_risk）**：尚未延期，但剩余余量不足 1 个工作日，或任务处于阻塞状态
    - **正常（on_track）**：尚有余量且无阻塞

    返回：health（on_track/at_risk/late/no_plan）、projected_end（预计完成日）、
    delay_days（预计延期天数）、remaining_hours（剩余工时）。
    """
    today = today or date.today()
    spec = resolve_calendar_for(db, task)

    if task.status == "done":
        return {
            "health": HEALTHY_ON_TRACK,
            "health_label": HEALTH_LABELS[HEALTHY_ON_TRACK],
            "projected_end": None,
            "delay_days": 0,
            "remaining_hours": 0.0,
        }

    estimate = float(task.estimate_hours or 0)
    spent = float(task.spent_hours or 0)
    remaining_hours = max(0.0, estimate - spent)

    planned_end = task.due_date
    if planned_end is None and task.start_date is None:
        return {
            "health": HEALTHY_NO_PLAN,
            "health_label": HEALTH_LABELS[HEALTHY_NO_PLAN],
            "projected_end": None,
            "delay_days": None,
            "remaining_hours": remaining_hours,
        }

    if remaining_hours <= 0:
        # 无剩余工时：以计划截止日期为准判断是否已逾期
        if planned_end is not None and planned_end < today:
            delay = (today - planned_end).days
            return {
                "health": HEALTHY_LATE,
                "health_label": HEALTH_LABELS[HEALTHY_LATE],
                "projected_end": planned_end.isoformat(),
                "delay_days": delay,
                "remaining_hours": 0.0,
            }
        return {
            "health": HEALTHY_ON_TRACK,
            "health_label": HEALTH_LABELS[HEALTHY_ON_TRACK],
            "projected_end": planned_end.isoformat() if planned_end else None,
            "delay_days": 0,
            "remaining_hours": 0.0,
        }

    hours_per_day = spec.hours_per_day or 8.0
    needed_days = max(1, math.ceil(remaining_hours / hours_per_day))
    base = task.start_date or today
    if base < today:
        base = today
    projected_end = calendar_service.add_working_days(spec, base, needed_days - 1)

    delay_days: int | None = None
    if planned_end is not None:
        delay_days = (projected_end - planned_end).days

    if delay_days is not None and delay_days > 0:
        # 预计完成日晚于计划截止日
        health = HEALTHY_LATE
    elif task.status == "blocked":
        # 阻塞中的任务视为有风险（交付时点不可控）
        health = HEALTHY_AT_RISK
    elif delay_days is not None and delay_days == 0:
        # 预计完成日正好等于截止日，没有余量
        health = HEALTHY_AT_RISK
    elif planned_end is None:
        # 只有开始日期、没有截止日期：已开始即视为有风险
        health = HEALTHY_AT_RISK if task.start_date and task.start_date < today else HEALTHY_ON_TRACK
    else:
        # 余量：截止日之前还剩多少可用工作日
        slack = calendar_service.working_days_between(spec, projected_end + timedelta(days=1), planned_end)
        health = HEALTHY_AT_RISK if slack <= _AT_RISK_SLACK_DAYS else HEALTHY_ON_TRACK

    return {
        "health": health,
        "health_label": HEALTH_LABELS[health],
        "projected_end": projected_end.isoformat(),
        "delay_days": delay_days,
        "remaining_hours": round(remaining_hours, 2),
    }


def at_risk_task_ids(db: Session, today: date | None = None) -> list[int]:
    """返回存在延期风险的任务 id（用于列表过滤）。"""
    today = today or date.today()
    rows = db.scalars(select(WorkTask)).all()
    result: list[int] = []
    for row in rows:
        if row.status == "done":
            continue
        health = schedule_health(db, row, today)
        if health["health"] in {HEALTHY_AT_RISK, HEALTHY_LATE}:
            result.append(row.id)
    return result


# ---------------------------------------------------------------- 负载

def daily_load(db: Session, horizon_days: int = 30, today: date | None = None) -> list[dict[str, Any]]:
    """按日期统计任务负载（每日在办任务数与剩余工时），用于识别人力冲突。"""
    today = today or date.today()
    rows = db.scalars(select(WorkTask)).all()
    buckets: dict[date, dict[str, Any]] = {}
    for offset in range(horizon_days + 1):
        day = today + timedelta(days=offset)
        buckets[day] = {"date": day.isoformat(), "task_count": 0, "remaining_hours": 0.0}

    for row in rows:
        if row.status == "done":
            continue
        start = row.start_date or today
        end = row.due_date or (start + timedelta(days=1))
        if end < start:
            start, end = end, start
        remaining = max(0.0, float(row.estimate_hours or 0) - float(row.spent_hours or 0))
        day = start
        guard = 0
        while day <= end and guard < 400:
            guard += 1
            key = day if day in buckets else None
            if key is not None:
                buckets[key]["task_count"] += 1
                buckets[key]["remaining_hours"] += remaining
            day += timedelta(days=1)

    return [
        {
            "date": item["date"],
            "task_count": item["task_count"],
            "remaining_hours": round(item["remaining_hours"], 2),
        }
        for item in buckets.values()
    ]
