"""IT 工作任务进度管理模型：work_tasks / task_progress_entries / module_publications / sla_policies / task_dependencies。

设计参考全球专业实践：
- ITIL 影响面×紧急度矩阵推导优先级（Jira / ServiceNow / Linear / Asana 通行做法）
- 响应时限与解决时限分离，服务级协议（SLA）策略独立成表可配置
- 父子任务层级与前置依赖（Jira subtask / Asana subtask / Linear dependency）
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class WorkTask(Base, TimestampMixin):
    """IT 工作任务：按状态流转并记录进度百分比。"""

    __tablename__ = "work_tasks"
    __table_args__ = (
        Index("ix_work_tasks_status_due", "status", "due_date"),
        Index("ix_work_tasks_parent", "parent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="medium", index=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    assignee: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # ---- ITIL 分类与优先级推导 ----
    task_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="task", index=True,
        comment="任务类型：incident 故障事件 / request 服务请求 / change 变更 / task 任务",
    )
    impact: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="影响面 1-3")
    urgency: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="紧急度 1-3")

    # ---- 计划与工时 ----
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("work_tasks.id", ondelete="CASCADE"), nullable=True
    )
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimate_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    spent_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    labels: Mapped[list[str] | None] = mapped_column(JSON, nullable=True, comment="标签列表")

    # ---- 排期：计划基线 / 工期 / 里程碑 ----
    #: 计划基线：首次设定计划时间时冻结，后续改期不覆盖，用于计算「基线偏差」
    baseline_start_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, comment="计划开始日期基线（首次设定时冻结）"
    )
    baseline_due_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, comment="计划截止日期基线（首次设定时冻结）"
    )
    #: 工期（工作日）：排程用，与工时区分——2 人并行 4 小时工时也是 1 天工期
    duration_days: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="工期（工作日），默认按每日 8 小时工时折算"
    )
    #: 里程碑：零工期的关键节点标记，如「割接完成」「验收通过」
    is_milestone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否里程碑（零工期节点）"
    )
    #: 绑定的工作日历（决定哪些时段算有效工作时间）
    calendar_key: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True, comment="工作日历标识，缺省用默认日历"
    )
    #: 实际起止时间（与计划时间双轨，便于统计实际耗时与延期）
    actual_start_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, comment="实际开始时间（首次推进到进行中时记录）"
    )
    actual_end_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, comment="实际完成时间"
    )

    # ---- 流程控制 ----
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sla_paused_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sla_paused_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    entries: Mapped[list["TaskProgressEntry"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="TaskProgressEntry.id",
    )
    parent: Mapped["WorkTask | None"] = relationship(
        back_populates="children", remote_side=[id], foreign_keys=[parent_id]
    )
    children: Mapped[list["WorkTask"]] = relationship(
        back_populates="parent", cascade="all, delete", foreign_keys=[parent_id]
    )


class TaskProgressEntry(Base, TimestampMixin):
    """任务进度变更记录，用于进度时间线与 SLA 首次响应追溯。"""

    __tablename__ = "task_progress_entries"
    __table_args__ = (
        Index("ix_task_entries_task_created", "task_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("work_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    operator: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entry_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="progress",
        comment="记录类型：progress 进度 / status 状态流转 / note 工作笔记",
    )

    task: Mapped[WorkTask] = relationship(back_populates="entries")


class ModulePublication(Base, TimestampMixin):
    """模块公开发布开关。module_key 为主键，后续其他模块可复用同一机制。"""

    __tablename__ = "module_publications"

    module_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class SlaPolicy(Base, TimestampMixin):
    """按优先级的服务级协议策略。响应时限与解决时限分离，计时口径可配置。"""

    __tablename__ = "sla_policies"

    priority: Mapped[str] = mapped_column(String(16), primary_key=True)
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    response_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    business_hours_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True,
        comment="True 按工作时段计时，False 按自然时间连续计时",
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class TaskDependency(Base, TimestampMixin):
    """任务前置依赖：depends_on_id 必须先完成，task_id 才能推进。

    依赖类型参照 Asana / MS Project 通行做法：
    - FS（完成-开始）：前置完成后本任务才能开始，默认类型
    - SS（开始-开始）：本任务在前置开始后即可开始
    - FF（完成-完成）：本任务不得早于前置完成
    - SF（开始-完成）：前置开始后本任务才需完成
    """

    __tablename__ = "task_dependencies"
    __table_args__ = (
        UniqueConstraint("task_id", "depends_on_id", name="uq_task_dependency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("work_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    depends_on_id: Mapped[int] = mapped_column(
        ForeignKey("work_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dep_type: Mapped[str] = mapped_column(
        String(4), nullable=False, default="FS",
        comment="依赖类型：FS 完成-开始 / SS 开始-开始 / FF 完成-完成 / SF 开始-完成",
    )
    #: 缓冲时间（工作日）：前置延期在缓冲内则不算冲突，超出缓冲才提示
    buffer_days: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, comment="缓冲时间（工作日），超出才判定为冲突"
    )


class WorkingCalendar(Base, TimestampMixin):
    """工作日历：定义哪些时段算「有效工作时间」。

    参考 ServiceNow working_time / schedule 模型，支持多套日历并存：
    - 5×8 标准工作日（周一至周五 09:00-18:00）
    - 7×24 值班（故障事件走此日历，自然时间连续计时）
    - 夜间维护窗口（变更类任务走此日历）
    """

    __tablename__ = "working_calendars"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 工作日星期集合（0=周一 … 6=周日）
    weekdays: Mapped[list[int] | None] = mapped_column(
        JSON, nullable=True, comment="工作日星期列表，0=周一"
    )
    #: 每日工作时段，形如 [{"start":"09:00","end":"12:00"},{"start":"13:00","end":"18:00"}]
    time_windows: Mapped[list[dict] | None] = mapped_column(
        JSON, nullable=True, comment="每日工作时段列表，支持一天多段"
    )
    #: 节假日例外（日期字符串列表），这些日期不计入工作时长
    holidays: Mapped[list[str] | None] = mapped_column(
        JSON, nullable=True, comment="节假日例外日期列表（YYYY-MM-DD）"
    )
    #: 每日工时（用于工时与工期折算）
    hours_per_day: Mapped[float] = mapped_column(
        Float, nullable=False, default=8.0, comment="每日有效工时（小时）"
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否系统默认日历"
    )
