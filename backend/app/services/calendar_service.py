"""工作日历服务：多套日历并存，按日历计算有效工作时长与日期推演。

参考 ServiceNow working_time / schedule 模型：
- 每套日历定义工作日星期集合、每日工作时段（支持一天多段）、节假日例外
- 任务可绑定日历：故障事件走 7×24 值班，变更走夜间维护窗口，默认走 5×8 标准工作日
- 提供「有效工作时长统计」「顺延 N 个工作日」「推算完成日」三类排程原语

术语说明：
- 工时（estimate_hours）：投入的人力小时数
- 工期（duration_days）：日历上跨过的工作日数，与工时不同（2 人并行 4 小时工时也是 1 天工期）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Iterable

#: 单次计算最多遍历的天数，防止极端跨度导致长时间循环
_MAX_SPAN_DAYS = 3660

#: 系统内置日历标识
CALENDAR_STANDARD = "standard"
CALENDAR_ONCALL = "oncall"
CALENDAR_MAINTENANCE = "maintenance"


@dataclass(frozen=True)
class CalendarSpec:
    """一份工作日历的纯数据描述（与 ORM 解耦，便于单测）。

    时段以「从午夜起的分钟数」表示（0~1440），这样才能表达 22:00-24:00 这类跨日窗口——
    用 datetime.time 表示时 24:00 是非法值。
    """

    key: str
    label: str
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    time_windows: tuple[tuple[int, int], ...] = ((540, 1080),)
    holidays: frozenset[str] = frozenset()
    hours_per_day: float = 8.0
    description: str | None = None

    def is_workday(self, day: date) -> bool:
        """判断某天是否为工作日（星期命中且不在节假日例外中）。"""
        if day.weekday() not in self.weekdays:
            return False
        return day.isoformat() not in self.holidays

    def windows_on(self, day: date) -> list[tuple[datetime, datetime]]:
        """返回某天的全部工作时段窗口（本地墙钟时间）。"""
        if not self.is_workday(day):
            return []
        base = datetime.combine(day, time(0, 0))
        return [(base + timedelta(minutes=start), base + timedelta(minutes=end))
                for start, end in self.time_windows]


@dataclass
class ScheduleResult:
    """排程推演结果。"""

    #: 推算的开始日期（含）
    start_date: date
    #: 推算的完成日期（含）
    end_date: date
    #: 消耗的有效工作日
    duration_days: float
    #: 冲突说明列表（保留缓冲策略下只提示不改日期）
    conflicts: list[str] = field(default_factory=list)


def _parse_hhmm(raw: str, fallback: int) -> int:
    """把 'HH:MM' 解析为从午夜起的分钟数（0~1440）。

    24:00 是合法输入（表示当日结束），datetime.time 无法表示，故此处用分钟数承载。
    """
    try:
        hour, _, minute = str(raw).partition(":")
        value = int(hour) * 60 + int(minute or 0)
        if 0 <= value <= 1440:
            return value
    except (ValueError, TypeError):
        pass
    return fallback


def spec_from_row(row: Any) -> CalendarSpec:
    """从 ORM 行构造 CalendarSpec。"""
    weekdays = row.weekdays if row.weekdays is not None else [0, 1, 2, 3, 4]
    windows_raw = row.time_windows or []
    windows: list[tuple[int, int]] = []
    for item in windows_raw:
        if isinstance(item, dict):
            start = _parse_hhmm(item.get("start", ""), 540)
            end = _parse_hhmm(item.get("end", ""), 1080)
            if end > start:
                windows.append((start, end))
    if not windows:
        windows = [(540, 1080)]
    holidays = row.holidays or []
    return CalendarSpec(
        key=row.key,
        label=row.label,
        weekdays=tuple(sorted(int(w) for w in weekdays)),
        time_windows=tuple(sorted(windows)),
        holidays=frozenset(str(h) for h in holidays),
        hours_per_day=float(row.hours_per_day or 8.0),
        description=row.description,
    )


#: 内置日历种子数据
DEFAULT_CALENDARS: list[dict[str, Any]] = [
    {
        "key": CALENDAR_STANDARD,
        "label": "标准工作日 5×8",
        "description": "周一至周五 09:00-18:00，用于常规任务与服务请求的排期与 SLA 计时",
        "weekdays": [0, 1, 2, 3, 4],
        "time_windows": [{"start": "09:00", "end": "12:00"}, {"start": "13:00", "end": "18:00"}],
        "holidays": [],
        "hours_per_day": 8.0,
        "is_default": True,
    },
    {
        "key": CALENDAR_ONCALL,
        "label": "7×24 值班",
        "description": "全天候连续计时，用于故障事件的响应与解决时限",
        "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "time_windows": [{"start": "00:00", "end": "24:00"}],
        "holidays": [],
        "hours_per_day": 24.0,
        "is_default": False,
    },
    {
        "key": CALENDAR_MAINTENANCE,
        "label": "夜间维护窗口",
        "description": "每日 22:00-次日 06:00，用于变更类任务的实施窗口",
        "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "time_windows": [{"start": "22:00", "end": "24:00"}, {"start": "00:00", "end": "06:00"}],
        "holidays": [],
        "hours_per_day": 8.0,
        "is_default": False,
    },
]


# ---------------------------------------------------------------- 时长计算

def elapsed_working_hours(spec: CalendarSpec, start: datetime, end: datetime) -> float:
    """统计两个**本地墙钟时间**之间落在该日历工作时段内的有效小时数。"""
    if end <= start:
        return 0.0
    total = 0.0
    day = start.date()
    last = end.date()
    guard = 0
    while day <= last and guard < _MAX_SPAN_DAYS:
        guard += 1
        for window_start, window_end in spec.windows_on(day):
            seg_start = max(start, window_start)
            seg_end = min(end, window_end)
            if seg_end > seg_start:
                total += (seg_end - seg_start).total_seconds() / 3600
        day += timedelta(days=1)
    return round(total, 4)


def add_working_hours(spec: CalendarSpec, start: datetime, hours: float) -> datetime:
    """在给定的**本地墙钟时间**之后推算 N 个有效工作小时。"""
    if hours <= 0:
        return start
    remaining = float(hours)
    cursor = start
    guard = 0
    while guard < _MAX_SPAN_DAYS:
        guard += 1
        if cursor.date() > start.date() + timedelta(days=_MAX_SPAN_DAYS):
            break
        windows = spec.windows_on(cursor.date())
        if not windows:
            cursor = datetime.combine(cursor.date() + timedelta(days=1), time(0, 0))
            continue
        advanced = False
        for window_start, window_end in windows:
            if cursor >= window_end:
                continue
            if cursor < window_start:
                cursor = window_start
            available = (window_end - cursor).total_seconds() / 3600
            if available >= remaining:
                return cursor + timedelta(hours=remaining)
            remaining -= available
            cursor = window_end
            advanced = True
        if not advanced:
            cursor = datetime.combine(cursor.date() + timedelta(days=1), time(0, 0))
    return cursor


def working_days_between(spec: CalendarSpec, start: date, end: date) -> int:
    """统计 [start, end] 区间内的工作日天数（含首尾）。"""
    if end < start:
        return 0
    count = 0
    day = start
    guard = 0
    while day <= end and guard < _MAX_SPAN_DAYS:
        guard += 1
        if spec.is_workday(day):
            count += 1
        day += timedelta(days=1)
    return count


def overlap_working_days(spec: CalendarSpec, earlier: date, later: date) -> int:
    """统计 (earlier, later] 区间内的工作日天数——即后者比前者超出多少个工作日。

    用于判断「前置任务预计完成时点」相对「本任务计划开始时点」的**重叠量**：
    重叠量超出缓冲期才算真实冲突（缓冲内的重叠可被吸收）。
    """
    if later <= earlier:
        return 0
    count = 0
    day = earlier + timedelta(days=1)
    guard = 0
    while day <= later and guard < _MAX_SPAN_DAYS:
        guard += 1
        if spec.is_workday(day):
            count += 1
        day += timedelta(days=1)
    return count


def add_working_days(spec: CalendarSpec, start: date, days: float) -> date:
    """从 start 起顺延 N 个工作日（0 表示当天）。"""
    if days <= 0:
        return start
    remaining = int(days)
    cursor = start
    guard = 0
    while guard < _MAX_SPAN_DAYS:
        guard += 1
        if not spec.is_workday(cursor):
            cursor += timedelta(days=1)
            continue
        if remaining <= 0:
            return cursor
        remaining -= 1
        cursor += timedelta(days=1)
    return cursor


def next_working_day(spec: CalendarSpec, day: date) -> date:
    """返回 day 之后（或当天）的第一个工作日。"""
    cursor = day
    guard = 0
    while guard < _MAX_SPAN_DAYS:
        guard += 1
        if spec.is_workday(cursor):
            return cursor
        cursor += timedelta(days=1)
    return cursor


# ---------------------------------------------------------------- 工期推演

def schedule_task(
    spec: CalendarSpec,
    start_date: date,
    duration_days: float,
    predecessors: Iterable[tuple[date | None, str, float]] = (),
) -> ScheduleResult:
    """按日历推演任务的计划窗口。

    predecessors 为 (前置预计完成时点, 依赖类型, 缓冲工作日数) 列表：
    - FS（完成-开始）：本任务开始不得早于前置完成时点
    - SS（开始-开始）：本任务开始不得早于前置开始时点
    - FF（完成-完成）：本任务完成不得早于前置完成时点
    - SF（开始-完成）：本任务完成不得早于前置开始时点

    冲突判定口径：**重叠工作日数 > 缓冲工作日数**才算冲突。
    前置预计完成时点晚于本任务开始时点时，两者重叠的工作日数即「顶推量」；
    缓冲期内的顶推可被吸收，超出才提示冲突。

    冲突以提示形式返回（保留缓冲策略，不自动改写下游日期）。
    """
    conflicts: list[str] = []
    effective_start = start_date

    for pred_at, dep_type, buffer_days in predecessors:
        if pred_at is None:
            continue
        dep_type = (dep_type or "FS").upper()
        buffer_days = max(0.0, float(buffer_days or 0))
        if dep_type in {"FS", "SS"}:
            overlap = overlap_working_days(spec, effective_start, pred_at)
            if overlap > buffer_days:
                conflicts.append(
                    f"依赖冲突：前置任务预计 {pred_at.isoformat()} 完成，"
                    f"本任务计划开始 {effective_start.isoformat()}，"
                    f"重叠 {overlap} 个工作日，超过 {buffer_days:g} 个工作日的缓冲"
                )
                effective_start = pred_at
        elif dep_type in {"FF", "SF"}:
            # 完成类约束在推算完成日时处理
            continue

    effective_start = next_working_day(spec, effective_start)

    if duration_days <= 0:
        # 里程碑或零工期任务：占用当天
        return ScheduleResult(
            start_date=effective_start,
            end_date=effective_start,
            duration_days=0.0,
            conflicts=conflicts,
        )

    end_date = add_working_days(spec, effective_start, duration_days - 1)

    # FF / SF 约束：完成日不得早于前置
    for pred_at, dep_type, buffer_days in predecessors:
        if pred_at is None:
            continue
        dep_type = (dep_type or "FS").upper()
        buffer_days = max(0.0, float(buffer_days or 0))
        if dep_type == "FF":
            earliest_end = add_working_days(spec, pred_at, int(buffer_days))
            if end_date < earliest_end:
                conflicts.append(
                    f"依赖冲突（完成-完成）：前置预计 {pred_at.isoformat()} 完成，"
                    f"本任务计划完成 {end_date.isoformat()} 过早"
                )
                end_date = earliest_end
        elif dep_type == "SF":
            earliest_end = add_working_days(spec, pred_at, int(buffer_days))
            if end_date < earliest_end:
                conflicts.append(
                    f"依赖冲突（开始-完成）：前置预计 {pred_at.isoformat()} 开始，"
                    f"本任务计划完成 {end_date.isoformat()} 过早"
                )
                end_date = earliest_end

    return ScheduleResult(
        start_date=effective_start,
        end_date=end_date,
        duration_days=duration_days,
        conflicts=conflicts,
    )


def resolve_calendar(
    calendars: dict[str, CalendarSpec],
    calendar_key: str | None,
    task_type: str | None = None,
) -> CalendarSpec:
    """按任务绑定日历解析出应使用的日历。

    优先级：任务显式绑定 > 按任务类型的默认约定 > 系统默认日历 > 标准工作日。
    """
    if calendar_key and calendar_key in calendars:
        return calendars[calendar_key]
    if task_type == "incident" and CALENDAR_ONCALL in calendars:
        return calendars[CALENDAR_ONCALL]
    if task_type == "change" and CALENDAR_MAINTENANCE in calendars:
        return calendars[CALENDAR_MAINTENANCE]
    for spec in calendars.values():
        if spec.key == CALENDAR_STANDARD:
            return spec
    if calendars:
        return next(iter(calendars.values()))
    return CalendarSpec(key=CALENDAR_STANDARD, label="标准工作日 5×8")


#: 任务类型 → 默认日历标识
TASK_TYPE_CALENDAR = {
    "incident": CALENDAR_ONCALL,
    "change": CALENDAR_MAINTENANCE,
    "request": CALENDAR_STANDARD,
    "task": CALENDAR_STANDARD,
}
