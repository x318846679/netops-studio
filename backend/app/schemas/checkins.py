"""周期任务打卡 Pydantic 模型。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Frequency = Literal["daily", "weekly", "monthly"]


class PeriodicTaskBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    frequency: Frequency = "daily"
    weekdays: list[int] = Field(default_factory=list)
    month_day: int | None = Field(default=None, ge=1, le=31)
    start_date: date | None = None
    end_date: date | None = None
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _trim_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("任务名称不能为空")
        return cleaned

    @field_validator("weekdays")
    @classmethod
    def _validate_weekdays(cls, value: list[int]) -> list[int]:
        cleaned = sorted({int(item) for item in value})
        if any(item < 1 or item > 7 for item in cleaned):
            raise ValueError("weekdays 只能是 1-7（周一至周日）")
        return cleaned

    @model_validator(mode="after")
    def _validate_schedule(self):
        if self.frequency == "weekly" and not self.weekdays:
            raise ValueError("每周任务至少选择一个星期")
        if self.frequency == "monthly" and self.month_day is None:
            raise ValueError("每月任务必须指定打卡日（1-31）")
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("结束日期不能早于开始日期")
        return self


class PeriodicTaskCreate(PeriodicTaskBase):
    pass


class PeriodicTaskUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=2000)
    frequency: Frequency | None = None
    weekdays: list[int] | None = None
    month_day: int | None = Field(default=None, ge=1, le=31)
    start_date: date | None = None
    end_date: date | None = None
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def _trim_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("任务名称不能为空")
        return cleaned

    @field_validator("weekdays")
    @classmethod
    def _validate_weekdays(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        cleaned = sorted({int(item) for item in value})
        if any(item < 1 or item > 7 for item in cleaned):
            raise ValueError("weekdays 只能是 1-7（周一至周日）")
        return cleaned


class PeriodicTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    frequency: str
    weekdays: list[int] = Field(default_factory=list)
    month_day: int | None = None
    start_date: date
    end_date: date | None
    enabled: bool
    created_by_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    due_today: bool = False
    checked_today: bool = False


class PeriodicCheckinCreate(BaseModel):
    checkin_date: date | None = None
    note: str | None = Field(default=None, max_length=500)


class CheckinOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    checkin_date: date
    checked_by_id: int | None = None
    note: str | None = None
    created_at: datetime | None = None


class CalendarDayOut(BaseModel):
    date: date
    expected: bool = False
    expected_count: int = 0
    checked_count: int = 0
    missed: bool = False
    future: bool = False
    task_ids: list[int] = Field(default_factory=list)
    checked_task_ids: list[int] = Field(default_factory=list)


class CalendarOut(BaseModel):
    start_date: date
    end_date: date
    today: date
    task_id: int | None = None
    total_expected: int = 0
    total_checked: int = 0
    total_missed: int = 0
    days: list[CalendarDayOut] = Field(default_factory=list)


__all__ = [
    "CalendarDayOut", "CalendarOut", "CheckinOut", "Frequency",
    "PeriodicCheckinCreate", "PeriodicTaskCreate", "PeriodicTaskOut", "PeriodicTaskUpdate",
]
