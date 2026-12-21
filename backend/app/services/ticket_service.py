"""IT 工单服务：CRUD、时间冲突、智能派单、并行聚合与 AI 复杂度分析。"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.core.logging import logger
from app.models.auth import User
from app.models.tasks import ModulePublication
from app.models.tickets import ItTicket
from app.schemas.tickets import (
    GUEST_REPORTER_USERNAME,
    IT_TICKET_MODULE_KEY,
    IT_TICKET_PUBLIC_TITLE,
    _parse_related_ids,
    GuestTicketCreate,
    GuestTicketReceipt,
    PublicTicketBoardOut,
    PublicTicketOut,
    TicketActionOut,
    TicketAssignResult,
    TicketAssignee,
    TicketComplexityOut,
    TicketCreate,
    TicketOut,
    TicketQuickWindowOut,
    TicketUpdate,
)
from app.security.passwords import hash_password
from app.services import ai_service

ACTIVE_STATUSES = ("pending", "assigned", "in_progress")
CLOSED_STATUSES = ("done", "cancelled")
SUSPENDED_STATUS = "suspended"
NON_BUSY_STATUSES = (*CLOSED_STATUSES, SUSPENDED_STATUS)
LEVELS = ("low", "medium", "high", "critical")
ACTION_TYPES = (
    "set_urgency", "set_estimated_minutes", "adjust_window", "append_description",
    "link_tickets", "suspend", "resume",
)
ACTION_LABELS = {
    "set_urgency": "调整紧急度",
    "set_estimated_minutes": "调整预估工时",
    "adjust_window": "调整计划时间窗",
    "append_description": "补充工单描述",
    "link_tickets": "关联工单",
    "suspend": "挂起工单",
    "resume": "恢复工单",
}
_INVALID = object()


def _utc_now() -> datetime:
    """当前 UTC 时间（naive），与 SQLite 中存储口径一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_utc(value: datetime | None) -> datetime | None:
    """入参统一为 naive UTC，避免 SQLite 读写时 aware/naive 混用。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _validate_window(start: datetime | None, end: datetime | None) -> None:
    if start is None or end is None or end <= start:
        raise ConflictError("end_at 必须晚于 start_at")


def _display_name(user: User | None) -> str | None:
    if user is None:
        return None
    return user.display_name or user.username


def ensure_not_suspended(ticket: ItTicket, action: str = "操作") -> None:
    """挂起工单不参与派单、负载与完成流程，需先恢复。"""
    if ticket.status == SUSPENDED_STATUS:
        raise ConflictError(f"工单已挂起，请先恢复后再{action}")


def _validate_related_ids(
    db: Session, ids: Any, exclude_id: int | None = None
) -> list[int]:
    """校验关联工单存在且非自身；去重并保持传入顺序。"""
    if ids is None:
        return []
    if isinstance(ids, (str, bytes)) or not isinstance(ids, (list, tuple, set)):
        raise ConflictError("关联工单 ID 必须是数组")
    result: list[int] = []
    seen: set[int] = set()
    for raw in ids:
        if isinstance(raw, bool):
            raise ConflictError("关联工单 ID 非法")
        try:
            related_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise ConflictError("关联工单 ID 非法") from exc
        if related_id == exclude_id:
            raise ConflictError("不能关联工单自身")
        if related_id in seen:
            continue
        if db.get(ItTicket, related_id) is None:
            raise ConflictError(f"关联工单 {related_id} 不存在")
        seen.add(related_id)
        result.append(related_id)
    return result


def _dump_related_ids(ids: list[int]) -> str:
    return json.dumps(ids, ensure_ascii=False)


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _to_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


def _parse_adjust_window(value: Any) -> tuple[datetime, datetime] | None:
    if not isinstance(value, dict):
        return None
    start = _parse_iso(value.get("start_at"))
    end = _parse_iso(value.get("end_at"))
    if start is None or end is None or end <= start:
        return None
    return start, end


def _validate_action_value(
    db: Session, ticket: ItTicket, action_type: str, value: Any
) -> Any:
    """返回规范化后的值；非法时返回 _INVALID 哨兵。"""
    if action_type == "set_urgency":
        normalized = str(value).strip().lower() if isinstance(value, str) else value
        return normalized if normalized in LEVELS else _INVALID
    if action_type == "set_estimated_minutes":
        if isinstance(value, bool):
            return _INVALID
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value.strip())
        if isinstance(value, int) and 1 <= value <= 10080:
            return value
        return _INVALID
    if action_type == "adjust_window":
        window = _parse_adjust_window(value)
        return window if window is not None else _INVALID
    if action_type == "append_description":
        return value if isinstance(value, str) and value.strip() else _INVALID
    if action_type == "link_tickets":
        try:
            return _validate_related_ids(db, value, exclude_id=ticket.id)
        except ConflictError:
            return _INVALID
    if action_type in ("suspend", "resume"):
        return None
    return _INVALID


def _normalize_action(
    db: Session | None,
    ticket: ItTicket | None,
    raw: Any,
    *,
    strict: bool = False,
) -> TicketActionOut | None:
    """将 AI/请求中的动作归一化；非法项在宽松模式丢弃，严格模式抛 409。"""
    if isinstance(raw, TicketActionOut):
        data = raw.model_dump()
    elif isinstance(raw, dict):
        data = dict(raw)
    else:
        if strict:
            raise ConflictError("工单动作必须是对象")
        return None

    action_type = str(data.get("type") or "").strip()
    label = str(data.get("label") or "").strip()[:120]
    reason = str(data.get("reason") or "").strip()[:300]
    if action_type not in ACTION_TYPES:
        if strict:
            raise ConflictError(f"不支持的工单动作：{action_type or '(空)'}")
        return None
    label = label or ACTION_LABELS[action_type]

    if db is None or ticket is None:
        # 纯解析场景（无会话）只做结构校验，引用类动作由调用方落库时复查。
        if action_type in ("set_urgency", "set_estimated_minutes", "adjust_window", "append_description"):
            value = _validate_action_value(db, ticket, action_type, data.get("value"))
        elif action_type == "link_tickets":
            raw_ids = data.get("value")
            value = raw_ids if isinstance(raw_ids, (list, tuple)) else _INVALID
        else:
            value = None
    else:
        value = _validate_action_value(db, ticket, action_type, data.get("value"))

    if value is _INVALID:
        if strict:
            raise ConflictError(f"动作「{label}」的参数不合法")
        return None

    if action_type == "adjust_window" and isinstance(value, tuple):
        value = {"start_at": value[0].isoformat(), "end_at": value[1].isoformat()}
    return TicketActionOut(type=action_type, label=label, value=value, reason=reason)


# ---------------------------------------------------------------- 查询与序列化

def get_ticket(db: Session, ticket_id: int) -> ItTicket:
    ticket = db.get(ItTicket, ticket_id)
    if ticket is None:
        raise NotFoundError("工单不存在")
    return ticket


def to_out(db: Session, ticket: ItTicket) -> TicketOut:
    data = TicketOut.model_validate(ticket).model_dump()
    assignee = db.get(User, ticket.assigned_to_id) if ticket.assigned_to_id else None
    creator = db.get(User, ticket.created_by_id) if ticket.created_by_id else None
    data["assigned_to_name"] = _display_name(assignee)
    data["created_by_name"] = _display_name(creator)
    return TicketOut.model_validate(data)


def list_tickets(
    db: Session,
    status: str | None = None,
    urgency: str | None = None,
    assignee_id: int | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[TicketOut]:
    """工单列表；传入 start/end 时按「与区间有重叠」筛选。"""
    stmt = select(ItTicket)
    if status:
        stmt = stmt.where(ItTicket.status == status)
    if urgency:
        stmt = stmt.where(ItTicket.urgency == urgency)
    if assignee_id is not None:
        stmt = stmt.where(ItTicket.assigned_to_id == assignee_id)
    start_utc = _to_utc(start)
    end_utc = _to_utc(end)
    if start_utc is not None and end_utc is not None:
        _validate_window(start_utc, end_utc)
        stmt = stmt.where(ItTicket.start_at < end_utc, ItTicket.end_at > start_utc)
    elif start_utc is not None:
        stmt = stmt.where(ItTicket.end_at > start_utc)
    elif end_utc is not None:
        stmt = stmt.where(ItTicket.start_at < end_utc)
    rows = db.scalars(stmt.order_by(ItTicket.start_at, ItTicket.id)).all()
    return [to_out(db, row) for row in rows]


# ---------------------------------------------------------------- 增删改

def generate_code(db: Session) -> str:
    """生成递增工单号 TK-0001；并发冲突由 create_ticket 的重试兜底。"""
    codes = db.scalars(select(ItTicket.code).where(ItTicket.code.like("TK-%"))).all()
    maximum = 0
    for code in codes:
        suffix = str(code).split("-", 1)[-1]
        if suffix.isdigit():
            maximum = max(maximum, int(suffix))
    return f"TK-{maximum + 1:04d}"


def create_ticket(db: Session, payload: TicketCreate, user_id: int) -> ItTicket:
    start = _to_utc(payload.start_at)
    end = _to_utc(payload.end_at)
    _validate_window(start, end)
    related_ids = _validate_related_ids(db, payload.related_ticket_ids)
    for attempt in range(5):
        ticket = ItTicket(
            code=generate_code(db),
            title=payload.title.strip(),
            description=payload.description,
            requester=payload.requester,
            urgency=payload.urgency,
            status="pending",
            start_at=start,
            end_at=end,
            assigned_to_id=None,  # 未指派时作为排期计划存在，智能派单再检查冲突
            merge_group=payload.merge_group or None,
            related_ticket_ids=_dump_related_ids(related_ids),
            estimated_minutes=payload.estimated_minutes,
            created_by_id=user_id,
        )
        db.add(ticket)
        try:
            db.flush()
            return ticket
        except IntegrityError as exc:
            db.rollback()
            if attempt == 4:
                raise ConflictError("工单号生成失败，请稍后重试") from exc
    raise ConflictError("工单号生成失败，请稍后重试")


def update_ticket(db: Session, ticket_id: int, payload: TicketUpdate) -> ItTicket:
    ticket = get_ticket(db, ticket_id)
    data = payload.model_dump(exclude_unset=True)
    assignment = data.pop("assigned_to_id", _INVALID)
    for field in ("start_at", "end_at"):
        if field in data:
            data[field] = _to_utc(data[field])
    _validate_window(data.get("start_at", ticket.start_at), data.get("end_at", ticket.end_at))
    if isinstance(data.get("title"), str):
        data["title"] = data["title"].strip()
    if "related_ticket_ids" in data:
        data["related_ticket_ids"] = _dump_related_ids(
            _validate_related_ids(db, data["related_ticket_ids"], exclude_id=ticket.id)
        )
    for field, value in data.items():
        setattr(ticket, field, value)
    if assignment is not _INVALID:
        if assignment is None:
            ticket.assigned_to_id = None
            if ticket.status == "assigned":
                ticket.status = "pending"
        else:
            assignee = db.get(User, int(assignment))
            if assignee is None or not assignee.is_active:
                raise ConflictError("指派人员不存在或已停用")
            _enqueue_for_assignee(db, ticket, assignee)
    db.flush()
    return ticket


def delete_ticket(db: Session, ticket_id: int) -> None:
    ticket = get_ticket(db, ticket_id)
    db.delete(ticket)
    db.flush()


def complete_ticket(db: Session, ticket_id: int, actual_minutes: int | None = None) -> ItTicket:
    ticket = get_ticket(db, ticket_id)
    ensure_not_suspended(ticket, "完成")
    if ticket.status in CLOSED_STATUSES:
        raise ConflictError("工单已完成或已取消")
    now = _utc_now()
    ticket.status = "done"
    ticket.completed_at = now
    if actual_minutes is None:
        delta = now - ticket.start_at
        ticket.actual_minutes = max(0, int(delta.total_seconds() // 60))
    else:
        ticket.actual_minutes = actual_minutes
    db.flush()
    return ticket


def _set_suspended(ticket: ItTicket, suspended: bool) -> ItTicket:
    """挂起保留负责人与原计划时间；恢复时由负责人决定回到 assigned/pending。"""
    if suspended:
        ticket.status = SUSPENDED_STATUS
    elif ticket.status == SUSPENDED_STATUS:
        ticket.status = "assigned" if ticket.assigned_to_id else "pending"
    return ticket


def suspend_ticket(db: Session, ticket_id: int) -> ItTicket:
    ticket = get_ticket(db, ticket_id)
    _set_suspended(ticket, True)
    db.flush()
    return ticket


def resume_ticket(db: Session, ticket_id: int) -> ItTicket:
    ticket = get_ticket(db, ticket_id)
    _set_suspended(ticket, False)
    db.flush()
    return ticket


# ---------------------------------------------------------------- 冲突检测

def find_conflicts(
    db: Session,
    start_at: datetime,
    end_at: datetime,
    assignee_id: int | None,
    exclude_id: int | None = None,
    merge_group: str | None = None,
) -> list[ItTicket]:
    """同人、未完成、时段重叠的工单；同组并行工单不算冲突。"""
    if assignee_id is None:
        return []
    start = _to_utc(start_at)
    end = _to_utc(end_at)
    _validate_window(start, end)
    stmt = select(ItTicket).where(
        ItTicket.assigned_to_id == assignee_id,
        ItTicket.status.notin_(NON_BUSY_STATUSES),
        ItTicket.start_at < end,
        ItTicket.end_at > start,
    )
    if exclude_id is not None:
        stmt = stmt.where(ItTicket.id != exclude_id)
    rows = list(db.scalars(stmt).all())
    if merge_group:
        rows = [row for row in rows if not (row.merge_group and row.merge_group == merge_group)]
    return rows


# ---------------------------------------------------------------- 派单

def list_assignees(db: Session) -> list[TicketAssignee]:
    """在职人员负载与权重：完成数越高、平均耗时越短，权重越高。"""
    users = db.scalars(
        select(User).where(
            User.is_active.is_(True),
            User.username != GUEST_REPORTER_USERNAME,
        ).order_by(User.id)
    ).all()
    tickets = db.scalars(select(ItTicket)).all()
    by_user: dict[int, list[ItTicket]] = {}
    for ticket in tickets:
        # 挂起工单不占用执行人时间窗，也不计入负载/平均耗时。
        if ticket.status == SUSPENDED_STATUS:
            continue
        if ticket.assigned_to_id is not None:
            by_user.setdefault(ticket.assigned_to_id, []).append(ticket)

    result: list[TicketAssignee] = []
    for user in users:
        items = by_user.get(user.id, [])
        active_count = sum(1 for item in items if item.status in ACTIVE_STATUSES)
        completed_count = sum(1 for item in items if item.status == "done")
        durations = [
            float(item.actual_minutes if item.actual_minutes is not None else item.estimated_minutes or 60)
            for item in items
        ]
        avg_minutes = round(sum(durations) / len(durations), 1) if durations else 0.0
        # 无历史数据时给中性速度分，避免新人因 avg=0 被过度偏爱。
        speed_score = 1.0 - min(avg_minutes, 480.0) / 480.0 if avg_minutes > 0 else 0.5
        completion_score = completed_count / (completed_count + 2.0)
        weight = round(1.0 + 2.0 * completion_score + speed_score, 3)
        result.append(
            TicketAssignee(
                id=user.id,
                username=user.username,
                display_name=user.display_name or user.username,
                active_ticket_count=active_count,
                completed_count=completed_count,
                avg_minutes=avg_minutes,
                weight=weight,
            )
        )
    result.sort(key=lambda item: (-item.weight, item.active_ticket_count, item.id))
    return result


def _queue_active_tickets(
    db: Session, ticket: ItTicket, assignee_id: int
) -> list[ItTicket]:
    stmt = select(ItTicket).where(
        ItTicket.assigned_to_id == assignee_id,
        ItTicket.status.notin_(NON_BUSY_STATUSES),
        ItTicket.id != ticket.id,
    ).order_by(ItTicket.start_at, ItTicket.id)
    rows = list(db.scalars(stmt))
    if ticket.merge_group:
        rows = [
            row for row in rows
            if not (row.merge_group and row.merge_group == ticket.merge_group)
        ]
    return rows


def _enqueue_for_assignee(
    db: Session, ticket: ItTicket, assignee: User
) -> tuple[bool, int]:
    """把工单放入工程师队列；冲突时顺延到当前队列末尾。"""
    active = _queue_active_tickets(db, ticket, assignee.id)
    queue_position = len(active) + 1
    queued = False
    if active:
        last_end = max(row.end_at for row in active)
        duration = ticket.end_at - ticket.start_at
        new_start = max(ticket.start_at, last_end)
        if new_start > ticket.start_at:
            ticket.start_at = new_start
            ticket.end_at = new_start + duration
            queued = True
    ticket.assigned_to_id = assignee.id
    if ticket.status == "pending":
        ticket.status = "assigned"
    return queued, queue_position


def assign_to_assignee(
    db: Session, ticket_id: int, assignee_id: int
) -> TicketAssignResult:
    """手动指派：允许指定任意在职工程师，冲突时自动进入其队列。"""
    ticket = get_ticket(db, ticket_id)
    ensure_not_suspended(ticket, "派单")
    if ticket.status in CLOSED_STATUSES:
        raise ConflictError("已完成或已取消的工单不能指派")
    assignee = db.get(User, assignee_id)
    if assignee is None or not assignee.is_active:
        raise ConflictError("指派人员不存在或已停用")

    queued, queue_position = _enqueue_for_assignee(db, ticket, assignee)
    db.flush()
    assignee_name = _display_name(assignee) or assignee.username
    if queued:
        reason = (
            f"已加入 {assignee_name} 的队列第 {queue_position} 位，"
            f"顺延至 {ticket.start_at:%Y-%m-%d %H:%M} 至 {ticket.end_at:%Y-%m-%d %H:%M}"
        )
    elif queue_position > 1:
        reason = f"已指派给 {assignee_name}（队列第 {queue_position} 位，时间窗无需顺延）"
    else:
        reason = f"已指派给 {assignee_name}"
    return TicketAssignResult(
        ticket=to_out(db, ticket),
        assigned_to_name=assignee_name,
        reason=reason,
        queued=queued,
        queue_position=queue_position,
    )


def auto_assign(
    db: Session, ticket_id: int | None = None, only_pending: bool = True
) -> list[TicketAssignResult]:
    """单条或批量智能派单：跳过冲突人员，并抑制批量派单集中到同一人。"""
    if ticket_id is not None:
        ticket = get_ticket(db, ticket_id)
        ensure_not_suspended(ticket, "派单")
        tickets = [ticket]
    else:
        stmt = select(ItTicket).where(
            ItTicket.assigned_to_id.is_(None),
            ItTicket.status != SUSPENDED_STATUS,
        )
        if only_pending:
            stmt = stmt.where(ItTicket.status == "pending")
        tickets = list(db.scalars(stmt.order_by(ItTicket.start_at, ItTicket.id)).all())
    if not tickets:
        return []

    assignees = list_assignees(db)
    if not assignees:
        raise ConflictError("没有可派单的在职人员，请先启用或新增人员账号")

    batch_counts: dict[int, int] = {assignee.id: 0 for assignee in assignees}
    results: list[TicketAssignResult] = []
    for ticket in tickets:
        candidates: list[tuple[float, int, int, int, TicketAssignee]] = []
        for assignee in assignees:
            if find_conflicts(
                db, ticket.start_at, ticket.end_at, assignee.id,
                exclude_id=ticket.id, merge_group=ticket.merge_group,
            ):
                continue
            score = (
                assignee.weight
                - 0.25 * assignee.active_ticket_count
                - 0.002 * assignee.avg_minutes
                - 1.5 * batch_counts[assignee.id]
            )
            candidates.append(
                (score, -batch_counts[assignee.id], -assignee.active_ticket_count, assignee.id, assignee)
            )
        if not candidates:
            raise ConflictError(
                f"工单 {ticket.code} 在 {ticket.start_at:%Y-%m-%d %H:%M} 至 {ticket.end_at:%H:%M} "
                "没有可用人员：所有在职人员均存在时间冲突"
            )
        candidates.sort(reverse=True)
        chosen = candidates[0][4]
        ticket.assigned_to_id = chosen.id
        if ticket.status == "pending":
            ticket.status = "assigned"
        batch_counts[chosen.id] += 1
        results.append(
            TicketAssignResult(
                ticket=to_out(db, ticket),
                assigned_to_name=chosen.display_name,
                reason=(
                    f"智能派单：权重 {chosen.weight}，活跃 {chosen.active_ticket_count}，"
                    f"平均耗时 {chosen.avg_minutes} 分钟，本批已派 {batch_counts[chosen.id] - 1} 单"
                ),
            )
        )
    db.flush()
    return results


# ---------------------------------------------------------------- 并行聚合

def set_merge_group(db: Session, ticket_ids: list[int]) -> str:
    ids = list(dict.fromkeys(int(item) for item in ticket_ids))
    if not ids:
        raise ConflictError("请选择要聚合的工单")
    tickets = [get_ticket(db, ticket_id) for ticket_id in ids]
    prefix = f"AGG-{date.today():%Y%m%d}-"
    codes = db.scalars(select(ItTicket.merge_group).where(ItTicket.merge_group.like(prefix + "%"))).all()
    maximum = 0
    for code in codes:
        suffix = str(code or "").rsplit("-", 1)[-1]
        if suffix.isdigit():
            maximum = max(maximum, int(suffix))
    group = f"{prefix}{maximum + 1:04d}"
    for ticket in tickets:
        ticket.merge_group = group
    db.flush()
    return group


def clear_merge_group(db: Session, ticket_id: int) -> ItTicket:
    ticket = get_ticket(db, ticket_id)
    ticket.merge_group = None
    db.flush()
    return ticket


# ---------------------------------------------------------------- 复杂度分析

def _parse_ai_complexity(
    text: Any, db: Session | None = None, ticket: ItTicket | None = None
) -> TicketComplexityOut:
    answer = str(text or "").strip()
    if answer.startswith("```"):
        answer = re.sub(r"^```(?:json)?\s*", "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\s*```$", "", answer)
    start = answer.find("{")
    end = answer.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI 未返回 JSON 对象")
    data = json.loads(answer[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("AI 返回的 JSON 不是对象")
    level = str(data.get("level") or "").strip().lower()
    if level not in LEVELS:
        raise ValueError("AI 返回的 level 非法")
    score = max(0, min(100, int(data.get("score") or 0)))
    raw_factors = data.get("factors") or []
    if not isinstance(raw_factors, list):
        raise ValueError("AI 返回的 factors 不是数组")
    factors = [str(item).strip()[:120] for item in raw_factors if str(item).strip()][:6]
    suggestion = str(data.get("suggestion") or "").strip()[:1000]
    # actions 缺失兼容为空；单项非法只丢弃该项，不影响整体分析。
    raw_actions = data.get("actions")
    actions: list[TicketActionOut] = []
    if isinstance(raw_actions, list):
        for raw in raw_actions:
            action = _normalize_action(db, ticket, raw)
            if action is not None:
                actions.append(action)
    return TicketComplexityOut(
        level=level,
        score=score,
        factors=factors,
        suggestion=suggestion or "建议按常规流程安排处理。",
        source="ai",
        actions=actions,
    )


def _suggest_related_ids(db: Session, ticket: ItTicket) -> list[int]:
    """简单关联规则：标题关键词/报障人相近优先，其次最近的其他工单。"""
    existing: set[int] = set()
    if ticket.related_ticket_ids:
        try:
            loaded = json.loads(ticket.related_ticket_ids)
            if isinstance(loaded, list):
                existing = {int(item) for item in loaded}
        except (ValueError, TypeError):
            existing = set()
    rows = list(db.scalars(
        select(ItTicket).where(ItTicket.id != ticket.id).order_by(ItTicket.id.desc()).limit(50)
    ).all())
    rows = [row for row in rows if row.id not in existing]
    if not rows:
        return []

    keywords = {
        ticket.title[index:index + 2]
        for index in range(len(ticket.title) - 1)
        if ticket.title[index:index + 2].strip()
    }
    keywords.update(part for part in re.split(r"\W+", ticket.title, flags=re.UNICODE) if len(part) >= 2)
    scored: list[tuple[int, int]] = []
    for row in rows:
        score = sum(1 for word in keywords if word and word in (row.title or ""))
        if ticket.requester and row.requester == ticket.requester:
            score += 2
        if score:
            scored.append((score, row.id))
    if not scored:
        scored = [(0, row.id) for row in rows[:3]]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[1] for item in scored[:3]]


def _rule_complexity(
    db: Session | ItTicket | None, ticket: ItTicket | None = None
) -> TicketComplexityOut:
    """无 AI 时的确定性规则评估，并给出可直接应用的具体动作。

    兼容旧的单参数调用 ``_rule_complexity(ticket)``；无会话时跳过关联工单建议。
    """
    if isinstance(db, ItTicket):
        ticket, db = db, None
    if ticket is None:
        raise ValueError("缺少工单对象")
    score = 0
    factors: list[str] = []
    urgency = ticket.urgency
    if urgency == "critical":
        score += 30
        factors.append("紧急度 critical")
    elif urgency == "high":
        score += 20
        factors.append("紧急度 high")
    elif urgency == "medium":
        score += 10

    minutes = ticket.estimated_minutes or 60
    if minutes > 480:
        score += 25
        factors.append("预计工时超过 8 小时")
    elif minutes > 240:
        score += 15
        factors.append("预计工时超过 4 小时")
    elif minutes > 120:
        score += 8
        factors.append("预计工时超过 2 小时")

    description_length = len(ticket.description or "")
    if description_length > 800:
        score += 15
        factors.append("描述内容详细")
    elif description_length > 300:
        score += 8
        factors.append("描述内容较多")

    if ticket.merge_group:
        score += 10
        factors.append("属于并行聚合工单组")

    span_minutes = (_to_utc(ticket.end_at) - _to_utc(ticket.start_at)).total_seconds() / 60
    if span_minutes > 720:
        score += 10
        factors.append("时间跨度超过 12 小时")
    elif span_minutes > 240:
        score += 5
        factors.append("时间跨度超过 4 小时")

    if urgency == "critical":
        score = max(score, 75)
    elif urgency == "high":
        score = max(score, 50)
    score = max(0, min(100, score))
    level = "critical" if score >= 75 else "high" if score >= 50 else "medium" if score >= 25 else "low"
    suggestions = {
        "critical": "建议立即指派资深工程师并准备回滚方案。",
        "high": "建议优先安排有经验的工程师，提前确认依赖项。",
        "medium": "建议按排期执行，开工前核对影响范围。",
        "low": "常规工单，按计划处理即可。",
    }
    if not factors:
        factors.append("无显著复杂因素")

    actions: list[TicketActionOut] = []
    if description_length < 20:
        actions.append(TicketActionOut(
            type="append_description",
            label=ACTION_LABELS["append_description"],
            value="请补充故障现象、影响范围、复现步骤与期望完成时间。",
            reason="工单描述过短，影响派单与处理效率",
        ))
    if span_minutes > 3 * minutes and span_minutes > 240:
        start = _to_utc(ticket.start_at)
        end = start + timedelta(minutes=max(minutes, 30))
        actions.append(TicketActionOut(
            type="adjust_window",
            label=ACTION_LABELS["adjust_window"],
            value={"start_at": start.isoformat(), "end_at": end.isoformat()},
            reason="计划时间窗远大于预估工时，建议收紧",
        ))
    if level in ("high", "critical"):
        actions.append(TicketActionOut(
            type="set_urgency",
            label=ACTION_LABELS["set_urgency"],
            value=level,
            reason=f"复杂度评估为 {level}",
        ))
    related_ids = _suggest_related_ids(db, ticket) if db is not None else []
    if related_ids:
        actions.append(TicketActionOut(
            type="link_tickets",
            label=ACTION_LABELS["link_tickets"],
            value=related_ids,
            reason="存在标题/报障人相近或最近的其他工单，建议关联",
        ))
    return TicketComplexityOut(
        level=level, score=score, factors=factors, suggestion=suggestions[level],
        source="rule", actions=actions,
    )


def analyze_complexity(db: Session, ticket: ItTicket | int, user: User | None = None) -> TicketComplexityOut:
    """优先走 AI 结构化分析；任何异常一律降级为规则分析。"""
    if isinstance(ticket, int):
        ticket = get_ticket(db, ticket)
    result: TicketComplexityOut | None = None
    try:
        config = ai_service.get_effective_config()
        if bool(config.get("enabled")):
            api_key = ai_service.get_api_key(config)
            if api_key:
                context = {
                    "code": ticket.code,
                    "title": ticket.title,
                    "description": ticket.description or "",
                    "requester": ticket.requester or "",
                    "urgency": ticket.urgency,
                    "estimated_minutes": ticket.estimated_minutes,
                    "start_at": str(ticket.start_at),
                    "end_at": str(ticket.end_at),
                    "merge_group": ticket.merge_group,
                    "creator": user.username if user else None,
                }
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "你是 IT 工单复杂度评估助手。只返回 JSON 对象，字段为 "
                            "level(low/medium/high/critical)、score(0-100 整数)、"
                            "factors(字符串数组)、suggestion(字符串)、"
                            "actions(对象数组，可为空)。每个 action 含 "
                            "type/label/value/reason，type 仅允许 "
                            "set_urgency、set_estimated_minutes、adjust_window、"
                            "append_description、link_tickets、suspend、resume。"
                            "set_urgency 的 value 为 low/medium/high/critical；"
                            "set_estimated_minutes 为 1-10080 整数；"
                            "adjust_window 为 {start_at, end_at} ISO 时间字符串（ end>start）；"
                            "append_description 为追加文本；link_tickets 为工单 ID 整数数组；"
                            "suspend/resume 忽略 value。不要输出解释或 Markdown 以外的内容。"
                        ),
                    },
                    {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
                ]
                answer, _ = ai_service.call_model(config, api_key, messages)
                result = _parse_ai_complexity(answer, db, ticket)
    except Exception as exc:  # AI 不可用、超时、非法 JSON 都降级
        logger.warning("工单 %s 的 AI 复杂度分析失败，改用规则分析：%s", ticket.code, exc)
        result = None

    if result is None:
        result = _rule_complexity(db, ticket)
    ticket.complexity = result.level
    ticket.complexity_score = result.score
    ticket.ai_suggestion = result.suggestion
    db.flush()
    return result


# ---------------------------------------------------------------- 应用分析结果

def apply_actions(
    db: Session, ticket: ItTicket | int, actions: list[TicketActionOut]
) -> list[str]:
    """逐项应用结构化建议；任一项非法即抛 409，返回已应用动作的名称。"""
    if isinstance(ticket, int):
        ticket = get_ticket(db, ticket)
    applied: list[str] = []
    for raw in actions or []:
        action = _normalize_action(db, ticket, raw, strict=True)
        if action is None:  # strict 模式下不会走到这里，仅作防御
            continue
        action_type = action.type
        value = action.value
        if action_type == "set_urgency":
            ticket.urgency = value
        elif action_type == "set_estimated_minutes":
            ticket.estimated_minutes = value
        elif action_type == "adjust_window":
            window = _parse_adjust_window(value)
            if window is None:
                raise ConflictError(f"动作「{action.label}」的时间窗不合法")
            ticket.start_at, ticket.end_at = window
        elif action_type == "append_description":
            ticket.description = (ticket.description or "") + value
        elif action_type == "link_tickets":
            related = _validate_related_ids(db, value, exclude_id=ticket.id)
            existing = set(_parse_related_ids(ticket.related_ticket_ids))
            ticket.related_ticket_ids = _dump_related_ids([*existing, *(
                item for item in related if item not in existing
            )])
        elif action_type == "suspend":
            _set_suspended(ticket, True)
        elif action_type == "resume":
            _set_suspended(ticket, False)
        else:  # _normalize_action 已校验白名单
            raise ConflictError(f"不支持的工单动作：{action_type}")
        applied.append(action.label)
    db.flush()
    return applied


# ---------------------------------------------------------------- 公开入口与快捷窗口

def ensure_guest_reporter(db: Session) -> User:
    """游客报单使用的无权限系统账号，避免把游客工单归到真实工程师名下。"""
    user = db.scalar(select(User).where(User.username == GUEST_REPORTER_USERNAME))
    if user is None:
        user = User(
            username=GUEST_REPORTER_USERNAME,
            display_name="游客报单",
            password_hash=hash_password(secrets.token_urlsafe(32)),
            is_active=True,
            is_superuser=False,
        )
        db.add(user)
        db.flush()
    elif not user.is_active:
        user.is_active = True
        db.flush()
    return user


def create_guest_ticket(db: Session, payload: GuestTicketCreate) -> GuestTicketReceipt:
    """游客提单：不传时间窗时默认下一小时起两小时，状态固定 pending。"""
    now = _utc_now()
    start = _to_utc(payload.start_at) or (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    end = _to_utc(payload.end_at) or (start + timedelta(hours=2))
    _validate_window(start, end)
    reporter = ensure_guest_reporter(db)
    description = f"[游客报单 · {payload.requester.strip()}] {payload.description.strip()}"
    internal = TicketCreate(
        title=payload.title.strip(),
        description=description[:4000],
        requester=f"游客 · {payload.requester.strip()}",
        urgency=payload.urgency,
        start_at=start,
        end_at=end,
        estimated_minutes=60,
    )
    ticket = create_ticket(db, internal, reporter.id)
    return GuestTicketReceipt(
        id=ticket.id,
        code=ticket.code,
        status=ticket.status,
        start_at=ticket.start_at,
        end_at=ticket.end_at,
    )


def to_public_ticket(db: Session, ticket: ItTicket) -> PublicTicketOut:
    """显式白名单映射，确保公开首页不泄露描述、报单人、AI 建议等内部字段。"""
    assignee = db.get(User, ticket.assigned_to_id) if ticket.assigned_to_id else None
    return PublicTicketOut(
        id=ticket.id,
        code=ticket.code,
        title=ticket.title,
        status=ticket.status,
        urgency=ticket.urgency,
        start_at=ticket.start_at,
        end_at=ticket.end_at,
        assigned_to_name=_display_name(assignee),
        estimated_minutes=ticket.estimated_minutes,
    )


def public_ticket_board(db: Session) -> PublicTicketBoardOut | None:
    """工单看板默认公开；管理员显式关闭发布后不再对外展示。"""
    publication = db.get(ModulePublication, IT_TICKET_MODULE_KEY)
    if publication is not None and not publication.published:
        return None
    rows = db.scalars(select(ItTicket).where(ItTicket.status.notin_(CLOSED_STATUSES))).all()
    urgency_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    rows = sorted(
        rows,
        key=lambda item: (urgency_rank.get(item.urgency, 9), item.start_at, item.id),
    )[:100]
    return PublicTicketBoardOut(
        title=(publication.title if publication and publication.title else IT_TICKET_PUBLIC_TITLE),
        tickets=[to_public_ticket(db, item) for item in rows],
    )


def quick_window(db: Session, user_id: int) -> TicketQuickWindowOut:
    """工程师快捷窗口：我近期的工单 + 待分流的高优工单。"""
    now = _utc_now()
    window_start = now - timedelta(hours=2)
    window_end = now + timedelta(days=3)
    mine = [
        item for item in list_tickets(
            db, assignee_id=user_id, start=window_start, end=window_end
        )
        if item.status in ACTIVE_STATUSES
    ]
    seen = {item.id for item in mine}
    triage: list[TicketOut] = []
    for urgency in ("critical", "high"):
        candidates = list_tickets(
            db, status="pending", urgency=urgency,
            start=now, end=now + timedelta(days=2),
        )
        for item in candidates:
            if item.id in seen or item.assigned_to_id is not None:
                continue
            triage.append(item)
            seen.add(item.id)
    suspended_count = len(list_tickets(db, assignee_id=user_id, status=SUSPENDED_STATUS))
    return TicketQuickWindowOut(
        generated_at=now,
        my_tickets=mine,
        triage_tickets=triage,
        stats={
            "my_active": len(mine),
            "triage": len(triage),
            "my_suspended": suspended_count,
        },
    )
