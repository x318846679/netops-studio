"""拓扑分析草稿的落库：把人工确认的节点、连线、网段写入拓扑与 IPAM。

设计要点：
- **幂等**：已存在的节点/连线/网段不重复创建，只在结果中说明跳过原因。
- **可回滚**：连线同时创建 ``links`` 记录与 ``topology_edges`` 记录，
  两端点写入 ``link_endpoints``，保证链路台账与拓扑图一致。
- **人工确认优先**：只有前端勾选的条目才会写入，未勾选的一律不动。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device, DeviceInterface
from app.models.network import (
    IpAddress,
    IpPrefix,
    Link,
    LinkEndpoint,
    TopologyEdge,
    TopologyNode,
)
from app.schemas.ipam import PrefixCreate
from app.schemas.links import EndpointCreate, LinkCreate
from app.schemas.topology import NodeCreate
from app.services import ipam_service, link_service, topology_analysis, topology_service


def _resolve_interface(db: Session, device_id: int, interface_name: str | None) -> int | None:
    """按设备与接口名查接口 ID；找不到返回 None（链路端点允许不带接口）。"""
    if not interface_name:
        return None
    iface = db.scalar(
        select(DeviceInterface).where(
            DeviceInterface.device_id == device_id,
            DeviceInterface.name == interface_name,
        )
    )
    return iface.id if iface else None


def _ensure_node(
    db: Session, topo_id: int, device_id: int, create_missing: bool
) -> tuple[TopologyNode | None, str | None]:
    """确保拓扑中存在该设备对应的节点，返回 ``(节点, 跳过原因)``。"""
    node = db.scalar(
        select(TopologyNode).where(
            TopologyNode.topology_id == topo_id,
            TopologyNode.device_id == device_id,
        )
    )
    if node is not None:
        return node, None
    if not create_missing:
        return None, f"设备 {device_id} 尚未加入该拓扑"
    device = db.get(Device, device_id)
    if device is None:
        return None, f"设备 {device_id} 不存在"
    payload = NodeCreate(
        device_id=device_id,
        name=device.name,
        device_type=device.device_type,
        device_ip=device.management_ip,
        site_id=device.site_id,
    )
    node = topology_service.create_node(db, topo_id, payload)
    return node, None


def apply_analysis(
    db: Session,
    topo_id: int,
    analysis: dict[str, Any],
    link_keys: list[str],
    prefix_cidrs: list[str],
    create_missing_nodes: bool = True,
) -> dict[str, Any]:
    """把勾选的分析结果写入拓扑与 IPAM。"""
    topology_service._get_topology(db, topo_id)
    skipped: list[str] = []
    created_nodes = 0
    created_links = 0
    created_edges = 0
    created_prefixes = 0
    created_addresses = 0

    # 记录落库前已存在的节点，用于准确统计本次新建数量
    nodes_before = set(
        db.scalars(select(TopologyNode.id).where(TopologyNode.topology_id == topo_id))
    )

    # ---------- 连线 ----------
    for item in analysis.get("links", []):
        key = (
            f"{item['source_device_id']}:{item.get('source_interface') or '-'}->"
            f"{item.get('target_device_id') or '-'}:{item.get('target_interface') or '-'}"
        )
        if key not in link_keys:
            continue
        if item.get("already_exists"):
            skipped.append(f"连线已存在：{item['source_device_name']} → {item.get('target_device_name')}")
            continue
        target_device_id = item.get("target_device_id")
        if not target_device_id:
            skipped.append(f"无法确定对端设备：{item['source_device_name']} → ?")
            continue

        source_node, reason = _ensure_node(db, topo_id, item["source_device_id"], create_missing_nodes)
        if source_node is None:
            skipped.append(reason or f"源设备 {item['source_device_id']} 未加入拓扑")
            continue
        target_node, reason = _ensure_node(db, topo_id, target_device_id, create_missing_nodes)
        if target_node is None:
            skipped.append(reason or f"对端设备 {target_device_id} 未加入拓扑")
            continue

        source_name = item["source_device_name"]
        target_name = item.get("target_device_name") or f"设备{target_device_id}"
        source_port = item.get("source_interface")
        target_port = item.get("target_interface")
        if source_port or target_port:
            link_name = (
                f"{source_name} {source_port or '-'}至{target_name} {target_port or '-'}"
            )
        else:
            link_name = f"{source_name}至{target_name}"
        link_name = link_name[:128]

        existing_link = db.scalar(select(Link).where(Link.name == link_name))
        if existing_link is not None:
            link = existing_link
        else:
            endpoints = []
            source_iface_id = _resolve_interface(
                db, item["source_device_id"], item.get("source_interface")
            )
            target_iface_id = _resolve_interface(
                db, target_device_id, item.get("target_interface")
            )
            endpoints.append(EndpointCreate(
                device_id=item["source_device_id"],
                interface_id=source_iface_id,
                role="A",
                notes=item.get("evidence"),
            ))
            endpoints.append(EndpointCreate(
                device_id=target_device_id,
                interface_id=target_iface_id,
                role="B",
                notes=item.get("evidence"),
            ))
            link = link_service.create_link(db, LinkCreate(
                name=link_name,
                link_type=item.get("link_type") or "physical",
                bandwidth=item.get("bandwidth"),
                status="active",
                notes=item.get("evidence"),
                endpoints=endpoints,
            ))
            created_links += 1

        exists = db.scalar(
            select(TopologyEdge).where(
                TopologyEdge.topology_id == topo_id,
                TopologyEdge.source_node_id == source_node.id,
                TopologyEdge.target_node_id == target_node.id,
            )
        )
        if exists is None:
            db.add(TopologyEdge(
                topology_id=topo_id,
                source_node_id=source_node.id,
                target_node_id=target_node.id,
                link_id=link.id,
                is_decorative=False,
                notes=item.get("evidence"),
            ))
            created_edges += 1

    # 统计本次新建的节点数（落库前后对比，而不是拓扑节点总数）
    nodes_after = set(
        db.scalars(select(TopologyNode.id).where(TopologyNode.topology_id == topo_id))
    )
    created_nodes = len(nodes_after - nodes_before)

    # ---------- 网段 ----------
    for item in analysis.get("prefixes", []):
        cidr = item.get("cidr")
        if cidr not in prefix_cidrs:
            continue
        if item.get("already_exists"):
            skipped.append(f"网段已存在：{cidr}")
            continue
        gateway = item.get("gateway")
        try:
            ipam_service.create_prefix(db, PrefixCreate(
                cidr=cidr,
                site_id=item.get("site_id"),
                gateway=gateway,
                description=item.get("evidence"),
            ))
        except ConflictError as exc:
            skipped.append(f"网段 {cidr} 创建失败：{exc}")
            continue
        created_prefixes += 1

        # 接口地址同时登记为 IP 地址条目，便于后续地址分配与冲突检测
        interface_name = item.get("interface_name")
        device_id = item.get("device_id")
        if interface_name and device_id and gateway:
            iface_id = _resolve_interface(db, device_id, interface_name)
            if iface_id is not None:
                prefix = db.scalar(select(IpPrefix).where(IpPrefix.cidr == cidr))
                db.add(IpAddress(
                    prefix_id=prefix.id if prefix else None,
                    address=gateway,
                    version=4,
                    status="used",
                    site_id=item.get("site_id"),
                    device_id=device_id,
                    interface_id=iface_id,
                    purpose=interface_name,
                    notes=item.get("evidence"),
                ))
                created_addresses += 1

    db.flush()
    topology_service.bump_revision(db, topo_id)
    parts = [
        f"新增节点 {created_nodes} 个",
        f"新增链路 {created_links} 条、连线 {created_edges} 条",
        f"新增网段 {created_prefixes} 个",
    ]
    if created_addresses:
        parts.append(f"新增地址 {created_addresses} 个")
    return {
        "created_nodes": created_nodes,
        "created_links": created_links,
        "created_edges": created_edges,
        "created_prefixes": created_prefixes,
        "created_addresses": created_addresses,
        "skipped": skipped,
        "message": "，".join(parts),
    }
