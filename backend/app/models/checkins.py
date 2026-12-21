"""周期任务打卡模型：周期计划与每日打卡记录。"""
from __future__ import annotations

from datetime import date

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class PeriodicTask(Base, TimestampMixin):
    """周期任务计划：按每天 / 每周指定星期 / 每月指定日期确定应打卡日期。"""

    __tablename__ = "periodic_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    frequency: Mapped[str] = mapped_column(
        String(16), nullable=False, default="daily", comment="daily/weekly/monthly"
    )
    #: 每周模式：ISO 星期 1..7（周一=1）
    weekdays: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    #: 每月模式：1..31；当月无该日时按月末最后一天
    month_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    checkins: Mapped[list["PeriodicTaskCheckin"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class PeriodicTaskCheckin(Base, TimestampMixin):
    """周期任务某一天的打卡记录。"""

    __tablename__ = "periodic_task_checkins"
    __table_args__ = (
        UniqueConstraint("task_id", "checkin_date", name="uq_periodic_checkin_task_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("periodic_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    checkin_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    checked_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    task: Mapped[PeriodicTask] = relationship(back_populates="checkins")


__all__ = ["PeriodicTask", "PeriodicTaskCheckin"]
