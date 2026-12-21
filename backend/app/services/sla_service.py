"""SLA 服务级协议计算与 ITIL 业务规则。

参考全球专业实践：
- ITIL 影响面（Impact）× 紧急度（Urgency）矩阵推导优先级（ServiceNow / Jira Service Management 通行做法）
- 响应时限与解决时限分离计时，避免「回了句话就算达标」
- 计时口径可配置：P1 用自然时间连续计时，P2~P4 按工作时段（周一至周五 09:00-18:00）计时
- 阻塞状态暂停计时（等待第三方、等待变更窗口等场景）
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from app.core.config import settings

# ---------------------------------------------------------------- 时间基准

#: 本地时区（用于工作时段计算）。数据库中的 created_at 为 naive UTC，转换后再判断工作时段。
_LOCAL_TZ = datetime.now().astimezone().tzinfo

#: 单次计算最多遍历的天数，防止极端跨度导致长时间循环
_MAX_SPAN_DAYS = 3660


def local_now() -> datetime:
    """当前本地墙钟时间（naive）。"""
    return datetime.now().astimezone().replace(tzinfo=None)


def utc_now() -> datetime:
    """当前 UTC 时间（naive），与数据库 CURRENT_TIMESTAMP 口径一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(dt: datetime | None) -> datetime | None:
    """把数据库存储的 naive UTC 时间转换为本地墙钟时间。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(_LOCAL_TZ).replace(tzinfo=None)
    offset = _LOCAL_TZ.utcoffset(dt)
    return dt + (offset or timedelta(0))


def to_utc(dt: datetime | None) -> datetime | None:
    """把本地墙钟时间转换为数据库存储用的 naive UTC 时间。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    offset = _LOCAL_TZ.utcoffset(dt)
    return dt - (offset or timedelta(0))


# ---------------------------------------------------------------- 工作时段

def is_workday(day: date) -> bool:
    """周一至周五为工作日。"""
    return day.weekday() < 5


def _workday_window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(settings.tasks.business_start_hour, 0))
    end_hour = settings.tasks.business_end_hour
    end = datetime.combine(day, time(0, 0)) + timedelta(hours=end_hour)
    return start, end


def _next_workday_start(dt: datetime) -> datetime:
    day = dt.date() + timedelta(days=1)
    while not is_workday(day):
        day += timedelta(days=1)
    return datetime.combine(day, time(settings.tasks.business_start_hour, 0))


def elapsed_business_minutes(start: datetime, end: datetime) -> int:
    """统计两个**本地墙钟时间**之间的工作时段分钟数（周一至周五的工作窗口内）。"""
    if end <= start:
        return 0
    total = 0.0
    day = start.date()
    last = end.date()
    guard = 0
    while day <= last and guard < _MAX_SPAN_DAYS:
        guard += 1
        if is_workday(day):
            window_start, window_end = _workday_window(day)
            seg_start = max(start, window_start)
            seg_end = min(end, window_end)
            if seg_end > seg_start:
                total += (seg_end - seg_start).total_seconds() / 60
        day += timedelta(days=1)
    return int(total)


def add_business_minutes(start: datetime, minutes: int) -> datetime:
    """在给定的**本地墙钟时间**之后推算 N 分钟（跳过非工作时间）。"""
    if minutes <= 0:
        return start
    remaining = float(minutes)
    cursor = start
    guard = 0
    while guard < _MAX_SPAN_DAYS:
        guard += 1
        day = cursor.date()
        if not is_workday(day):
            cursor = _next_workday_start(cursor)
            continue
        window_start, window_end = _workday_window(day)
        if cursor < window_start:
            cursor = window_start
        if cursor >= window_end:
            cursor = _next_workday_start(cursor)
            continue
        available = (window_end - cursor).total_seconds() / 60
        if available >= remaining:
            return cursor + timedelta(minutes=remaining)
        remaining -= available
        cursor = _next_workday_start(cursor)
    return cursor


def elapsed_minutes(start: datetime, end: datetime, business_only: bool) -> int:
    """计算两个时间点之间的分钟数（输入为 naive UTC，与数据库存储口径一致）。

    business_only=True 时只统计工作时段内的分钟数（用于 P2~P4 的工作时间口径）。
    """
    if end <= start:
        return 0
    if not business_only:
        return int((end - start).total_seconds() // 60)
    local_start = to_local(start)
    local_end = to_local(end)
    if local_start is None or local_end is None:
        return 0
    return elapsed_business_minutes(local_start, local_end)


def add_minutes(start: datetime, minutes: int, business_only: bool) -> datetime:
    """在给定时间点之后推算 N 分钟后的时间点。

    输入与输出均为 naive UTC，与数据库存储口径一致。
    """
    if minutes <= 0:
        return start
    if not business_only:
        return start + timedelta(minutes=minutes)
    local_start = to_local(start)
    if local_start is None:
        return start
    result = add_business_minutes(local_start, minutes)
    return to_utc(result) or result


# ---------------------------------------------------------------- 业务规则常量

#: 优先级取值（沿用既有 low/medium/high/urgent 数值，语义对齐 ITIL P4~P1）
PRIORITY_LEVELS = ["urgent", "high", "medium", "low"]

PRIORITY_LABELS = {
    "urgent": "P1 紧急",
    "high": "P2 高",
    "medium": "P3 中",
    "low": "P4 低",
}

#: 影响面（数值越大影响越广）
IMPACT_LEVELS = {
    3: "全公司 / 核心业务",
    2: "一个团队 / 部门",
    1: "单人 / 局部",
}

#: 紧急度（数值越大越紧急）
URGENCY_LEVELS = {
    3: "无绕行方案且随时间恶化",
    2: "功能降级但有绕行方案",
    1: "仅带来不便",
}

#: ITIL 影响面 × 紧急度 → 优先级 推导矩阵
PRIORITY_MATRIX: dict[int, dict[int, str]] = {
    3: {3: "urgent", 2: "high", 1: "medium"},
    2: {3: "high", 2: "medium", 1: "low"},
    1: {3: "medium", 2: "low", 1: "low"},
}

#: 任务类型（ITIL 事件 / 请求 / 变更 / 常规任务）
TASK_TYPES = {
    "incident": "故障事件",
    "request": "服务请求",
    "change": "变更",
    "task": "任务",
}

#: 进度记录类型
ENTRY_TYPES = {
    "progress": "进度更新",
    "status": "状态流转",
    "note": "工作笔记",
}

#: 合法状态流转矩阵（参照 Jira 工作流 / 看板列约束）
TASK_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"in_progress", "blocked", "done"},
    "in_progress": {"pending", "blocked", "done"},
    "blocked": {"pending", "in_progress"},
    "done": {"in_progress"},
}

#: 默认 SLA 策略（业界基线，可在「系统管理」中调整）
DEFAULT_SLA_POLICIES: list[dict[str, Any]] = [
    {
        "priority": "urgent",
        "label": "P1 紧急",
        "response_minutes": 15,
        "resolution_minutes": 240,
        "business_hours_only": False,
        "description": "核心业务中断且无绕行方案：15 分钟内响应，4 小时内解决，按自然时间计时",
    },
    {
        "priority": "high",
        "label": "P2 高",
        "response_minutes": 30,
        "resolution_minutes": 480,
        "business_hours_only": True,
        "description": "重要功能不可用但有临时绕行方案：30 分钟内响应，8 工作小时内解决",
    },
    {
        "priority": "medium",
        "label": "P3 中",
        "response_minutes": 240,
        "resolution_minutes": 1440,
        "business_hours_only": True,
        "description": "功能异常但业务可继续：4 工作小时内响应，3 工作日内解决",
    },
    {
        "priority": "low",
        "label": "P4 低",
        "response_minutes": 480,
        "resolution_minutes": 2400,
        "business_hours_only": True,
        "description": "咨询、建议与体验优化类：1 工作日内响应，5 工作日内解决",
    },
]


def derive_priority(impact: int | None, urgency: int | None) -> str | None:
    """按 ITIL 影响面×紧急度矩阵推导优先级；任一维度缺失时返回 None。"""
    if impact is None or urgency is None:
        return None
    row = PRIORITY_MATRIX.get(impact)
    if row is None:
        return None
    return row.get(urgency)


def allowed_transitions(status: str) -> list[str]:
    """列出当前状态允许流转到的目标状态。"""
    return sorted(TASK_TRANSITIONS.get(status, set()))


def can_transition(current: str, target: str) -> bool:
    """判断状态流转是否合法（相同状态视为幂等更新，恒允许）。"""
    if current == target:
        return True
    return target in TASK_TRANSITIONS.get(current, set())


# ---------------------------------------------------------------- SLA 计算

def _paused_minutes(policy: Any, task: Any, now: datetime) -> int:
    """累计暂停时长（阻塞期间不计入 SLA 计时）。"""
    total = int(task.sla_paused_minutes or 0)
    if task.sla_paused_at:
        total += elapsed_minutes(task.sla_paused_at, now, policy.business_hours_only)
    return total


def compute_sla(task: Any, policy: Any, now: datetime | None = None) -> dict[str, Any]:
    """计算任务的 SLA 状态。

    返回响应时限与解决时限的已用时长、剩余分钟数、达成与超期标记，以及整体状态标签。
    """
    now = now or utc_now()
    created = task.created_at or now
    business_only = bool(policy.business_hours_only)
    paused = _paused_minutes(policy, task, now)

    # 响应时限：以「首次有效响应」为终点；未响应时以当前时刻为参照
    if task.first_responded_at:
        response_elapsed = elapsed_minutes(created, task.first_responded_at, business_only)
        response_met = response_elapsed <= policy.response_minutes
        response_remaining = policy.response_minutes - response_elapsed
        response_breached = not response_met
        response_percent = round(
            min(response_elapsed / policy.response_minutes * 100, 999) if policy.response_minutes else 0, 1
        )
    else:
        response_elapsed = max(0, elapsed_minutes(created, now, business_only) - paused)
        response_met = None
        response_remaining = policy.response_minutes - response_elapsed
        response_breached = response_remaining < 0
        response_percent = round(
            min(response_elapsed / policy.response_minutes * 100, 999) if policy.response_minutes else 0, 1
        )

    # 解决时限：以「流转到已完成」为终点
    if task.status == "done":
        resolution_elapsed = max(0, elapsed_minutes(created, task.updated_at or now, business_only) - paused)
        resolution_met = resolution_elapsed <= policy.resolution_minutes
        resolution_remaining = policy.resolution_minutes - resolution_elapsed
        resolution_breached = not resolution_met
    else:
        resolution_elapsed = max(0, elapsed_minutes(created, now, business_only) - paused)
        resolution_met = None
        resolution_remaining = policy.resolution_minutes - resolution_elapsed
        resolution_breached = resolution_remaining < 0
    resolution_percent = round(
        min(resolution_elapsed / policy.resolution_minutes * 100, 999) if policy.resolution_minutes else 0, 1
    )

    # 整体状态：超期 > 已达成 > 临期 > 正常
    if response_breached or resolution_breached:
        status = "breached"
    elif task.status == "done":
        status = "met"
    elif resolution_remaining < policy.resolution_minutes * settings.tasks.sla_resolution_warning_ratio:
        status = "warning"
    else:
        status = "ok"

    return {
        "status": status,
        "priority": policy.priority,
        "priority_label": policy.label,
        "response_minutes": policy.response_minutes,
        "resolution_minutes": policy.resolution_minutes,
        "business_hours_only": business_only,
        "response_elapsed_minutes": response_elapsed,
        "response_remaining_minutes": response_remaining,
        "response_met": response_met,
        "response_breached": response_breached,
        "response_percent": response_percent,
        "resolution_elapsed_minutes": resolution_elapsed,
        "resolution_remaining_minutes": resolution_remaining,
        "resolution_met": resolution_met,
        "resolution_breached": resolution_breached,
        "resolution_percent": resolution_percent,
        "paused_minutes": paused,
        "paused": task.sla_paused_at is not None,
    }
