"""链路管理业务逻辑。"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device, DeviceInterface
from app.models.network import (
    IpAddress,
    Link,
    LinkEndpoint,
    LinkFault,
    TopologyEdge,
    Vlan,
    Vrf,
)
from app.schemas.links import EndpointCreate, FaultCreate, LinkCreate, LinkDeleteCheck, LinkUpdate


def _enrich_link(db: Session, link: Link):
    from app.schemas.links import EndpointOut, LinkOut

    endpoints = []
    for ep in db.scalars(
        select(LinkEndpoint).where(LinkEndpoint.link_id == link.id).order_by(LinkEndpoint.role)
    ):
        data = EndpointOut.model_validate(ep).model_dump()
        device = db.get(Device, ep.device_id)
        data["device_name"] = device.name if device else None
        data["device_ip"] = device.management_ip if device else None
        if ep.interface_id:
            iface = db.get(DeviceInterface, ep.interface_id)
            data["interface_name"] = iface.name if iface else None
        endpoints.append(EndpointOut(**data))

    fault_count = db.scalar(select(func.count()).select_from(LinkFault).where(LinkFault.link_id == link.id)) or 0
    active_fault_count = db.scalar(
        select(func.count()).select_from(LinkFault).where(
            LinkFault.link_id == link.id, LinkFault.resolved_at.is_(None)
        )
    ) or 0

    redundant_name = None
    if link.redundant_link_id:
        redundant = db.get(Link, link.redundant_link_id)
        redundant_name = redundant.name if redundant else None
    vlan_name = db.get(Vlan, link.vlan_id).name if link.vlan_id and db.get(Vlan, link.vlan_id) else None
    vrf_name = db.get(Vrf, link.vrf_id).name if link.vrf_id and db.get(Vrf, link.vrf_id) else None

    ordered = sorted(endpoints, key=lambda item: item.role)
    endpoint_parts: list[str] = []
    port_parts: list[str] = []
    for ep in ordered:
        device_name = ep.device_name or f"设备{ep.device_id}"
        if ep.interface_name:
            endpoint_parts.append(f"{device_name} {ep.interface_name}")
            port_parts.append(ep.interface_name)
        else:
            endpoint_parts.append(device_name)
    endpoint_label = "至".join(endpoint_parts) if endpoint_parts else None
    port_label = "至".join(port_parts) if port_parts else None

    data = LinkOut.model_validate(link).model_dump()
    data.update({
        "endpoints": [e.model_dump() for e in endpoints],
        "fault_count": fault_count,
        "active_fault_count": active_fault_count,
        "redundant_link_name": redundant_name,
        "vlan_name": vlan_name,
        "vrf_name": vrf_name,
        "endpoint_label": endpoint_label,
        "port_label": port_label,
    })
    return LinkOut(**data)


def _get_link(db: Session, link_id: int) -> Link:
    link = db.get(Link, link_id)
    if link is None:
        raise NotFoundError(f"链路不存在：{link_id}")
    return link


def list_links(
    db: Session, *, page: int, page_size: int,
    keyword: str | None, link_type: str | None, status: str | None,
) -> tuple[int, list]:
    query = select(Link)
    count_query = select(func.count()).select_from(Link)
    if keyword:
        cond = Link.name.like(f"%{keyword}%") | Link.provider.like(f"%{keyword}%")
        query = query.where(cond)
        count_query = count_query.where(cond)
    if link_type:
        query = query.where(Link.link_type == link_type)
        count_query = count_query.where(Link.link_type == link_type)
    if status:
        query = query.where(Link.status == status)
        count_query = count_query.where(Link.status == status)
    total = db.scalar(count_query) or 0
    links = list(db.scalars(query.order_by(Link.id.desc()).offset((page - 1) * page_size).limit(page_size)))
    return total, [_enrich_link(db, link) for link in links]


def _validate_endpoint(db: Session, endpoint: EndpointCreate) -> None:
    device = db.get(Device, endpoint.device_id)
    if device is None:
        raise NotFoundError(f"设备不存在：{endpoint.device_id}")
    if endpoint.interface_id:
        iface = db.get(DeviceInterface, endpoint.interface_id)
        if iface is None:
            raise NotFoundError("接口不存在")
        if iface.device_id != endpoint.device_id:
            raise ConflictError("接口不属于该端点设备")


def create_link(db: Session, payload: LinkCreate) -> Link:
    if db.scalar(select(Link).where(Link.name == payload.name)):
        raise ConflictError(f"链路名称已存在：{payload.name}")
    for endpoint in payload.endpoints:
        _validate_endpoint(db, endpoint)
    if payload.redundant_link_id:
        _get_link(db, payload.redundant_link_id)

    data = payload.model_dump(exclude={"endpoints"})
    link = Link(**data)
    db.add(link)
    db.flush()
    for endpoint in payload.endpoints:
        db.add(LinkEndpoint(link_id=link.id, **endpoint.model_dump()))
    db.flush()
    return link


def update_link(db: Session, link_id: int, payload: LinkUpdate) -> Link:
    link = _get_link(db, link_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("redundant_link_id") == link_id:
        raise ConflictError("链路不能将自身设为冗余链路")
    if data.get("redundant_link_id"):
        _get_link(db, data["redundant_link_id"])
    for key, value in data.items():
        setattr(link, key, value)
    db.flush()
    return link


def add_endpoint(db: Session, link_id: int, payload: EndpointCreate) -> LinkEndpoint:
    _get_link(db, link_id)
    _validate_endpoint(db, payload)
    exists = db.scalar(
        select(LinkEndpoint).where(LinkEndpoint.link_id == link_id, LinkEndpoint.role == payload.role)
    )
    if exists:
        raise ConflictError(f"角色 {payload.role} 的端点已存在")
    endpoint = LinkEndpoint(link_id=link_id, **payload.model_dump())
    db.add(endpoint)
    db.flush()
    return endpoint


def update_endpoint(db: Session, link_id: int, endpoint_id: int, payload) -> LinkEndpoint:
    endpoint = db.scalar(
        select(LinkEndpoint).where(LinkEndpoint.id == endpoint_id, LinkEndpoint.link_id == link_id)
    )
    if endpoint is None:
        raise NotFoundError("链路端点不存在")
    data = payload.model_dump(exclude_unset=True)
    if data.get("device_id") or data.get("interface_id"):
        check = EndpointCreate(
            device_id=data.get("device_id", endpoint.device_id),
            interface_id=data.get("interface_id", endpoint.interface_id),
            role=endpoint.role,
        )
        _validate_endpoint(db, check)
    for key, value in data.items():
        setattr(endpoint, key, value)
    db.flush()
    return endpoint


def delete_endpoint(db: Session, link_id: int, endpoint_id: int) -> None:
    endpoint = db.scalar(
        select(LinkEndpoint).where(LinkEndpoint.id == endpoint_id, LinkEndpoint.link_id == link_id)
    )
    if endpoint is None:
        raise NotFoundError("链路端点不存在")
    db.delete(endpoint)
    db.flush()


def delete_check(db: Session, link_id: int) -> LinkDeleteCheck:
    _get_link(db, link_id)
    reasons: list[str] = []
    edge_count = db.scalar(
        select(func.count()).select_from(TopologyEdge).where(TopologyEdge.link_id == link_id)
    ) or 0
    if edge_count:
        reasons.append(f"被 {edge_count} 条拓扑连线引用")
    redundant_count = db.scalar(
        select(func.count()).select_from(Link).where(Link.redundant_link_id == link_id)
    ) or 0
    if redundant_count:
        reasons.append(f"被 {redundant_count} 条链路设为冗余链路")
    return LinkDeleteCheck(can_delete=not reasons, reasons=reasons)


def delete_link(db: Session, link_id: int) -> None:
    check = delete_check(db, link_id)
    if not check.can_delete:
        raise ConflictError("链路存在关联关系，无法删除：" + "；".join(check.reasons))
    link = _get_link(db, link_id)
    db.delete(link)
    db.flush()


def add_fault(db: Session, link_id: int, payload: FaultCreate) -> LinkFault:
    link = _get_link(db, link_id)
    fault = LinkFault(
        link_id=link_id,
        severity=payload.severity,
        description=payload.description,
        started_at=payload.started_at or datetime.now(timezone.utc).isoformat(),
    )
    db.add(fault)
    link.status = "down"
    db.flush()
    return fault


def resolve_fault(db: Session, link_id: int, fault_id: int, payload) -> LinkFault:
    fault = db.scalar(
        select(LinkFault).where(LinkFault.id == fault_id, LinkFault.link_id == link_id)
    )
    if fault is None:
        raise NotFoundError("故障记录不存在")
    fault.resolved_at = payload.resolved_at or datetime.now(timezone.utc).isoformat()
    db.flush()  # 先写入，否则下面的 count 查询仍看到旧的未解决状态
    link = _get_link(db, link_id)
    remaining = db.scalar(
        select(func.count()).select_from(LinkFault).where(
            LinkFault.link_id == link_id, LinkFault.resolved_at.is_(None)
        )
    ) or 0
    if remaining == 0 and payload.link_status:
        link.status = payload.link_status
    db.flush()
    return fault


def list_faults(db: Session, link_id: int) -> list[LinkFault]:
    _get_link(db, link_id)
    return list(db.scalars(
        select(LinkFault).where(LinkFault.link_id == link_id).order_by(LinkFault.id.desc())
    ))
