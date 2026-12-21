"""IT 工作任务进度管理业务逻辑。"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError
from app.models.tasks import (
    ModulePublication,
    SlaPolicy,
    TaskDependency,
    TaskProgressEntry,
    WorkTask,
    WorkingCalendar,
)
from app.schemas.tasks import (
    IT_TASK_MODULE_KEY,
    TASK_STATUS_LABELS,
    PublicationUpdate,
    ProgressEntryOut,
    PublicTaskOut,
    SlaPolicyUpdate,
    TaskAiDraft,
    TaskCreate,
    TaskDetailOut,
    TaskDependencyOut,
    TaskOut,
    TaskProgressUpdate,
    TaskScheduleOut,
    TaskSlaOut,
    TaskStatistics,
    TaskUpdate,
    WorkingCalendarUpdate,
)
from app.services import ai_service, schedule_service, sla_service


# ---------------------------------------------------------------- 工具函数

def _ordered(stmt):
    """按截止日期（空值排最后）再按创建顺序排序。"""
    return stmt.order_by(WorkTask.due_date.is_(None), WorkTask.due_date, WorkTask.id)


def _policy_map(db: Session) -> dict[str, SlaPolicy]:
    return {row.priority: row for row in db.scalars(select(SlaPolicy)).all()}


def _policy_for(db: Session, priority: str) -> SlaPolicy | None:
    return db.get(SlaPolicy, priority)


def ensure_sla_policies(db: Session) -> None:
    """首次启动时写入默认 SLA 策略（已存在则保留管理员的调整）。"""
    existing = {row.priority for row in db.scalars(select(SlaPolicy)).all()}
    created = False
    for item in sla_service.DEFAULT_SLA_POLICIES:
        if item["priority"] in existing:
            continue
        db.add(SlaPolicy(**item))
        created = True
    if created:
        db.flush()


# ---------------------------------------------------------------- 任务查询

def list_tasks(
    db: Session,
    *,
    status: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    task_type: str | None = None,
    due_before: date | None = None,
    parent_id: int | None = None,
    sla_status: str | None = None,
    health: str | None = None,
    milestone: bool | None = None,
) -> list[WorkTask]:
    stmt = select(WorkTask)
    if status:
        stmt = stmt.where(WorkTask.status == status)
    if priority:
        stmt = stmt.where(WorkTask.priority == priority)
    if assignee:
        stmt = stmt.where(WorkTask.assignee == assignee)
    if category:
        stmt = stmt.where(WorkTask.category == category)
    if task_type:
        stmt = stmt.where(WorkTask.task_type == task_type)
    if parent_id is not None:
        stmt = stmt.where(WorkTask.parent_id == parent_id)
    if milestone is not None:
        stmt = stmt.where(WorkTask.is_milestone == milestone)
    if due_before:
        stmt = stmt.where(WorkTask.due_date.is_not(None), WorkTask.due_date <= due_before)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(WorkTask.title.like(like), WorkTask.description.like(like), WorkTask.assignee.like(like))
        )
    rows = list(db.scalars(_ordered(stmt)))
    if sla_status:
        rows = [row for row in rows if sla_status_of(db, row) == sla_status]
    if health:
        allowed = set()
        if health == "risk":
            allowed = {schedule_service.HEALTHY_AT_RISK, schedule_service.HEALTHY_LATE}
        else:
            allowed = {health}
        rows = [
            row for row in rows
            if schedule_service.schedule_health(db, row)["health"] in allowed
        ]
    return rows


def get_task(db: Session, task_id: int) -> WorkTask:
    task = db.get(WorkTask, task_id)
    if task is None:
        raise NotFoundError("任务不存在")
    return task


def sla_status_of(db: Session, task: WorkTask) -> str:
    """任务的 SLA 状态标签：ok 正常 / warning 临期 / breached 超期 / met 已达成。"""
    policy = _policy_for(db, task.priority)
    if policy is None:
        return "ok"
    return sla_service.compute_sla(task, policy)["status"]


def to_out(db: Session, task: WorkTask) -> TaskOut:
    """任务列表项的统一序列化（含标签、SLA 状态与排期健康度）。"""
    data = TaskOut.model_validate(task).model_dump()
    data["labels"] = list(task.labels or [])
    data["sla_status"] = sla_status_of(db, task)
    _apply_schedule_fields(db, data, task)
    return TaskOut.model_validate(data)


def _apply_schedule_fields(db: Session, data: dict, task: WorkTask) -> None:
    """填充排期相关字段：基线偏差与日程健康度。"""
    data["baseline_variance_days"] = schedule_service.baseline_variance_days(task)
    health = schedule_service.schedule_health(db, task)
    data["health"] = health["health"]
    data["health_label"] = health["health_label"]
    data["delay_days"] = health["delay_days"]


def _serialize(task: WorkTask, db: Session, sla_status: str | None = None) -> TaskOut:
    data = TaskOut.model_validate(task).model_dump()
    data["labels"] = list(task.labels or [])
    data["sla_status"] = sla_status if sla_status is not None else sla_status_of(db, task)
    _apply_schedule_fields(db, data, task)
    return TaskOut.model_validate(data)


def build_detail(db: Session, task: WorkTask, critical_ids: list[int] | None = None) -> TaskDetailOut:
    """组装任务详情：基础信息 + 进度记录 + 子任务 + 依赖 + SLA。"""
    policy = _policy_for(db, task.priority)
    sla = sla_service.compute_sla(task, policy) if policy else None

    data = TaskDetailOut.model_validate(task)
    data.labels = list(task.labels or [])
    _apply_schedule_fields(db, data.model_dump(), task)
    # model_dump 会丢失可变默认值，这里逐字段回填排期信息
    data.baseline_variance_days = schedule_service.baseline_variance_days(task)
    health = schedule_service.schedule_health(db, task)
    data.health = health["health"]
    data.health_label = health["health_label"]
    data.delay_days = health["delay_days"]
    data.entries = [ProgressEntryOut.model_validate(entry) for entry in task.entries]
    data.sla = TaskSlaOut(**sla) if sla else None
    data.sla_status = sla["status"] if sla else None
    data.subtasks = [_serialize(child, db) for child in sorted(task.children, key=lambda c: c.id)]
    data.dependencies = [
        dependency_out(db, dep) for dep in list_dependencies(db, task.id)
    ]
    data.dependents = [dependency_out(db, dep) for dep in list_dependents(db, task.id)]
    data.on_critical_path = bool(critical_ids and task.id in critical_ids)
    data.schedule = TaskScheduleOut(**schedule_service.schedule_projection(db, task))
    data.remaining_hours = schedule_service.schedule_health(db, task)["remaining_hours"]
    return data


def dependency_out(db: Session, dep: TaskDependency) -> TaskDependencyOut:
    prerequisite = db.get(WorkTask, dep.depends_on_id)
    return TaskDependencyOut(
        id=dep.id,
        task_id=dep.task_id,
        depends_on_id=dep.depends_on_id,
        depends_on_title=prerequisite.title if prerequisite else None,
        depends_on_status=prerequisite.status if prerequisite else None,
        depends_on_progress=prerequisite.progress if prerequisite else None,
        dep_type=dep.dep_type or "FS",
        buffer_days=float(dep.buffer_days or 0),
        created_at=dep.created_at,
    )


# ---------------------------------------------------------------- 父子任务

def _depth_of(db: Session, task_id: int) -> int:
    """计算任务在层级中的深度（根任务为 0）。"""
    depth = 0
    current = task_id
    guard = 0
    while guard < 16:
        guard += 1
        row = db.get(WorkTask, current)
        if row is None or row.parent_id is None:
            break
        depth += 1
        current = row.parent_id
    return depth


def _validate_parent(db: Session, parent_id: int | None, task_id: int | None = None) -> None:
    """校验父任务合法性：存在、非自身、深度不超限、不成环。"""
    if parent_id is None:
        return
    if task_id is not None and parent_id == task_id:
        raise ConflictError("父任务不能是任务自身")
    parent = db.get(WorkTask, parent_id)
    if parent is None:
        raise NotFoundError("父任务不存在")
    if task_id is not None:
        # 不能把任务挂到自己的子孙下形成环
        current = parent.parent_id
        guard = 0
        while current is not None and guard < 16:
            guard += 1
            if current == task_id:
                raise ConflictError("父任务设置会形成层级环")
            ancestor = db.get(WorkTask, current)
            current = ancestor.parent_id if ancestor else None
    max_depth = settings.tasks.max_subtask_depth
    if _depth_of(db, parent_id) + 1 > max_depth:
        raise ConflictError(f"子任务层级最多支持 {max_depth} 层，请选择更上层的父任务")


def _rollup_parent(db: Session, task: WorkTask) -> None:
    """父任务进度按子任务自动汇总；全部完成时父任务自动完成。"""
    parent = task.parent
    if parent is None:
        return
    children = list(parent.children)
    if not children:
        return
    parent.progress = round(sum(child.progress for child in children) / len(children))
    all_done = all(child.status == "done" for child in children)
    if all_done and parent.status != "done":
        if sla_service.can_transition(parent.status, "done"):
            parent.status = "done"
            parent.progress = 100
            parent.resolved_at = sla_service.utc_now()
    elif not all_done and parent.status == "done":
        parent.status = "in_progress"
        parent.resolved_at = None


# ---------------------------------------------------------------- 任务写入

def _apply_priority_rule(payload: TaskCreate | TaskUpdate, task: WorkTask, explicitly_set: bool) -> None:
    """按 ITIL 影响面×紧急度推导优先级；显式传入优先级时以传入值为准。"""
    impact = getattr(payload, "impact", None)
    urgency = getattr(payload, "urgency", None)
    if impact is None:
        impact = task.impact
    if urgency is None:
        urgency = task.urgency
    derived = sla_service.derive_priority(impact, urgency)
    if derived is None:
        return
    if explicitly_set:
        return
    task.priority = derived


def create_task(db: Session, payload: TaskCreate, owner_id: int | None = None) -> WorkTask:
    _validate_parent(db, payload.parent_id)
    task = WorkTask(
        title=payload.title,
        description=payload.description,
        status=payload.status,
        priority=payload.priority,
        progress=payload.progress,
        assignee=payload.assignee,
        category=payload.category,
        due_date=payload.due_date,
        owner_id=owner_id,
        task_type=payload.task_type,
        impact=payload.impact,
        urgency=payload.urgency,
        parent_id=payload.parent_id,
        start_date=payload.start_date,
        estimate_hours=payload.estimate_hours,
        spent_hours=payload.spent_hours,
        labels=list(payload.labels) if payload.labels else None,
        blocked_reason=payload.blocked_reason,
        duration_days=payload.duration_days,
        is_milestone=bool(payload.is_milestone),
        calendar_key=payload.calendar_key,
    )
    # 影响面×紧急度推导优先级（显式传入 priority 时以传入值为准）
    _apply_priority_rule(payload, task, "priority" in payload.model_fields_set)
    db.add(task)
    db.flush()
    # 首次设定计划时间时冻结基线，后续改期不覆盖（用于基线偏差分析）
    schedule_service.freeze_baseline(task)
    db.add(
        TaskProgressEntry(
            task_id=task.id,
            progress=task.progress,
            status=task.status,
            note="任务创建",
            operator=None,
            entry_type="progress",
        )
    )
    db.flush()
    if task.parent_id:
        _rollup_parent(db, task)
    return task


def update_task(db: Session, task_id: int, payload: TaskUpdate) -> WorkTask:
    task = get_task(db, task_id)
    data = payload.model_dump(exclude_unset=True)
    if "parent_id" in data:
        _validate_parent(db, data["parent_id"], task_id)
    if "status" in data and data["status"] is not None and data["status"] != task.status:
        if not sla_service.can_transition(task.status, data["status"]):
            raise ConflictError(_transition_error(task.status, data["status"]))
        if data["status"] == "blocked" and settings.tasks.require_blocked_reason:
            reason = data.get("blocked_reason") or task.blocked_reason
            if not reason or not reason.strip():
                raise ConflictError("进入阻塞状态必须填写阻塞原因")
        _apply_status_side_effects(db, task, task.status, data["status"])
    for field, value in data.items():
        if field in {"status", "parent_id"}:
            continue
        if field == "labels":
            task.labels = list(value) if value else None
        else:
            setattr(task, field, value)
    # 基线仅在首次设定计划时间时冻结；后续改期只更新计划，保留原基线用于偏差分析
    schedule_service.freeze_baseline(task)
    _apply_priority_rule(payload, task, "priority" in payload.model_fields_set)
    db.flush()
    if task.parent_id:
        _rollup_parent(db, task)
    if task.parent:
        _rollup_parent(db, task.parent)
    return task


def delete_task(db: Session, task_id: int) -> None:
    task = get_task(db, task_id)
    parent = task.parent
    db.delete(task)
    db.flush()
    if parent is not None:
        _rollup_parent(db, parent)


def _transition_error(current: str, target: str) -> str:
    allowed = sla_service.allowed_transitions(current)
    allowed_text = "、".join(TASK_STATUS_LABELS.get(item, item) for item in allowed) or "无"
    return (
        f"不允许从「{TASK_STATUS_LABELS.get(current, current)}」流转到"
        f"「{TASK_STATUS_LABELS.get(target, target)}」，当前可流转到：{allowed_text}"
    )


def _apply_status_side_effects(db: Session, task: WorkTask, old_status: str, new_status: str) -> None:
    """状态流转的副作用：SLA 暂停计时、首次响应、解决时间。"""
    now = sla_service.utc_now()
    policy = _policy_for(db, task.priority)
    business_only = bool(policy.business_hours_only) if policy else True

    if new_status == "blocked":
        task.sla_paused_at = now
    elif old_status == "blocked":
        if task.sla_paused_at:
            task.sla_paused_minutes = int(task.sla_paused_minutes or 0) + sla_service.elapsed_minutes(
                task.sla_paused_at, now, business_only
            )
        task.sla_paused_at = None

    if new_status == "done":
        task.resolved_at = now
        task.actual_end_at = now
    elif old_status == "done":
        task.resolved_at = None
        task.actual_end_at = None

    # 实际开始时间：首次进入进行中时记录（与计划开始时间双轨，便于统计实际耗时）
    if new_status == "in_progress" and task.actual_start_at is None:
        task.actual_start_at = now

    if task.first_responded_at is None and old_status == "pending" and new_status != "pending":
        task.first_responded_at = now


def update_progress(
    db: Session, task_id: int, payload: TaskProgressUpdate, operator: str | None = None
) -> WorkTask:
    """推进任务进度，并写入一条进度记录用于时间线追溯。"""
    task = get_task(db, task_id)
    old_status = task.status
    now = sla_service.utc_now()

    if payload.status is not None and payload.status != old_status:
        if not sla_service.can_transition(old_status, payload.status):
            raise ConflictError(_transition_error(old_status, payload.status))
        if payload.status == "blocked" and settings.tasks.require_blocked_reason:
            reason = payload.blocked_reason or task.blocked_reason
            if not reason or not reason.strip():
                raise ConflictError("进入阻塞状态必须填写阻塞原因")
        _apply_status_side_effects(db, task, old_status, payload.status)
        task.status = payload.status
        # 标记完成时若未显式指定进度，自动补齐为 100%
        if payload.status == "done" and payload.progress is None:
            task.progress = 100
        if payload.blocked_reason:
            task.blocked_reason = payload.blocked_reason

    if payload.progress is not None:
        task.progress = payload.progress
    if payload.assignee is not None:
        task.assignee = payload.assignee
    if payload.blocked_reason and task.status != "blocked":
        task.blocked_reason = payload.blocked_reason

    # 首次有效响应：带备注的进度记录，或首次离开待处理状态
    if task.first_responded_at is None:
        if (payload.note and payload.note.strip()) or (
            payload.status is not None and payload.status != "pending" and old_status == "pending"
        ):
            task.first_responded_at = now

    entry_type = payload.entry_type
    if payload.status is not None and payload.status != old_status and entry_type == "progress":
        entry_type = "status"
    db.add(
        TaskProgressEntry(
            task_id=task.id,
            progress=task.progress,
            status=task.status,
            note=payload.note,
            operator=operator,
            entry_type=entry_type,
        )
    )
    db.flush()
    if task.parent_id:
        _rollup_parent(db, task)
    return task


# ---------------------------------------------------------------- 依赖关系

def _depends_on_closure(db: Session, task_id: int) -> set[int]:
    """收集某个任务及其全部上游依赖的 id 集合。"""
    result: set[int] = set()
    stack = [task_id]
    guard = 0
    while stack and guard < 4096:
        guard += 1
        current = stack.pop()
        for row in db.scalars(select(TaskDependency).where(TaskDependency.task_id == current)).all():
            if row.depends_on_id not in result:
                result.add(row.depends_on_id)
                stack.append(row.depends_on_id)
    return result


def list_dependencies(db: Session, task_id: int) -> list[TaskDependency]:
    return list(
        db.scalars(
            select(TaskDependency)
            .where(TaskDependency.task_id == task_id)
            .order_by(TaskDependency.id)
        ).all()
    )


def list_dependents(db: Session, task_id: int) -> list[TaskDependency]:
    return list(
        db.scalars(
            select(TaskDependency)
            .where(TaskDependency.depends_on_id == task_id)
            .order_by(TaskDependency.id)
        ).all()
    )


def add_dependency(
    db: Session,
    task_id: int,
    depends_on_id: int,
    dep_type: str = "FS",
    buffer_days: float = 0.0,
) -> TaskDependency:
    task = get_task(db, task_id)
    prerequisite = get_task(db, depends_on_id)
    if task_id == depends_on_id:
        raise ConflictError("任务不能依赖自身")
    if prerequisite.parent_id == task_id or task.parent_id == prerequisite.id:
        raise ConflictError("父子任务之间不能建立依赖关系")
    exists = db.scalar(
        select(TaskDependency).where(
            TaskDependency.task_id == task_id,
            TaskDependency.depends_on_id == depends_on_id,
        )
    )
    if exists is not None:
        raise ConflictError("依赖关系已存在")
    if task_id in _depends_on_closure(db, depends_on_id):
        raise ConflictError("该依赖会形成环路，无法保存")
    dep = TaskDependency(
        task_id=task_id,
        depends_on_id=depends_on_id,
        dep_type=(dep_type or "FS").upper(),
        buffer_days=max(0.0, float(buffer_days or 0)),
    )
    db.add(dep)
    db.flush()
    return dep


def remove_dependency(db: Session, dependency_id: int) -> None:
    dep = db.get(TaskDependency, dependency_id)
    if dep is None:
        raise NotFoundError("依赖关系不存在")
    db.delete(dep)
    db.flush()


def critical_path_ids(db: Session) -> list[int]:
    """按工期计算最长依赖链（关键路径）。

    关键路径法（CPM）以**工期**为权重——决定日期推进的是工期而非人力工时；
    工时只影响需要投入多少人手，不改变任务在日历上占用的长度。
    """
    deps: dict[int, list[int]] = {}
    weights: dict[int, float] = {}
    for row in db.scalars(select(TaskDependency)).all():
        deps.setdefault(row.task_id, []).append(row.depends_on_id)
    for row in db.scalars(select(WorkTask)).all():
        # 未设工期/工时的任务按名义 0.25 天计入，避免全零权重导致路径无法比较
        duration = max(0.0, schedule_service.duration_of(row))
        weights[row.id] = duration if duration > 0 else 0.25

    memo: dict[int, tuple[float, list[int]]] = {}
    visiting: set[int] = set()

    def visit(node: int) -> tuple[float, list[int]]:
        if node in memo:
            return memo[node]
        if node in visiting:
            return (0.0, [])
        visiting.add(node)
        best_weight = 0.0
        best_path: list[int] = []
        for dep in deps.get(node, []):
            weight, path = visit(dep)
            if weight > best_weight:
                best_weight, best_path = weight, path
        visiting.discard(node)
        result = (weights.get(node, 1.0) + best_weight, [node] + best_path)
        memo[node] = result
        return result

    best: tuple[float, list[int]] = (0.0, [])
    for node in deps:
        weight, path = visit(node)
        if weight > best[0]:
            best = (weight, path)
    return best[1]


# ---------------------------------------------------------------- 统计

def statistics(db: Session) -> TaskStatistics:
    rows = db.execute(select(WorkTask.status, WorkTask.progress)).all()
    total = len(rows)
    counts = {"pending": 0, "in_progress": 0, "blocked": 0, "done": 0}
    progress_sum = 0
    for status, progress in rows:
        counts[status] = counts.get(status, 0) + 1
        progress_sum += progress or 0
    today = date.today()
    overdue = (
        db.scalar(
            select(func.count())
            .select_from(WorkTask)
            .where(WorkTask.due_date.is_not(None), WorkTask.due_date < today, WorkTask.status != "done")
        )
        or 0
    )

    policies = _policy_map(db)
    sla_breached = 0
    sla_warning = 0
    met_count = 0
    resolved_count = 0
    durations: list[float] = []
    unassigned = 0
    at_risk = 0
    delayed = 0
    unplanned = 0
    milestones = 0
    baseline_variance = 0
    for task in db.scalars(select(WorkTask)).all():
        if not task.assignee:
            unassigned += 1
        if task.is_milestone:
            milestones += 1
        variance = schedule_service.baseline_variance_days(task)
        if variance and variance > 0:
            baseline_variance += 1
        health = schedule_service.schedule_health(db, task, today)
        if health["health"] == schedule_service.HEALTHY_AT_RISK:
            at_risk += 1
        elif health["health"] == schedule_service.HEALTHY_LATE:
            delayed += 1
        elif health["health"] == schedule_service.HEALTHY_NO_PLAN:
            unplanned += 1
        policy = policies.get(task.priority)
        if policy is None:
            continue
        state = sla_service.compute_sla(task, policy)
        if state["status"] == "breached":
            sla_breached += 1
        elif state["status"] == "warning":
            sla_warning += 1
        if task.status == "done":
            resolved_count += 1
            if state["resolution_met"]:
                met_count += 1
            if task.resolved_at and task.created_at:
                hours = sla_service.elapsed_minutes(
                    task.created_at, task.resolved_at, state["business_hours_only"]
                ) / 60
                durations.append(round(hours, 2))

    durations.sort()
    mttr = None
    if durations:
        mid = len(durations) // 2
        mttr = durations[mid] if len(durations) % 2 else round((durations[mid - 1] + durations[mid]) / 2, 2)

    return TaskStatistics(
        total=total,
        pending=counts["pending"],
        in_progress=counts["in_progress"],
        blocked=counts["blocked"],
        done=counts["done"],
        overdue=overdue,
        completion_rate=round(counts["done"] / total * 100, 1) if total else 0.0,
        average_progress=round(progress_sum / total, 1) if total else 0.0,
        sla_breached=sla_breached,
        sla_warning=sla_warning,
        sla_met_rate=round(met_count / resolved_count * 100, 1) if resolved_count else 0.0,
        mttr_hours=mttr,
        unassigned=unassigned,
        at_risk=at_risk,
        delayed=delayed,
        unplanned=unplanned,
        milestones=milestones,
        baseline_variance=baseline_variance,
    )


def workload(db: Session) -> list[dict]:
    """按负责人聚合工作负载，用于识别任务积压。"""
    today = date.today()
    buckets: dict[str, dict] = {}
    for task in db.scalars(select(WorkTask)).all():
        key = task.assignee or "未分配"
        bucket = buckets.setdefault(
            key,
            {"assignee": key, "total": 0, "pending": 0, "in_progress": 0, "blocked": 0, "done": 0,
             "progress_sum": 0, "overdue": 0},
        )
        bucket["total"] += 1
        bucket[task.status] = bucket.get(task.status, 0) + 1
        bucket["progress_sum"] += task.progress or 0
        if task.due_date and task.due_date < today and task.status != "done":
            bucket["overdue"] += 1
    result = []
    for bucket in buckets.values():
        total = bucket.pop("total")
        progress_sum = bucket.pop("progress_sum")
        result.append(
            {
                **bucket,
                "total": total,
                "average_progress": round(progress_sum / total, 1) if total else 0.0,
            }
        )
    result.sort(key=lambda item: (-item["total"], item["assignee"]))
    return result


# ---------------------------------------------------------------- SLA 策略

def list_sla_policies(db: Session) -> list[SlaPolicy]:
    ensure_sla_policies(db)
    db.flush()
    rows = list(db.scalars(select(SlaPolicy)).all())
    order = {item: index for index, item in enumerate(sla_service.PRIORITY_LEVELS)}
    rows.sort(key=lambda row: order.get(row.priority, 99))
    return rows


def update_sla_policy(db: Session, priority: str, payload: SlaPolicyUpdate) -> SlaPolicy:
    policy = db.get(SlaPolicy, priority)
    if policy is None:
        raise NotFoundError("SLA 策略不存在")
    data = payload.model_dump(exclude_unset=True)
    if "response_minutes" in data and "resolution_minutes" in data:
        if data["response_minutes"] > data["resolution_minutes"]:
            raise ConflictError("响应时限不能大于解决时限")
    for field, value in data.items():
        if value is not None:
            setattr(policy, field, value)
    db.flush()
    return policy


# ---------------------------------------------------------------- 工作日历

def list_calendars(db: Session) -> list[WorkingCalendar]:
    """列出全部工作日历（缺省时写入内置日历）。"""
    schedule_service.ensure_working_calendars(db)
    db.flush()
    rows = list(db.scalars(select(WorkingCalendar)).all())
    rows.sort(key=lambda row: (not row.is_default, row.key))
    return rows


def update_calendar(db: Session, key: str, payload: WorkingCalendarUpdate) -> WorkingCalendar:
    """调整工作日历的工作日、工作时段与节假日例外。"""
    schedule_service.ensure_working_calendars(db)
    db.flush()
    calendar = db.get(WorkingCalendar, key)
    if calendar is None:
        raise NotFoundError("工作日历不存在")
    data = payload.model_dump(exclude_unset=True)
    if "weekdays" in data and data["weekdays"] is not None:
        invalid = [item for item in data["weekdays"] if item < 0 or item > 6]
        if invalid:
            raise ConflictError("工作日星期取值必须在 0（周一）到 6（周日）之间")
        calendar.weekdays = sorted(set(int(item) for item in data["weekdays"]))
    if "time_windows" in data and data["time_windows"] is not None:
        for item in data["time_windows"]:
            if not isinstance(item, dict) or "start" not in item or "end" not in item:
                raise ConflictError("工作时段格式应为 {start: 'HH:MM', end: 'HH:MM'}")
        calendar.time_windows = data["time_windows"]
    if "holidays" in data and data["holidays"] is not None:
        calendar.holidays = sorted({str(item).strip() for item in data["holidays"] if str(item).strip()})
    for field in ("label", "description", "hours_per_day"):
        if field in data and data[field] is not None:
            setattr(calendar, field, data[field])
    db.flush()
    return calendar


# ---------------------------------------------------------------- 排期视图

def all_schedule_conflicts(db: Session) -> list[dict]:
    """列出所有存在依赖排期冲突的任务。

    采用「保留缓冲 + 冲突提示」策略：只提示不改写下游计划日期。
    """
    result: list[dict] = []
    for task in db.scalars(select(WorkTask)).all():
        if task.status == "done":
            continue
        conflicts = schedule_service.schedule_conflicts(db, task)
        if not conflicts:
            continue
        result.append({
            "task_id": task.id,
            "title": task.title,
            "status": task.status,
            "priority": task.priority,
            "assignee": task.assignee,
            "start_date": task.start_date.isoformat() if task.start_date else None,
            "due_date": task.due_date.isoformat() if task.due_date else None,
            "conflicts": conflicts,
        })
    result.sort(key=lambda item: item["task_id"])
    return result


def schedule_health_list(db: Session) -> list[dict]:
    """全部未完成任务的日程健康度列表。"""
    result: list[dict] = []
    for task in db.scalars(select(WorkTask)).all():
        if task.status == "done":
            continue
        health = schedule_service.schedule_health(db, task)
        result.append({
            "health": health["health"],
            "health_label": health["health_label"],
            "projected_end": health["projected_end"],
            "delay_days": health["delay_days"],
            "remaining_hours": health["remaining_hours"],
        })
    return result


# ---------------------------------------------------------------- 模块公开

def get_publication(db: Session, module_key: str = IT_TASK_MODULE_KEY) -> ModulePublication:
    publication = db.get(ModulePublication, module_key)
    if publication is None:
        publication = ModulePublication(module_key=module_key, published=False)
        db.add(publication)
        db.flush()
    return publication


def set_publication(
    db: Session, module_key: str, payload: PublicationUpdate, user_id: int | None = None
) -> ModulePublication:
    publication = get_publication(db, module_key)
    publication.published = payload.published
    if payload.title is not None:
        publication.title = payload.title
    publication.updated_by = user_id
    db.flush()
    return publication


def to_public_task(task: WorkTask, sla_status: str | None = None) -> PublicTaskOut:
    """转换为公开视图，逐字段显式映射，确保不泄露描述正文等内部信息。"""
    return PublicTaskOut(
        id=task.id,
        title=task.title,
        status=task.status,
        priority=task.priority,
        progress=task.progress,
        assignee=task.assignee,
        due_date=task.due_date,
        task_type=task.task_type or "task",
        sla_status=sla_status,
    )


def public_tasks(db: Session, module_key: str = IT_TASK_MODULE_KEY) -> list[PublicTaskOut]:
    """模块未公开发布时返回空列表。"""
    publication = db.get(ModulePublication, module_key)
    if publication is None or not publication.published:
        return []
    policies = _policy_map(db)
    tasks = db.scalars(_ordered(select(WorkTask))).all()
    result = []
    for task in tasks:
        policy = policies.get(task.priority)
        status = sla_service.compute_sla(task, policy)["status"] if policy else None
        result.append(to_public_task(task, status))
    return result


# ---------------------------------------------------------------- AI 辅助起草

_TASK_TYPES = ("incident", "request", "change", "task")
_TASK_PRIORITIES = ("low", "medium", "high", "urgent")


def _rule_draft_task(text: str) -> dict[str, object]:
    """无 AI 时的关键词规则草稿，只创建字段建议，不写数据库。"""
    normalized = text.strip()
    first_line = next((line.strip() for line in normalized.splitlines() if line.strip()), normalized)
    lowered = normalized.lower()
    if any(word in lowered for word in ("故障", "中断", "宕机", "报错", "告警", "不可用")):
        task_type, priority, impact, urgency = "incident", "urgent", 3, 3
        estimate_hours, duration_days, category = 2.0, 0.5, "故障处理"
    elif any(word in lowered for word in ("上线", "发布", "变更", "改造", "部署", "迁移")):
        task_type, priority, impact, urgency = "change", "high", 2, 2
        estimate_hours, duration_days, category = 8.0, 2.0, "变更管理"
    elif any(word in lowered for word in ("申请", "咨询", "账号", "权限", "协助")):
        task_type, priority, impact, urgency = "request", "medium", 2, 1
        estimate_hours, duration_days, category = 2.0, 1.0, "服务请求"
    else:
        task_type, priority, impact, urgency = "task", "medium", 2, 2
        estimate_hours, duration_days, category = 4.0, 1.0, "日常任务"
    labels = [label for label in ("网络", "服务器", "安全", "应用", "数据库", "终端", "会议", "账号") if label in normalized]
    return {
        "title": first_line[:200],
        "description": normalized[:4000],
        "task_type": task_type,
        "priority": priority,
        "impact": impact,
        "urgency": urgency,
        "estimate_hours": estimate_hours,
        "duration_days": duration_days,
        "labels": labels[:8],
        "category": category,
        "confidence": 0.35,
        "explanation": "AI 未启用或不可用，已按关键词规则生成草稿，请人工核对后保存。",
    }


def ai_draft_task(db: Session, text: str) -> TaskAiDraft:
    """把一句话描述转成新任务草稿；AI 不可用时降级为关键词规则。"""
    normalized = text.strip()
    fallback = _rule_draft_task(normalized)
    existing = list_tasks(db)[:50]
    categories = sorted({task.category for task in existing if task.category})
    labels = sorted({label for task in existing for label in (task.labels or [])})
    context = {
        "text": normalized,
        "task_types": list(_TASK_TYPES),
        "priorities": list(_TASK_PRIORITIES),
        "existing_categories": categories,
        "existing_labels": labels[:40],
    }
    system_prompt = (
        "你是 IT 项目任务起草助手。只返回 JSON 对象，不要输出 Markdown 或解释文字。"
        "字段：title(简明任务标题)、description(补充描述)、"
        "task_type(incident/request/change/task)、priority(low/medium/high/urgent)、"
        "impact(1-3 整数)、urgency(1-3 整数)、estimate_hours(工时数字)、"
        "duration_days(工作日数字)、labels(字符串数组，最多 8 项)、category、"
        "confidence(0 到 1)、explanation(中文)。"
        "只依据用户描述与已有分类/标签推断，不要编造负责人、日期或任务编号；"
        "priority 应与 impact×urgency 的紧急程度一致。"
    )
    data, source = ai_service.structured_assist("任务草稿生成", system_prompt, context, fallback)

    def _text(value: object, limit: int) -> str | None:
        if value is None:
            return None
        return str(value).strip()[:limit] or None

    def _integer(value: object, minimum: int, maximum: int) -> int | None:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if minimum <= number <= maximum else None

    def _number(value: object, maximum: float) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number != number or number < 0 or number > maximum:
            return None
        return number

    raw_labels = data.get("labels")
    cleaned_labels: list[str] = []
    if isinstance(raw_labels, list):
        for item in raw_labels:
            label = str(item).strip()[:32]
            if label and label not in cleaned_labels:
                cleaned_labels.append(label)
            if len(cleaned_labels) >= 8:
                break
    task_type = data.get("task_type")
    priority = data.get("priority")
    confidence = _number(data.get("confidence"), 1) or 0.0
    return TaskAiDraft(
        title=_text(data.get("title"), 200) or str(fallback["title"]),
        description=_text(data.get("description"), 4000) or str(fallback["description"]),
        task_type=str(task_type) if task_type in _TASK_TYPES else str(fallback["task_type"]),
        priority=str(priority) if priority in _TASK_PRIORITIES else str(fallback["priority"]),
        impact=_integer(data.get("impact"), 1, 3) if _integer(data.get("impact"), 1, 3) is not None else int(fallback["impact"]),
        urgency=_integer(data.get("urgency"), 1, 3) if _integer(data.get("urgency"), 1, 3) is not None else int(fallback["urgency"]),
        estimate_hours=_number(data.get("estimate_hours"), 100000) if _number(data.get("estimate_hours"), 100000) is not None else float(fallback["estimate_hours"]),
        duration_days=_number(data.get("duration_days"), 10000) if _number(data.get("duration_days"), 10000) is not None else float(fallback["duration_days"]),
        labels=cleaned_labels or list(fallback["labels"]),
        category=_text(data.get("category"), 64) or str(fallback["category"]),
        source=source,
        confidence=confidence,
        explanation=_text(data.get("explanation"), 500) or "请核对草稿内容后保存。",
    )
