"""网络工具 API：测试执行、历史记录与批量管理。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.tools import (
    ToolBatchDeleteRequest,
    ToolBatchDeleteResult,
    ToolRunRequest,
    ToolTaskListOut,
    ToolTaskOut,
    ToolTypeOut,
)
from app.services import network_tool_service

router = APIRouter(prefix="/tools", tags=["网络工具"])


@router.get("/types", response_model=list[ToolTypeOut], summary="支持的网络测试类型")
def tool_types(
    _user: User = Depends(require_permission("tool:read")),
) -> list[ToolTypeOut]:
    return [ToolTypeOut(**item) for item in network_tool_service.SUPPORTED_TOOLS]


@router.post("/run", response_model=ToolTaskOut, summary="执行网络测试（支持批量目标）")
def run_tool(
    payload: ToolRunRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("tool:write")),
) -> ToolTaskOut:
    task = network_tool_service.run_batch(db, payload, user)
    return network_tool_service.task_to_out(task)


@router.get("/tasks", response_model=ToolTaskListOut, summary="网络测试任务历史")
def list_tasks(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("tool:read")),
) -> ToolTaskListOut:
    total, rows = network_tool_service.list_tasks(db, limit=limit, offset=offset)
    return ToolTaskListOut(
        total=total,
        items=[network_tool_service.task_to_out(row, include_results=False) for row in rows],
    )


@router.post("/tasks/batch-delete", response_model=ToolBatchDeleteResult, summary="批量删除测试任务")
def batch_delete_tasks(
    payload: ToolBatchDeleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("tool:write")),
) -> ToolBatchDeleteResult:
    deleted, missing = network_tool_service.delete_tasks(db, payload.ids)
    log_action(
        db,
        "tool.batch_delete",
        user_id=user.id,
        username=user.username,
        target_type="network_tool_task",
        after={"deleted": deleted, "missing": missing},
        commit=False,
    )
    db.commit()
    return ToolBatchDeleteResult(deleted=deleted, missing=missing)


@router.get("/tasks/{task_id}", response_model=ToolTaskOut, summary="网络测试任务详情")
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("tool:read")),
) -> ToolTaskOut:
    return network_tool_service.task_to_out(network_tool_service.get_task(db, task_id))


@router.delete("/tasks/{task_id}", summary="删除测试任务")
def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("tool:write")),
) -> dict[str, str]:
    network_tool_service.delete_task(db, task_id)
    log_action(
        db,
        "tool.delete",
        user_id=user.id,
        username=user.username,
        target_type="network_tool_task",
        target_id=task_id,
        commit=False,
    )
    db.commit()
    return {"message": "网络测试任务已删除"}
