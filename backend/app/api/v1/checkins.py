"""周期任务打卡 API：周期计划 CRUD、打卡/取消打卡与日历数据。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.checkins import (
    CalendarOut,
    CheckinOut,
    PeriodicCheckinCreate,
    PeriodicTaskCreate,
    PeriodicTaskOut,
    PeriodicTaskUpdate,
)
from app.services import checkin_service

router = APIRouter(prefix="/checkins", tags=["周期任务打卡"])


@router.get("/tasks", response_model=list[PeriodicTaskOut], summary="周期任务列表")
def list_tasks(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> list[PeriodicTaskOut]:
    return checkin_service.list_tasks(db)


@router.post("/tasks", response_model=PeriodicTaskOut, summary="新建周期任务")
def create_task(
    payload: PeriodicTaskCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> PeriodicTaskOut:
    task = checkin_service.create_task(db, payload, user.id)
    log_action(
        db, "checkin.task.create", user_id=user.id, username=user.username,
        target_type="periodic_task", target_id=task.id,
        after={
            "name": task.name, "frequency": task.frequency,
            "weekdays": task.weekdays, "month_day": task.month_day,
            "start_date": str(task.start_date), "end_date": str(task.end_date) if task.end_date else None,
        },
        commit=False,
    )
    db.commit()
    return next(item for item in checkin_service.list_tasks(db) if item.id == task.id)


@router.put("/tasks/{task_id}", response_model=PeriodicTaskOut, summary="编辑周期任务")
def update_task(
    task_id: int,
    payload: PeriodicTaskUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> PeriodicTaskOut:
    task = checkin_service.update_task(db, task_id, payload)
    log_action(
        db, "checkin.task.update", user_id=user.id, username=user.username,
        target_type="periodic_task", target_id=task_id,
        after=payload.model_dump(exclude_unset=True, mode="json"),
        commit=False,
    )
    db.commit()
    db.refresh(task)
    return next(item for item in checkin_service.list_tasks(db) if item.id == task_id)


@router.delete("/tasks/{task_id}", summary="删除周期任务")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> dict[str, str]:
    checkin_service.delete_task(db, task_id)
    log_action(
        db, "checkin.task.delete", user_id=user.id, username=user.username,
        target_type="periodic_task", target_id=task_id, commit=False,
    )
    db.commit()
    return {"message": "周期任务已删除"}


@router.post("/tasks/{task_id}/checkin", response_model=CheckinOut, summary="周期任务打卡")
def checkin_task(
    task_id: int,
    payload: PeriodicCheckinCreate | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> CheckinOut:
    record = checkin_service.checkin_task(
        db, task_id, payload or PeriodicCheckinCreate(), user.id
    )
    log_action(
        db, "checkin.task.checkin", user_id=user.id, username=user.username,
        target_type="periodic_task", target_id=task_id,
        after={"checkin_date": str(record.checkin_date)},
        commit=False,
    )
    db.commit()
    db.refresh(record)
    return checkin_service.checkin_to_out(record)


@router.delete("/tasks/{task_id}/checkin", summary="取消周期任务打卡")
def delete_checkin(
    task_id: int,
    checkin_date: date | None = Query(default=None, alias="date"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("task:write")),
) -> dict[str, str]:
    target = checkin_date or date.today()
    checkin_service.delete_checkin(db, task_id, target)
    log_action(
        db, "checkin.task.uncheck", user_id=user.id, username=user.username,
        target_type="periodic_task", target_id=task_id,
        after={"checkin_date": str(target)},
        commit=False,
    )
    db.commit()
    return {"message": "已取消打卡"}


@router.get("/calendar", response_model=CalendarOut, summary="打卡日历（GitHub 风格热力图数据）")
def get_calendar(
    task_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("task:read")),
) -> CalendarOut:
    return checkin_service.calendar_days(
        db, task_id=task_id, start_date=start_date, end_date=end_date
    )
