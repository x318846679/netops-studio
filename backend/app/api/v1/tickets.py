"""IT 工单 API：CRUD、冲突检测、并行聚合、智能派单与复杂度分析。"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.core.errors import ConflictError
from app.models.auth import User
from app.schemas.tickets import (
    TicketActionOut,
    TicketAggregateRequest,
    TicketApplyAnalysisRequest,
    TicketAssignRequest,
    TicketAssignResult,
    TicketAssignee,
    TicketBatchAssignRequest,
    TicketComplexityOut,
    TicketConflictCheck,
    TicketConflictOut,
    TicketCompleteRequest,
    TicketCreate,
    TicketOut,
    TicketWecomImportOut,
    TicketQuickWindowOut,
    TicketUpdate,
    TicketWecomPullOut,
    TicketWecomPullRequest,
    TicketWecomSyncOut,
    TicketWecomSyncRequest,
)
from app.services import ticket_service, ticket_wecom_service

router = APIRouter(prefix="/tickets", tags=["IT 工单"])


@router.get("", response_model=list[TicketOut], summary="工单列表")
def list_tickets(
    status: str | None = None,
    urgency: str | None = None,
    assignee_id: int | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("ticket:read")),
) -> list[TicketOut]:
    return ticket_service.list_tickets(
        db, status=status, urgency=urgency, assignee_id=assignee_id, start=start, end=end
    )


@router.get("/quick-window", response_model=TicketQuickWindowOut, summary="工程师快捷窗口")
def quick_window(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:read")),
) -> TicketQuickWindowOut:
    return ticket_service.quick_window(db, user.id)


@router.get("/assignees", response_model=list[TicketAssignee], summary="可派单人员与权重")
def list_assignees(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("ticket:read")),
) -> list[TicketAssignee]:
    return ticket_service.list_assignees(db)


@router.post("/batch-assign", response_model=list[TicketAssignResult], summary="批量智能派单")
def batch_assign(
    payload: TicketBatchAssignRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> list[TicketAssignResult]:
    ticket_ids = payload.ticket_ids if payload is not None and payload.ticket_ids else None
    if ticket_ids is None:
        results = ticket_service.auto_assign(
            db, only_pending=payload.only_pending if payload is not None else True
        )
    else:
        results = []
        for ticket_id in ticket_ids:
            results.extend(ticket_service.auto_assign(db, ticket_id=ticket_id, only_pending=False))
    for item in results:
        log_action(
            db, "ticket.assign", user_id=user.id, username=user.username,
            target_type="it_ticket", target_id=item.ticket.id,
            after={"assigned_to_id": item.ticket.assigned_to_id, "status": item.ticket.status},
            commit=False,
        )
    db.commit()
    return results


@router.post("/wecom-import", response_model=TicketWecomImportOut, summary="导入企微导出表格并更新工单状态")
async def import_wecom_status(
    file: Annotated[UploadFile, File(description="企微导出的 CSV 或 XLSX 文件")],
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketWecomImportOut:
    raw = await file.read()
    result = ticket_wecom_service.import_statuses(
        db, raw=raw, filename=file.filename or "wecom-export.csv"
    )
    log_action(
        db, "ticket.wecom.import", user_id=user.id, username=user.username,
        target_type="it_ticket",
        after={
            "total": result.total, "updated": result.updated,
            "unchanged": result.unchanged, "skipped": result.skipped,
            "failed": result.failed, "filename": file.filename,
        },
        commit=False,
    )
    db.commit()
    return result


@router.post("/wecom-pull", response_model=TicketWecomPullOut, summary="从企业微信智能表格反向同步工单")
def pull_wecom_sheet(
    payload: TicketWecomPullRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketWecomPullOut:
    result = ticket_wecom_service.pull_tickets(
        db, codes=payload.codes if payload else None
    )
    log_action(
        db, "ticket.wecom.pull", user_id=user.id, username=user.username,
        target_type="it_ticket",
        after={
            "total": result.total, "applied": result.applied, "conflicts": result.conflicts,
            "skipped": result.skipped, "failed": result.failed,
        },
        commit=False,
    )
    db.commit()
    return result


@router.post("/wecom-sync", response_model=TicketWecomSyncOut, summary="同步工单到企业微信智能表格")
def sync_wecom_sheet(
    payload: TicketWecomSyncRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketWecomSyncOut:
    result = ticket_wecom_service.sync_tickets(
        db,
        ticket_ids=payload.ticket_ids if payload else None,
        include_cancelled=payload.include_cancelled if payload else False,
    )
    log_action(
        db, "ticket.wecom.sync", user_id=user.id, username=user.username,
        target_type="it_ticket",
        after={
            "total": result.total, "added": result.added, "updated": result.updated,
            "skipped": result.skipped, "failed": result.failed,
        },
        commit=False,
    )
    db.commit()
    return result


@router.post("/{ticket_id}/conflicts", response_model=TicketConflictOut, summary="检测工单时间冲突")
def check_conflicts(
    ticket_id: int,
    payload: TicketConflictCheck | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("ticket:read")),
) -> TicketConflictOut:
    ticket = ticket_service.get_ticket(db, ticket_id)
    start = payload.start_at if payload is not None and payload.start_at is not None else ticket.start_at
    end = payload.end_at if payload is not None and payload.end_at is not None else ticket.end_at
    assignee_id = (
        payload.assignee_id
        if payload is not None and payload.assignee_id is not None
        else ticket.assigned_to_id
    )
    merge_group = (
        payload.merge_group
        if payload is not None and payload.merge_group is not None
        else ticket.merge_group
    )
    rows = ticket_service.find_conflicts(
        db, start, end, assignee_id, exclude_id=ticket.id, merge_group=merge_group
    )
    conflicts = [ticket_service.to_out(db, row) for row in rows]
    if assignee_id is None:
        message = "工单未指定负责人，暂无时间冲突。"
    elif conflicts:
        codes = "、".join(item.code for item in conflicts)
        message = f"该负责人在此期间已有 {len(conflicts)} 个工单冲突：{codes}"
    else:
        message = "未发现时间冲突。"
    return TicketConflictOut(has_conflict=bool(conflicts), conflicts=conflicts, message=message)


@router.post("/{ticket_id}/aggregate", summary="设置并行聚合组")
def aggregate_ticket(
    ticket_id: int,
    payload: TicketAggregateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> dict[str, object]:
    ticket_service.get_ticket(db, ticket_id)
    group = ticket_service.set_merge_group(db, [ticket_id, *payload.ticket_ids])
    log_action(
        db, "ticket.aggregate", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id, after={"merge_group": group},
        commit=False,
    )
    db.commit()
    return {"merge_group": group, "ticket_count": len(payload.ticket_ids) + 1}


@router.post("/{ticket_id}/unaggregate", summary="取消并行聚合组")
def unaggregate_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> dict[str, object]:
    ticket_service.clear_merge_group(db, ticket_id)
    log_action(
        db, "ticket.unaggregate", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id, after={"merge_group": None},
        commit=False,
    )
    db.commit()
    return {"message": "已取消并行聚合", "merge_group": None}


@router.post("/{ticket_id}/analyze", response_model=TicketComplexityOut, summary="AI/规则分析复杂度")
def analyze_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketComplexityOut:
    ticket = ticket_service.get_ticket(db, ticket_id)
    result = ticket_service.analyze_complexity(db, ticket, user)
    log_action(
        db, "ticket.analyze", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        after={"complexity": result.level, "complexity_score": result.score, "source": result.source},
        commit=False,
    )
    db.commit()
    return result


@router.post("/{ticket_id}/complete", response_model=TicketOut, summary="完成工单")
def complete_ticket(
    ticket_id: int,
    payload: TicketCompleteRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketOut:
    actual_minutes = payload.actual_minutes if payload is not None else None
    ticket = ticket_service.complete_ticket(db, ticket_id, actual_minutes=actual_minutes)
    log_action(
        db, "ticket.complete", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        after={"status": ticket.status, "actual_minutes": ticket.actual_minutes},
        commit=False,
    )
    db.commit()
    return ticket_service.to_out(db, ticket)


@router.post("/{ticket_id}/assign", response_model=TicketAssignResult, summary="指派工单")
def assign_ticket(
    ticket_id: int,
    payload: TicketAssignRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketAssignResult:
    ticket = ticket_service.get_ticket(db, ticket_id)
    ticket_service.ensure_not_suspended(ticket, "派单")
    assignee_id = payload.assignee_id if payload is not None else None
    if assignee_id is None:
        result = ticket_service.auto_assign(db, ticket_id=ticket_id, only_pending=False)[0]
    else:
        result = ticket_service.assign_to_assignee(db, ticket_id, assignee_id)
    log_action(
        db, "ticket.assign", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        after={"assigned_to_id": result.ticket.assigned_to_id, "status": result.ticket.status},
        commit=False,
    )
    db.commit()
    return result


@router.post("/{ticket_id}/suspend", response_model=TicketOut, summary="挂起工单")
def suspend_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketOut:
    ticket = ticket_service.suspend_ticket(db, ticket_id)
    log_action(
        db, "ticket.suspend", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        after={"status": ticket.status}, commit=False,
    )
    db.commit()
    return ticket_service.to_out(db, ticket)


@router.post("/{ticket_id}/resume", response_model=TicketOut, summary="恢复工单")
def resume_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketOut:
    ticket = ticket_service.resume_ticket(db, ticket_id)
    log_action(
        db, "ticket.resume", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        after={"status": ticket.status, "assigned_to_id": ticket.assigned_to_id},
        commit=False,
    )
    db.commit()
    return ticket_service.to_out(db, ticket)


@router.post("/{ticket_id}/apply-analysis", summary="应用分析结果中的可执行动作")
def apply_analysis(
    ticket_id: int,
    payload: TicketApplyAnalysisRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> dict[str, object]:
    ticket = ticket_service.get_ticket(db, ticket_id)
    actions: list[TicketActionOut] = payload.actions
    applied = ticket_service.apply_actions(db, ticket, actions)
    log_action(
        db, "ticket.apply_analysis", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        after={"applied": applied, "status": ticket.status}, commit=False,
    )
    db.commit()
    return {"ticket": ticket_service.to_out(db, ticket), "applied": applied}


@router.get("/{ticket_id}", response_model=TicketOut, summary="工单详情")
def get_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("ticket:read")),
) -> TicketOut:
    return ticket_service.to_out(db, ticket_service.get_ticket(db, ticket_id))


@router.patch("/{ticket_id}", response_model=TicketOut, summary="编辑工单")
def update_ticket(
    ticket_id: int,
    payload: TicketUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketOut:
    before = ticket_service.to_out(db, ticket_service.get_ticket(db, ticket_id)).model_dump()
    ticket = ticket_service.update_ticket(db, ticket_id, payload)
    log_action(
        db, "ticket.update", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        before=before, after=payload.model_dump(exclude_unset=True),
        commit=False,
    )
    db.commit()
    return ticket_service.to_out(db, ticket)


@router.delete("/{ticket_id}", summary="删除工单")
def delete_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> dict[str, str]:
    ticket_service.delete_ticket(db, ticket_id)
    log_action(
        db, "ticket.delete", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket_id,
        commit=False,
    )
    db.commit()
    return {"message": "工单已删除"}


@router.post("", response_model=TicketOut, summary="新建工单")
def create_ticket(
    payload: TicketCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ticket:write")),
) -> TicketOut:
    ticket = ticket_service.create_ticket(db, payload, user.id)
    log_action(
        db, "ticket.create", user_id=user.id, username=user.username,
        target_type="it_ticket", target_id=ticket.id,
        after={"code": ticket.code, "title": ticket.title, "status": ticket.status},
        commit=False,
    )
    db.commit()
    return ticket_service.to_out(db, ticket)
