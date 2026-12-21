"""IT 工作任务进度管理相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.tickets import PublicTicketBoardOut

TaskStatus = Literal["pending", "in_progress", "blocked", "done"]
TaskPriority = Literal["low", "medium", "high", "urgent"]
TaskType = Literal["incident", "request", "change", "task"]
TaskEntryType = Literal["progress", "status", "note"]
#: 依赖类型：FS 完成-开始 / SS 开始-开始 / FF 完成-完成 / SF 开始-完成
DepType = Literal["FS", "SS", "FF", "SF"]

#: 模块公开发布开关使用的模块标识
IT_TASK_MODULE_KEY = "it_tasks"

#: 状态中文标签（错误提示与前端展示共用）
TASK_STATUS_LABELS = {
    "pending": "待处理",
    "in_progress": "进行中",
    "blocked": "已阻塞",
    "done": "已完成",
}


class ProgressEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    progress: int
    status: str
    note: str | None
    operator: str | None
    entry_type: str = "progress"
    created_at: datetime | None = None


class TaskSlaOut(BaseModel):
    """SLA 计算结果：响应时限与解决时限分离，含达成、超期与临期判定。"""

    status: str
    priority: str
    priority_label: str
    response_minutes: int
    resolution_minutes: int
    business_hours_only: bool
    response_elapsed_minutes: int
    response_remaining_minutes: int
    response_met: bool | None
    response_breached: bool
    response_percent: float
    resolution_elapsed_minutes: int
    resolution_remaining_minutes: int
    resolution_met: bool | None
    resolution_breached: bool
    resolution_percent: float
    paused_minutes: int
    paused: bool


class TaskDependencyOut(BaseModel):
    """任务前置依赖。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    depends_on_id: int
    depends_on_title: str | None = None
    depends_on_status: str | None = None
    depends_on_progress: int | None = None
    dep_type: str = "FS"
    buffer_days: float = 0.0
    created_at: datetime | None = None


class WorkingCalendarOut(BaseModel):
    """工作日历：定义哪些时段算有效工作时间。"""

    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    description: str | None = None
    weekdays: list[int] = Field(default_factory=list)
    time_windows: list[dict] = Field(default_factory=list)
    holidays: list[str] = Field(default_factory=list)
    hours_per_day: float = 8.0
    is_default: bool = False
    updated_at: datetime | None = None


class WorkingCalendarUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=1000)
    weekdays: list[int] | None = None
    time_windows: list[dict] | None = None
    holidays: list[str] | None = None
    hours_per_day: float | None = Field(default=None, gt=0, le=24)


class TaskScheduleOut(BaseModel):
    """排期推演结果：推算窗口、日历与依赖冲突。"""

    calendar_key: str
    calendar_label: str
    duration_days: float = 0.0
    projected_start: str | None = None
    projected_end: str | None = None
    conflicts: list[str] = Field(default_factory=list)


class TaskHealthOut(BaseModel):
    """日程健康度：预计完成日与预计延期天数。"""

    health: str
    health_label: str
    projected_end: str | None = None
    delay_days: int | None = None
    remaining_hours: float = 0.0


class DailyLoadOut(BaseModel):
    """每日负载：用于识别人力冲突。"""

    date: str
    task_count: int
    remaining_hours: float


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str | None
    status: str
    priority: str
    progress: int
    assignee: str | None
    category: str | None
    due_date: date | None
    owner_id: int | None
    task_type: str = "task"
    impact: int | None = None
    urgency: int | None = None
    parent_id: int | None = None
    start_date: date | None = None
    estimate_hours: float | None = None
    spent_hours: float | None = None
    labels: list[str] = Field(default_factory=list)
    blocked_reason: str | None = None
    sla_status: str | None = None
    # ---- 排期字段 ----
    baseline_start_date: date | None = None
    baseline_due_date: date | None = None
    baseline_variance_days: int | None = None
    duration_days: float | None = None
    is_milestone: bool = False
    calendar_key: str | None = None
    actual_start_at: datetime | None = None
    actual_end_at: datetime | None = None
    health: str | None = None
    health_label: str | None = None
    delay_days: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("labels", mode="before")
    @classmethod
    def _labels_never_none(cls, value: object) -> object:
        """labels 为可空 JSON 列，空值统一规整为空列表。"""
        return [] if value is None else value


class TaskDetailOut(TaskOut):
    entries: list[ProgressEntryOut] = Field(default_factory=list)
    subtasks: list[TaskOut] = Field(default_factory=list)
    dependencies: list[TaskDependencyOut] = Field(default_factory=list)
    dependents: list[TaskDependencyOut] = Field(default_factory=list)
    sla: TaskSlaOut | None = None
    first_responded_at: datetime | None = None
    resolved_at: datetime | None = None
    on_critical_path: bool = False
    schedule: TaskScheduleOut | None = None
    remaining_hours: float = 0.0


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: TaskStatus = "pending"
    priority: TaskPriority = "medium"
    progress: int = Field(default=0, ge=0, le=100)
    assignee: str | None = Field(default=None, max_length=64)
    category: str | None = Field(default=None, max_length=64)
    due_date: date | None = None
    task_type: TaskType = "task"
    impact: int | None = Field(default=None, ge=1, le=3)
    urgency: int | None = Field(default=None, ge=1, le=3)
    parent_id: int | None = None
    start_date: date | None = None
    estimate_hours: float | None = Field(default=None, ge=0, le=100000)
    spent_hours: float | None = Field(default=None, ge=0, le=100000)
    labels: list[str] = Field(default_factory=list, max_length=20)
    blocked_reason: str | None = Field(default=None, max_length=2000)
    duration_days: float | None = Field(default=None, ge=0, le=10000)
    is_milestone: bool = False
    calendar_key: str | None = Field(default=None, max_length=32)

    @field_validator("labels")
    @classmethod
    def _clean_labels(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            label = item.strip()
            if label and label not in cleaned:
                cleaned.append(label)
        return cleaned


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    assignee: str | None = Field(default=None, max_length=64)
    category: str | None = Field(default=None, max_length=64)
    due_date: date | None = None
    task_type: TaskType | None = None
    impact: int | None = Field(default=None, ge=1, le=3)
    urgency: int | None = Field(default=None, ge=1, le=3)
    parent_id: int | None = None
    start_date: date | None = None
    estimate_hours: float | None = Field(default=None, ge=0, le=100000)
    spent_hours: float | None = Field(default=None, ge=0, le=100000)
    labels: list[str] | None = Field(default=None, max_length=20)
    blocked_reason: str | None = Field(default=None, max_length=2000)
    duration_days: float | None = Field(default=None, ge=0, le=10000)
    is_milestone: bool | None = None
    calendar_key: str | None = Field(default=None, max_length=32)

    @field_validator("labels")
    @classmethod
    def _clean_labels(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for item in value:
            label = item.strip()
            if label and label not in cleaned:
                cleaned.append(label)
        return cleaned


class TaskProgressUpdate(BaseModel):
    progress: int | None = Field(default=None, ge=0, le=100)
    status: TaskStatus | None = None
    assignee: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=2000)
    blocked_reason: str | None = Field(default=None, max_length=2000)
    entry_type: TaskEntryType = "progress"


class TaskStatistics(BaseModel):
    total: int
    pending: int
    in_progress: int
    blocked: int
    done: int
    overdue: int
    completion_rate: float
    average_progress: float
    sla_breached: int = 0
    sla_warning: int = 0
    sla_met_rate: float = 0.0
    mttr_hours: float | None = None
    unassigned: int = 0
    # ---- 排期统计 ----
    at_risk: int = 0
    delayed: int = 0
    unplanned: int = 0
    milestones: int = 0
    baseline_variance: int = 0


class TaskWorkloadItem(BaseModel):
    """按负责人聚合的工作负载。"""

    assignee: str
    total: int
    pending: int
    in_progress: int
    blocked: int
    done: int
    average_progress: float
    overdue: int


class PublicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    module_key: str
    published: bool
    title: str | None = None
    updated_at: datetime | None = None


class PublicationUpdate(BaseModel):
    published: bool
    title: str | None = Field(default=None, max_length=120)


class SlaPolicyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    priority: str
    label: str
    response_minutes: int
    resolution_minutes: int
    business_hours_only: bool
    description: str | None = None
    updated_at: datetime | None = None


class SlaPolicyUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=32)
    response_minutes: int | None = Field(default=None, gt=0, le=100000)
    resolution_minutes: int | None = Field(default=None, gt=0, le=1000000)
    business_hours_only: bool | None = None
    description: str | None = Field(default=None, max_length=1000)


class PriorityMatrixOut(BaseModel):
    """ITIL 影响面 × 紧急度推导矩阵，供前端自动推导优先级。"""

    impacts: dict[str, str]
    urgencies: dict[str, str]
    matrix: dict[str, dict[str, str]]


class WorkflowOut(BaseModel):
    """状态流转矩阵与任务类型等枚举。"""

    statuses: dict[str, str]
    transitions: dict[str, list[str]]
    task_types: dict[str, str]
    entry_types: dict[str, str]
    priority_labels: dict[str, str]


class TaskDependencyCreate(BaseModel):
    depends_on_id: int
    dep_type: DepType = "FS"
    buffer_days: float = Field(default=0.0, ge=0, le=365)


class PublicTaskOut(BaseModel):
    """公开视图：仅暴露允许对外展示的字段，隐藏描述正文与内部备注。"""

    id: int
    title: str
    status: str
    priority: str
    progress: int
    assignee: str | None
    due_date: date | None
    task_type: str = "task"
    sla_status: str | None = None


class PublicModuleOut(BaseModel):
    module_key: str
    title: str
    tasks: list[PublicTaskOut] = Field(default_factory=list)


class PublicHomeOut(BaseModel):
    app_name: str
    published: list[PublicModuleOut] = Field(default_factory=list)
    ticket_board: PublicTicketBoardOut | None = None


class TaskAiDraftIn(BaseModel):
    """自然语言生成任务草稿的请求。"""

    text: str = Field(min_length=1, max_length=4000)


class TaskAiDraft(BaseModel):
    """AI 生成的新任务草稿，只供前端审核确认，不直接写库。"""

    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    task_type: TaskType = "task"
    priority: TaskPriority = "medium"
    impact: int | None = Field(default=None, ge=1, le=3)
    urgency: int | None = Field(default=None, ge=1, le=3)
    estimate_hours: float | None = Field(default=None, ge=0, le=100000)
    duration_days: float | None = Field(default=None, ge=0, le=10000)
    labels: list[str] = Field(default_factory=list, max_length=20)
    category: str | None = Field(default=None, max_length=64)
    source: Literal["ai", "rule"] = "rule"
    confidence: float = Field(default=0.0, ge=0, le=1)
    explanation: str = ""
