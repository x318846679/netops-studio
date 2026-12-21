"""IT 项目管理进度管理 API：任务 CRUD、进度推进、统计、SLA 策略、依赖关系与模块公开发布开关。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.tasks import (
    IT_TASK_MODULE_KEY,
    TaskAiDraft,
    TaskAiDraftIn,
    PublicationOut,
    PublicationUpdate,
    PriorityMatrixOut,
    DailyLoadOut,
    SlaPolicyOut,
    SlaPolicyUpdate,
    TaskCreate,
    TaskDependencyCreate,
    TaskDependencyOut,
    TaskDetailOut,
    TaskHealthOut,
    TaskOut,
    TaskProgressUpdate,
    TaskScheduleOut,
    TaskSlaOut,
    TaskStatistics,
    TaskUpdate,
    TaskWorkloadItem,
    WorkingCalendarOut,
    WorkingCalendarUpdate,
    WorkflowOut,
)
from app.services import schedule_service, sla_service, task_service

router = APIRouter(prefix="/tasks", tags=["IT 项目管理"])


# ---------- AI 辅助 ----------

@router.post("/ai/draft", response_model=TaskAiDraft, summary="AI 生成任务草稿")
def ai_draft(
    payload: TaskAiDraftIn,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:write")),
) -> TaskAiDraft:
    """只返回任务草稿，实际创建仍走任务新建接口与业务校验。"""
    draft = task_service.ai_draft_task(db, payload.text)
    log_action(
        db, "task.ai.draft", username=_user.username,
        target_type="work_task", after={"source": draft.source, "title": draft.title},
        commit=False,
    )
    db.commit()
    return draft


# ---------- 元数据与配置 ----------

@router.get("/workflow", response_model=WorkflowOut, summary="状态流转矩阵与枚举")
def get_workflow(
    _user: User = Depends(require_permission("task:read")),
) -> WorkflowOut:
    """返回合法状态流转矩阵、任务类型与优先级标签，供前端渲染约束。"""
    from app.schemas.tasks import TASK_STATUS_LABELS

    return WorkflowOut(
        statuses=TASK_STATUS_LABELS,
        transitions={
            status: sla_service.allowed_transitions(status)
            for status in TASK_STATUS_LABELS
        },
        task_types=sla_service.TASK_TYPES,
        entry_types=sla_service.ENTRY_TYPES,
        priority_labels=sla_service.PRIORITY_LABELS,
    )


@router.get("/priority-matrix", response_model=PriorityMatrixOut, summary="影响面×紧急度优先级矩阵")
def get_priority_matrix(
    _user: User = Depends(require_permission("task:read")),
) -> PriorityMatrixOut:
    """返回 ITIL 影响面×紧急度推导矩阵，前端据此自动推导优先级。"""
    return PriorityMatrixOut(
        impacts={str(key): value for key, value in sla_service.IMPACT_LEVELS.items()},
        urgencies={str(key): value for key, value in sla_service.URGENCY_LEVELS.items()},
        matrix={
            str(impact): {str(urgency): priority for urgency, priority in row.items()}
            for impact, row in sla_service.PRIORITY_MATRIX.items()
        },
    )


@router.get("/sla-policies", response_model=list[SlaPolicyOut], summary="SLA 策略列表")
def list_sla_policies(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[SlaPolicyOut]:
    return [SlaPolicyOut.model_validate(row) for row in task_service.list_sla_policies(db)]


@router.put("/sla-policies/{priority}", response_model=SlaPolicyOut, summary="调整 SLA 策略")
def update_sla_policy(
    priority: str,
    payload: SlaPolicyUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> SlaPolicyOut:
    policy = task_service.update_sla_policy(db, priority, payload)
    log_action(
        db, "task.sla.update", user_id=user.id, username=user.username,
        target_type="sla_policy", target_id=priority,
        after={"response_minutes": policy.response_minutes, "resolution_minutes": policy.resolution_minutes},
    )
    db.commit()
    return SlaPolicyOut.model_validate(policy)


# ---------- 统计与视图 ----------

@router.get("/statistics", response_model=TaskStatistics, summary="任务统计")
def task_statistics(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> TaskStatistics:
    return task_service.statistics(db)


@router.get("/workload", response_model=list[TaskWorkloadItem], summary="按负责人的工作负载")
def task_workload(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[TaskWorkloadItem]:
    return [TaskWorkloadItem.model_validate(item) for item in task_service.workload(db)]


@router.get("/critical-path", response_model=list[int], summary="关键路径任务 id")
def get_critical_path(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[int]:
    """按工期计算最长依赖链（关键路径法以工期为权重）。"""
    return task_service.critical_path_ids(db)


# ---------- 工作日历 ----------

@router.get("/calendars", response_model=list[WorkingCalendarOut], summary="工作日历列表")
def list_calendars(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[WorkingCalendarOut]:
    """返回全部工作日历，用于选择哪些时段算有效工作时间。"""
    return [WorkingCalendarOut.model_validate(row) for row in task_service.list_calendars(db)]


@router.put("/calendars/{key}", response_model=WorkingCalendarOut, summary="调整工作日历")
def update_calendar(
    key: str,
    payload: WorkingCalendarUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> WorkingCalendarOut:
    calendar = task_service.update_calendar(db, key, payload)
    log_action(
        db, "task.calendar.update", user_id=user.id, username=user.username,
        target_type="working_calendar", target_id=key,
        after={"weekdays": calendar.weekdays, "time_windows": calendar.time_windows},
    )
    db.commit()
    return WorkingCalendarOut.model_validate(calendar)


# ---------- 排期 ----------

@router.get("/schedule/conflicts", response_model=list[dict], summary="全局排期冲突列表")
def list_schedule_conflicts(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[dict]:
    """列出所有存在依赖排期冲突的任务。

    采用「保留缓冲 + 冲突提示」策略：前置延期不自动改写下游计划日期，仅提示人工处理。
    """
    return task_service.all_schedule_conflicts(db)


@router.get("/schedule/health", response_model=list[TaskHealthOut], summary="任务日程健康度")
def list_schedule_health(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[TaskHealthOut]:
    """按剩余工时推算预计完成日，输出每个未完成任务的日程健康度。"""
    return [TaskHealthOut(**item) for item in task_service.schedule_health_list(db)]


@router.get("/schedule/load", response_model=list[DailyLoadOut], summary="每日负载分布")
def schedule_load(
    horizon_days: int = Query(default=30, ge=1, le=180, description="统计天数"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[DailyLoadOut]:
    """按日期统计在办任务数与剩余工时，用于识别人力冲突。"""
    return [DailyLoadOut(**item) for item in schedule_service.daily_load(db, horizon_days)]


# ---------- 模块公开 ----------

@router.get("/publications", response_model=list[PublicationOut], summary="模块发布状态列表")
def list_publications(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[PublicationOut]:
    publication = task_service.get_publication(db, IT_TASK_MODULE_KEY)
    db.commit()
    return [PublicationOut.model_validate(publication)]


@router.put("/publications/{module_key}", response_model=PublicationOut, summary="设置模块公开发布")
def set_publication(
    module_key: str,
    payload: PublicationUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> PublicationOut:
    publication = task_service.set_publication(db, module_key, payload, user_id=user.id)
    log_action(
        db, "task.publication.update", user_id=user.id, username=user.username,
        target_type="module_publication", target_id=module_key,
        after={"published": publication.published, "title": publication.title},
    )
    db.commit()
    return PublicationOut.model_validate(publication)


# ---------- 依赖关系 ----------

@router.delete("/dependencies/{dependency_id}", summary="删除依赖关系")
def delete_dependency(
    dependency_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> dict[str, str]:
    task_service.remove_dependency(db, dependency_id)
    log_action(
        db, "task.dependency.delete", user_id=user.id, username=user.username,
        target_type="task_dependency", target_id=dependency_id,
    )
    db.commit()
    return {"message": "依赖关系已删除"}


# ---------- 任务 ----------

@router.get("", response_model=list[TaskOut], summary="任务列表")
def list_tasks(
    status: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
    task_type: str | None = None,
    sla_status: str | None = Query(default=None, description="SLA 状态：ok/warning/breached/met"),
    due_before: date | None = None,
    parent_id: int | None = None,
    health: str | None = Query(
        default=None, description="日程健康度：on_track/at_risk/late/no_plan，或 risk 表示有风险及已延期"
    ),
    milestone: bool | None = Query(default=None, description="是否只看里程碑"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[TaskOut]:
    rows = task_service.list_tasks(
        db,
        status=status,
        priority=priority,
        assignee=assignee,
        category=category,
        keyword=keyword,
        task_type=task_type,
        sla_status=sla_status,
        due_before=due_before,
        parent_id=parent_id,
        health=health,
        milestone=milestone,
    )
    return [task_service.to_out(db, task) for task in rows]


@router.post("", response_model=TaskOut, summary="新建任务")
def create_task(
    payload: TaskCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> TaskOut:
    task = task_service.create_task(db, payload, owner_id=user.id)
    log_action(
        db, "task.create", user_id=user.id, username=user.username,
        target_type="work_task", target_id=task.id,
        after={"title": task.title, "status": task.status, "assignee": task.assignee},
    )
    db.commit()
    return task_service.to_out(db, task)


@router.get("/{task_id}", response_model=TaskDetailOut, summary="任务详情（含进度记录、子任务、依赖与 SLA）")
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> TaskDetailOut:
    task = task_service.get_task(db, task_id)
    critical_ids = task_service.critical_path_ids(db)
    return task_service.build_detail(db, task, critical_ids)


@router.put("/{task_id}", response_model=TaskOut, summary="编辑任务")
def update_task(
    task_id: int,
    payload: TaskUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> TaskOut:
    before = TaskOut.model_validate(task_service.get_task(db, task_id)).model_dump()
    task = task_service.update_task(db, task_id, payload)
    log_action(
        db, "task.update", user_id=user.id, username=user.username,
        target_type="work_task", target_id=task_id,
        before=before, after=payload.model_dump(exclude_unset=True),
    )
    db.commit()
    return task_service.to_out(db, task)


@router.delete("/{task_id}", summary="删除任务")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> dict[str, str]:
    task_service.delete_task(db, task_id)
    log_action(
        db, "task.delete", user_id=user.id, username=user.username,
        target_type="work_task", target_id=task_id,
    )
    db.commit()
    return {"message": "任务已删除"}


@router.patch("/{task_id}/progress", response_model=TaskOut, summary="推进任务进度")
def update_progress(
    task_id: int,
    payload: TaskProgressUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> TaskOut:
    operator = user.display_name or user.username
    task = task_service.update_progress(db, task_id, payload, operator=operator)
    log_action(
        db, "task.progress.update", user_id=user.id, username=user.username,
        target_type="work_task", target_id=task_id,
        after={
            "progress": task.progress,
            "status": task.status,
            "assignee": task.assignee,
            "note": payload.note,
        },
    )
    db.commit()
    return task_service.to_out(db, task)


@router.get("/{task_id}/dependencies", response_model=list[TaskDependencyOut], summary="任务的前置依赖")
def list_task_dependencies(
    task_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[TaskDependencyOut]:
    task_service.get_task(db, task_id)
    return [
        task_service.dependency_out(db, dep)
        for dep in task_service.list_dependencies(db, task_id)
    ]


@router.post("/{task_id}/dependencies", response_model=TaskDependencyOut, summary="新增前置依赖")
def add_task_dependency(
    task_id: int,
    payload: TaskDependencyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> TaskDependencyOut:
    dep = task_service.add_dependency(
        db, task_id, payload.depends_on_id,
        dep_type=payload.dep_type, buffer_days=payload.buffer_days,
    )
    log_action(
        db, "task.dependency.add", user_id=user.id, username=user.username,
        target_type="work_task", target_id=task_id,
        after={
            "depends_on_id": payload.depends_on_id,
            "dep_type": payload.dep_type,
            "buffer_days": payload.buffer_days,
        },
    )
    db.commit()
    return task_service.dependency_out(db, dep)
