"""信息采集 API：配置采集、ARP 采集与 IP 冲突报告。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.backups import (
    CollectionResultOut, CollectionTaskCreate, CollectionTaskOut, IpConflictOut,
)
from app.services import collector_service

router = APIRouter(prefix="/collection", tags=["信息采集"])


@router.get("/ip-conflicts", response_model=list[IpConflictOut], summary="真实 IP/MAC 冲突报告")
def list_ip_conflicts(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("collect:read")),
) -> list[IpConflictOut]:
    return collector_service.list_ip_conflicts(db)


@router.get("/tasks", response_model=list[CollectionTaskOut], summary="采集任务列表")
def list_tasks(
    task_type: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("collect:read")),
) -> list[CollectionTaskOut]:
    return collector_service.list_tasks(db, task_type=task_type)


@router.post("/tasks", response_model=CollectionTaskOut, summary="新建采集任务（支持批量设备）")
def create_task(
    payload: CollectionTaskCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("collect:write")),
) -> CollectionTaskOut:
    task = collector_service.create_task(db, payload, user.id)
    log_action(
        db, "collection.task.create", user_id=user.id, username=user.username,
        target_type="collection_task", target_id=task.id,
        after={"name": task.name, "task_type": task.task_type,
               "device_ids": collector_service._task_device_ids(task)},
    )
    db.commit()
    return collector_service._task_to_out(db, task)


@router.post("/tasks/{task_id}/run", response_model=CollectionTaskOut, summary="执行采集任务")
def run_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("collect:write")),
) -> CollectionTaskOut:
    task = collector_service.run_task(db, task_id)
    log_action(
        db, "collection.task.run", user_id=user.id, username=user.username,
        target_type="collection_task", target_id=task_id,
        after={"status": task.status, "task_type": task.task_type},
    )
    db.commit()
    return collector_service._task_to_out(db, task)


@router.get("/tasks/{task_id}/results", response_model=list[CollectionResultOut], summary="采集结果列表")
def list_results(
    task_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("collect:read")),
) -> list[CollectionResultOut]:
    return collector_service.list_results(db, task_id)


@router.delete("/tasks/{task_id}", summary="删除采集任务")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("collect:write")),
) -> dict[str, str]:
    collector_service.delete_task(db, task_id)
    log_action(
        db, "collection.task.delete", user_id=user.id, username=user.username,
        target_type="collection_task", target_id=task_id,
    )
    db.commit()
    return {"message": "采集任务已删除"}
