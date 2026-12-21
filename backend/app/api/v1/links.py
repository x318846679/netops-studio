"""链路管理 API：链路 / 端点 / 故障记录。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.links import (
    EndpointCreate, EndpointUpdate, FaultCreate, FaultOut, FaultResolve,
    LinkCreate, LinkDeleteCheck, LinkList, LinkOut, LinkUpdate,
)
from app.services import link_service

router = APIRouter(prefix="/links", tags=["链路管理"])


@router.get("", response_model=LinkList, summary="链路列表")
def list_links(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = None,
    link_type: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> LinkList:
    total, items = link_service.list_links(
        db, page=page, page_size=page_size, keyword=keyword,
        link_type=link_type, status=status,
    )
    return LinkList(total=total, items=items, page=page, page_size=page_size)


@router.post("", response_model=LinkOut, summary="新建链路")
def create_link(
    payload: LinkCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> LinkOut:
    link = link_service.create_link(db, payload)
    log_action(db, "link.create", user_id=user.id, username=user.username,
               target_type="link", target_id=link.id, after=payload.model_dump(mode="json"))
    db.commit()
    return link_service._enrich_link(db, link)


@router.get("/{link_id}", response_model=LinkOut, summary="链路详情")
def get_link(
    link_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> LinkOut:
    return link_service._enrich_link(db, link_service._get_link(db, link_id))


@router.put("/{link_id}", response_model=LinkOut, summary="编辑链路")
def update_link(
    link_id: int,
    payload: LinkUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> LinkOut:
    link = link_service.update_link(db, link_id, payload)
    log_action(db, "link.update", user_id=user.id, username=user.username,
               target_type="link", target_id=link_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return link_service._enrich_link(db, link)


@router.get("/{link_id}/delete-check", response_model=LinkDeleteCheck, summary="链路删除前检查")
def delete_check(
    link_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> LinkDeleteCheck:
    return link_service.delete_check(db, link_id)


@router.delete("/{link_id}", summary="删除链路")
def delete_link(
    link_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> dict[str, str]:
    link_service.delete_link(db, link_id)
    log_action(db, "link.delete", user_id=user.id, username=user.username,
               target_type="link", target_id=link_id)
    db.commit()
    return {"message": "链路已删除"}


# ---------- 端点 ----------

@router.post("/{link_id}/endpoints", summary="新增端点")
def add_endpoint(
    link_id: int,
    payload: EndpointCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> dict:
    endpoint = link_service.add_endpoint(db, link_id, payload)
    log_action(db, "link.endpoint.create", user_id=user.id, username=user.username,
               target_type="link_endpoint", target_id=endpoint.id, after=payload.model_dump())
    db.commit()
    return {"id": endpoint.id, "role": endpoint.role, "device_id": endpoint.device_id}


@router.put("/{link_id}/endpoints/{endpoint_id}", summary="编辑端点")
def update_endpoint(
    link_id: int,
    endpoint_id: int,
    payload: EndpointUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> dict:
    endpoint = link_service.update_endpoint(db, link_id, endpoint_id, payload)
    log_action(db, "link.endpoint.update", user_id=user.id, username=user.username,
               target_type="link_endpoint", target_id=endpoint_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return {"id": endpoint.id, "device_id": endpoint.device_id}


@router.delete("/{link_id}/endpoints/{endpoint_id}", summary="删除端点")
def delete_endpoint(
    link_id: int,
    endpoint_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> dict[str, str]:
    link_service.delete_endpoint(db, link_id, endpoint_id)
    log_action(db, "link.endpoint.delete", user_id=user.id, username=user.username,
               target_type="link_endpoint", target_id=endpoint_id)
    db.commit()
    return {"message": "端点已删除"}


# ---------- 故障记录 ----------

@router.get("/{link_id}/faults", response_model=list[FaultOut], summary="故障记录列表")
def list_faults(
    link_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[FaultOut]:
    return link_service.list_faults(db, link_id)


@router.post("/{link_id}/faults", response_model=FaultOut, summary="记录故障")
def add_fault(
    link_id: int,
    payload: FaultCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> FaultOut:
    fault = link_service.add_fault(db, link_id, payload)
    log_action(db, "link.fault.create", user_id=user.id, username=user.username,
               target_type="link_fault", target_id=fault.id, after=payload.model_dump())
    db.commit()
    return FaultOut.model_validate(fault)


@router.post("/{link_id}/faults/{fault_id}/resolve", response_model=FaultOut, summary="解决故障")
def resolve_fault(
    link_id: int,
    fault_id: int,
    payload: FaultResolve,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("link:write")),
) -> FaultOut:
    fault = link_service.resolve_fault(db, link_id, fault_id, payload)
    log_action(db, "link.fault.resolve", user_id=user.id, username=user.username,
               target_type="link_fault", target_id=fault_id)
    db.commit()
    return FaultOut.model_validate(fault)
