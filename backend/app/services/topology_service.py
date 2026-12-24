"""网络拓扑业务逻辑。"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ConflictError, NotFoundError, RevisionConflictError
from app.models.assets import Device, DeviceInterface, IconRegistry
from app.models.network import (
    Link,
    LinkEndpoint,
    Topology,
    TopologyEdge,
    TopologyNode,
    TopologyVersion,
)
from app.models.printers import Printer
from app.schemas.interfaces import InterfaceSummaryOut
from app.schemas.topology import (
    EdgeCreate,
    EdgeUpdate,
    NodeCreate,
    NodeUpdate,
    TopologyCreate,
    TopologySnapshot,
    TopologyUpdate,
)
from app.services import interface_service


def _get_topology(db: Session, topo_id: int) -> Topology:
    topo = db.scalar(select(Topology).where(Topology.id == topo_id))
    if topo is None:
        raise NotFoundError(f"拓扑不存在：{topo_id}")
    return topo


def check_revision(db: Session, topo_id: int, expected_revision: int | None) -> Topology:
    """乐观锁校验：客户端携带旧 revision 时拒绝覆盖。"""
    topo = _get_topology(db, topo_id)
    current = int(topo.revision or 1)
    if expected_revision is not None and int(expected_revision) != current:
        raise RevisionConflictError(expected_revision, current)
    return topo


def bump_revision(db: Session, topo_id: int) -> int:
    """拓扑发生任何变更后递增 revision。"""
    topo = _get_topology(db, topo_id)
    topo.revision = int(topo.revision or 1) + 1
    db.flush()
    return topo.revision


def list_topologies(db: Session, category: str | None = None) -> list[Topology]:
    query = select(Topology)
    if category:
        query = query.where(Topology.category == category)
    return list(db.scalars(query.order_by(Topology.id.desc())))


def topology_to_out(db: Session, topo: Topology):
    from app.schemas.topology import TopologyOut

    node_count = db.scalar(
        select(func.count()).select_from(TopologyNode).where(TopologyNode.topology_id == topo.id)
    ) or 0
    edge_count = db.scalar(
        select(func.count()).select_from(TopologyEdge).where(TopologyEdge.topology_id == topo.id)
    ) or 0
    data = TopologyOut.model_validate(topo).model_dump()
    data.update({"node_count": node_count, "edge_count": edge_count})
    return TopologyOut(**data)


def create_topology(db: Session, payload: TopologyCreate) -> Topology:
    exists = db.scalar(select(Topology).where(Topology.name == payload.name))
    if exists:
        raise ConflictError(f"拓扑名称已存在：{payload.name}")
    topo = Topology(**payload.model_dump())
    db.add(topo)
    db.flush()
    return topo


def update_topology(db: Session, topo_id: int, payload: TopologyUpdate) -> Topology:
    topo = _get_topology(db, topo_id)
    data = payload.model_dump(exclude_unset=True)
    if "design_intro" in data:
        intro = data["design_intro"]
        data["design_intro"] = (
            json.dumps(intro, ensure_ascii=False) if intro is not None else None
        )
    for key, value in data.items():
        setattr(topo, key, value)
    bump_revision(db, topo_id)
    return topo


def delete_topology(db: Session, topo_id: int) -> None:
    topo = _get_topology(db, topo_id)
    db.delete(topo)
    db.flush()


# ---------- 节点 ----------

def _enrich_node(db: Session, node: TopologyNode, summary: InterfaceSummaryOut | None = None):
    from app.schemas.topology import NodeOut

    icon_path = None
    device_name = None
    printer_name = None
    printer_ip = None
    if node.icon_id:
        icon = db.get(IconRegistry, node.icon_id)
        if icon:
            icon_path = icon.file_path
    if node.device_id:
        device = db.get(Device, node.device_id)
        if device:
            device_name = device.name
    if node.printer_id:
        printer = db.get(Printer, node.printer_id)
        if printer:
            printer_name = printer.name
            printer_ip = printer.ip
    link_count = db.scalar(
        select(func.count()).select_from(TopologyEdge).where(
            (TopologyEdge.source_node_id == node.id) | (TopologyEdge.target_node_id == node.id)
        )
    ) or 0
    if summary is None and node.device_id:
        summary = interface_service.summary_by_device(db, [node.device_id]).get(node.device_id)
    data = NodeOut.model_validate(node).model_dump()
    data.update({
        "icon_path": icon_path,
        "device_name": device_name,
        "printer_name": printer_name,
        "printer_ip": printer_ip,
        "link_count": link_count,
        "interface_count": summary.total if summary else 0,
        "interface_up_count": summary.up if summary else 0,
        "interface_down_count": summary.down if summary else 0,
    })
    return NodeOut(**data)


def list_nodes(db: Session, topo_id: int) -> list:
    _get_topology(db, topo_id)
    nodes = list(db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id).order_by(TopologyNode.layer, TopologyNode.id)
    ))
    device_ids = [n.device_id for n in nodes if n.device_id]
    summaries = interface_service.summary_by_device(db, device_ids)
    return [_enrich_node(db, n, summaries.get(n.device_id) if n.device_id else None) for n in nodes]


def node_interfaces(db: Session, topo_id: int, node_id: int):
    """取拓扑节点所关联真实设备的接口清单与汇总（图形化展示用）。"""
    _get_topology(db, topo_id)
    node = db.scalar(
        select(TopologyNode).where(TopologyNode.id == node_id, TopologyNode.topology_id == topo_id)
    )
    if node is None:
        raise NotFoundError("拓扑节点不存在")
    if not node.device_id:
        raise ConflictError("该节点未关联真实设备（示意设备、分组/区域、打印机或终端点位），没有设备接口")
    rows, summary = interface_service.list_interfaces_out(db, node.device_id)
    return rows, summary


def create_node(db: Session, topo_id: int, payload: NodeCreate) -> TopologyNode:
    _get_topology(db, topo_id)
    data = payload.model_dump()

    # 关联真实设备时，自动填充名称/IP/类型/图标（前端可覆盖显示名）
    if data.get("device_id"):
        device = db.get(Device, data["device_id"])
        if device is None:
            raise NotFoundError("关联的设备不存在")
        if not data.get("name"):
            data["name"] = device.name
        if not data.get("device_ip"):
            data["device_ip"] = device.management_ip
        if not data.get("device_type"):
            data["device_type"] = device.device_type
        if not data.get("icon_id") and device.icon_id:
            data["icon_id"] = device.icon_id
        # 同一设备在同一拓扑中只能出现一次
        exists = db.scalar(
            select(TopologyNode).where(
                TopologyNode.topology_id == topo_id,
                TopologyNode.device_id == data["device_id"],
            )
        )
        if exists:
            raise ConflictError(f"设备「{device.name}」已在该拓扑中")
    elif data.get("printer_id"):
        printer = db.get(Printer, data["printer_id"])
        if printer is None:
            raise NotFoundError("关联的打印机不存在")
        if not data.get("name"):
            data["name"] = printer.name
        if not data.get("device_ip"):
            data["device_ip"] = printer.ip
        if not data.get("device_type"):
            data["device_type"] = " ".join(
                part for part in (printer.brand, printer.model) if part
            ).strip() or "printer"
        if not data.get("status"):
            data["status"] = printer.status
        exists = db.scalar(
            select(TopologyNode).where(
                TopologyNode.topology_id == topo_id,
                TopologyNode.printer_id == data["printer_id"],
            )
        )
        if exists:
            raise ConflictError(f"打印机「{printer.name}」已在该拓扑中")
    elif data.get("is_group"):
        data["width"] = data.get("width") or 140.0
        data["height"] = data.get("height") or 60.0
    elif data.get("node_type") == "point" and not data.get("name"):
        data["name"] = "终端点位"

    node = TopologyNode(topology_id=topo_id, **data)
    db.add(node)
    db.flush()
    bump_revision(db, topo_id)
    return node


def update_node(db: Session, topo_id: int, node_id: int, payload: NodeUpdate) -> TopologyNode:
    node = db.scalar(
        select(TopologyNode).where(TopologyNode.id == node_id, TopologyNode.topology_id == topo_id)
    )
    if node is None:
        raise NotFoundError("拓扑节点不存在")
    data = payload.model_dump(exclude_unset=True)
    if "printer_id" in data:
        if node.is_group or node.node_type != "printer":
            raise ConflictError("只有打印机节点可以关联打印机")
        if data["printer_id"] is None:
            raise ConflictError("打印机节点必须关联打印机")
        printer = db.get(Printer, data["printer_id"])
        if printer is None:
            raise NotFoundError("关联的打印机不存在")
        exists = db.scalar(
            select(TopologyNode).where(
                TopologyNode.topology_id == topo_id,
                TopologyNode.printer_id == data["printer_id"],
                TopologyNode.id != node.id,
            )
        )
        if exists:
            raise ConflictError(f"打印机「{printer.name}」已在该拓扑中")
        # 仅更换打印机时回填主体信息，避免保存其它属性时覆盖手动状态/名称
        if data["printer_id"] != node.printer_id:
            if not data.get("name"):
                data["name"] = printer.name
            data["device_ip"] = printer.ip
            data["device_type"] = " ".join(
                part for part in (printer.brand, printer.model) if part
            ).strip() or "printer"
            data["status"] = printer.status
    if not node.is_group:
        # 仅分组/区域节点支持尺寸拉伸
        data.pop("width", None)
        data.pop("height", None)
    else:
        if data.get("width") is not None:
            data["width"] = max(60.0, min(4000.0, float(data["width"])))
        if data.get("height") is not None:
            data["height"] = max(40.0, min(4000.0, float(data["height"])))
    for key, value in data.items():
        setattr(node, key, value)
    db.flush()
    bump_revision(db, topo_id)
    return node


def delete_node(db: Session, topo_id: int, node_id: int) -> None:
    node = db.scalar(
        select(TopologyNode).where(TopologyNode.id == node_id, TopologyNode.topology_id == topo_id)
    )
    if node is None:
        raise NotFoundError("拓扑节点不存在")
    # 显式清理关联边，兼容历史库未开启/缺少级联外键的情况
    db.execute(
        delete(TopologyEdge).where(or_(
            TopologyEdge.source_node_id == node_id,
            TopologyEdge.target_node_id == node_id,
        ))
    )
    db.delete(node)
    db.flush()
    bump_revision(db, topo_id)


# ---------- 边 ----------

def _edge_port_names(db: Session, edge: TopologyEdge) -> tuple[str | None, str | None]:
    """按拓扑连线方向解析关联链路两端的端口名。"""
    if not edge.link_id:
        return None, None
    endpoints = list(db.scalars(
        select(LinkEndpoint)
        .where(LinkEndpoint.link_id == edge.link_id)
        .order_by(LinkEndpoint.role)
    ))
    if not endpoints:
        return None, None
    port_by_device: dict[int, str] = {}
    ordered_ports: list[str] = []
    for ep in endpoints:
        if not ep.interface_id:
            continue
        iface = db.get(DeviceInterface, ep.interface_id)
        if iface is None or not iface.name:
            continue
        port_by_device[ep.device_id] = iface.name
        ordered_ports.append(iface.name)
    source_node = db.get(TopologyNode, edge.source_node_id)
    target_node = db.get(TopologyNode, edge.target_node_id)
    source_port = (
        port_by_device.get(source_node.device_id)
        if source_node and source_node.device_id else None
    )
    target_port = (
        port_by_device.get(target_node.device_id)
        if target_node and target_node.device_id else None
    )
    if not source_port and not target_port and ordered_ports:
        source_port = ordered_ports[0] if len(ordered_ports) >= 1 else None
        target_port = ordered_ports[1] if len(ordered_ports) >= 2 else None
    return source_port, target_port


def _enrich_edge(db: Session, edge: TopologyEdge):
    from app.schemas.topology import EdgeOut

    link_name = link_type = bandwidth = link_status = None
    if edge.link_id:
        link = db.get(Link, edge.link_id)
        if link:
            link_name = link.name
            link_type = link.link_type
            bandwidth = link.bandwidth
            link_status = link.status
    source_port, target_port = _edge_port_names(db, edge)
    if source_port and target_port:
        port_label = f"{source_port}至{target_port}"
    else:
        port_label = source_port or target_port
    data = EdgeOut.model_validate(edge).model_dump()
    data.update({
        "link_name": link_name,
        "link_type": link_type,
        "bandwidth": bandwidth,
        "link_status": link_status,
        "source_port": source_port,
        "target_port": target_port,
        "port_label": port_label,
    })
    return EdgeOut(**data)


def list_edges(db: Session, topo_id: int) -> list:
    _get_topology(db, topo_id)
    edges = list(db.scalars(
        select(TopologyEdge).where(TopologyEdge.topology_id == topo_id).order_by(TopologyEdge.id)
    ))
    return [_enrich_edge(db, e) for e in edges]


def create_edge(db: Session, topo_id: int, payload: EdgeCreate) -> TopologyEdge:
    _get_topology(db, topo_id)
    for node_id in (payload.source_node_id, payload.target_node_id):
        node = db.scalar(
            select(TopologyNode).where(TopologyNode.id == node_id, TopologyNode.topology_id == topo_id)
        )
        if node is None:
            raise NotFoundError(f"拓扑节点不存在：{node_id}")
    if payload.link_id and db.get(Link, payload.link_id) is None:
        raise NotFoundError("关联的链路不存在")
    edge = TopologyEdge(topology_id=topo_id, **payload.model_dump())
    db.add(edge)
    db.flush()
    bump_revision(db, topo_id)
    return edge


def update_edge(db: Session, topo_id: int, edge_id: int, payload: EdgeUpdate) -> TopologyEdge:
    edge = db.scalar(
        select(TopologyEdge).where(TopologyEdge.id == edge_id, TopologyEdge.topology_id == topo_id)
    )
    if edge is None:
        raise NotFoundError("拓扑边不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(edge, key, value)
    db.flush()
    bump_revision(db, topo_id)
    return edge


def delete_edge(db: Session, topo_id: int, edge_id: int) -> None:
    edge = db.scalar(
        select(TopologyEdge).where(TopologyEdge.id == edge_id, TopologyEdge.topology_id == topo_id)
    )
    if edge is None:
        raise NotFoundError("拓扑边不存在")
    db.delete(edge)
    db.flush()
    bump_revision(db, topo_id)


def bind_edge_ports(
    db: Session,
    topo_id: int,
    edge_id: int,
    source_interface_id: int | None,
    target_interface_id: int | None,
) -> TopologyEdge:
    """端口级连接 MVP：为两端均为真实设备的连线绑定接口并校验端口占用。

    已有链路时更新其端点接口；无链路时创建链路台账 + 两个端点，
    使拓扑连线与链路/接口台账保持一致。
    """
    from app.schemas.links import EndpointCreate, LinkCreate
    from app.services import link_service

    edge = db.scalar(
        select(TopologyEdge).where(TopologyEdge.id == edge_id, TopologyEdge.topology_id == topo_id)
    )
    if edge is None:
        raise NotFoundError("拓扑边不存在")
    src_node = db.get(TopologyNode, edge.source_node_id)
    tgt_node = db.get(TopologyNode, edge.target_node_id)
    if src_node is None or tgt_node is None or not src_node.device_id or not tgt_node.device_id:
        raise ConflictError("端口级绑定仅适用于两端均关联真实设备的连线；示意设备请直接修改连线标签")

    pairs = [
        (src_node, source_interface_id, "A"),
        (tgt_node, target_interface_id, "B"),
    ]
    iface_by_device: dict[int, DeviceInterface] = {}
    for node, iface_id, _role in pairs:
        if iface_id is None:
            continue
        iface = db.get(DeviceInterface, iface_id)
        if iface is None:
            raise NotFoundError(f"接口不存在：{iface_id}")
        if iface.device_id != node.device_id:
            raise ConflictError(f"接口「{iface.name}」不属于设备「{node.name}」")
        occupied = db.scalar(
            select(LinkEndpoint).where(
                LinkEndpoint.interface_id == iface_id,
                LinkEndpoint.link_id != (edge.link_id or -1),
            )
        )
        if occupied is not None:
            raise ConflictError(f"端口「{iface.name}」已被其他链路占用")
        iface_by_device[node.device_id] = iface

    if edge.link_id is None:
        if len(iface_by_device) < 2:
            raise ConflictError("创建端口级链路需要同时选择两端接口")
        src_iface = iface_by_device[src_node.device_id]
        tgt_iface = iface_by_device[tgt_node.device_id]
        src_device = db.get(Device, src_node.device_id)
        tgt_device = db.get(Device, tgt_node.device_id)
        link_name = (
            f"{(src_device.name if src_device else src_node.name)} {src_iface.name}"
            f"至{(tgt_device.name if tgt_device else tgt_node.name)} {tgt_iface.name}"
        )[:128]
        if db.scalar(select(Link).where(Link.name == link_name)):
            raise ConflictError(f"链路台账已存在相同链路：{link_name}")
        link = link_service.create_link(db, LinkCreate(
            name=link_name,
            link_type="physical",
            status="active",
            endpoints=[
                EndpointCreate(
                    device_id=src_node.device_id, interface_id=src_iface.id, role="A",
                ),
                EndpointCreate(
                    device_id=tgt_node.device_id, interface_id=tgt_iface.id, role="B",
                ),
            ],
        ))
        edge.link_id = link.id
        edge.is_decorative = False
        if edge.link_role == "auto":
            edge.link_role = "physical"
    else:
        for node, iface_id, role in pairs:
            endpoint = db.scalar(
                select(LinkEndpoint).where(
                    LinkEndpoint.link_id == edge.link_id,
                    LinkEndpoint.device_id == node.device_id,
                )
            )
            if endpoint is None:
                db.add(LinkEndpoint(
                    link_id=edge.link_id, device_id=node.device_id,
                    interface_id=iface_id, role=role,
                ))
            else:
                endpoint.interface_id = iface_id
        edge.is_decorative = False

    db.flush()
    bump_revision(db, topo_id)
    return edge


# ---------- 快照 / 版本 / 导入导出 ----------

def build_snapshot(db: Session, topo_id: int) -> TopologySnapshot:
    topo = _get_topology(db, topo_id)
    nodes = db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id).order_by(TopologyNode.id)
    )
    edges = db.scalars(
        select(TopologyEdge).where(TopologyEdge.topology_id == topo_id).order_by(TopologyEdge.id)
    )
    from app.schemas.topology import EdgeSnapshot, NodeSnapshot, TopologyIntro
    design_intro = None
    if topo.design_intro:
        try:
            design_intro = TopologyIntro.model_validate_json(topo.design_intro)
        except ValueError:
            design_intro = None
    return TopologySnapshot(
        name=topo.name,
        category=topo.category,
        description=topo.description,
        site_id=topo.site_id,
        design_intro=design_intro,
        nodes=[
            NodeSnapshot(
                id=n.id,
                device_id=n.device_id, printer_id=n.printer_id, icon_id=n.icon_id, name=n.name,
                device_type=n.device_type, device_ip=n.device_ip, site_id=n.site_id,
                status=n.status, connection_type=n.connection_type, is_group=n.is_group,
                node_type=n.node_type,
                layer=n.layer, zone=n.zone, pos_x=n.pos_x, pos_y=n.pos_y,
                width=n.width, height=n.height, notes=n.notes, config_note=n.config_note,
            )
            for n in nodes
        ],
        edges=[
            EdgeSnapshot(
                id=e.id,
                source_node_id=e.source_node_id, target_node_id=e.target_node_id,
                link_id=e.link_id, is_decorative=e.is_decorative,
                line_style=e.line_style, link_role=e.link_role, notes=e.notes,
            )
            for e in edges
        ],
    )


def save_version(db: Session, topo_id: int, description: str | None, user_id: int | None) -> int:
    topo = _get_topology(db, topo_id)
    snapshot = build_snapshot(db, topo_id)
    next_version = topo.current_version + 1
    version = TopologyVersion(
        topology_id=topo_id,
        version=next_version,
        snapshot=json.dumps(snapshot.model_dump(mode="json"), ensure_ascii=False),
        description=description,
        created_by=user_id,
    )
    db.add(version)
    topo.current_version = next_version
    bump_revision(db, topo_id)
    return next_version


def list_versions(db: Session, topo_id: int) -> list[TopologyVersion]:
    _get_topology(db, topo_id)
    return list(db.scalars(
        select(TopologyVersion).where(TopologyVersion.topology_id == topo_id)
        .order_by(TopologyVersion.version.desc())
    ))


def restore_version(
    db: Session, topo_id: int, version: int, user_id: int | None = None
) -> TopologySnapshot:
    """恢复历史版本，并生成新版本；历史版本始终保留可追溯。"""
    row = db.scalar(
        select(TopologyVersion).where(
            TopologyVersion.topology_id == topo_id, TopologyVersion.version == version
        )
    )
    if row is None:
        raise NotFoundError(f"版本不存在：{version}")
    snapshot = TopologySnapshot.model_validate(json.loads(row.snapshot))
    save_version(db, topo_id, "恢复前自动快照", user_id)
    apply_snapshot(db, topo_id, snapshot, reset_ids=True)
    save_version(db, topo_id, f"恢复自 v{version}", user_id)
    return snapshot


def apply_snapshot(db: Session, topo_id: int, snapshot: TopologySnapshot, reset_ids: bool = False) -> None:
    """将快照应用到拓扑（清空现有节点/边后重建）。"""
    topo = _get_topology(db, topo_id)
    topo.name = snapshot.name
    topo.category = snapshot.category
    topo.description = snapshot.description
    topo.site_id = snapshot.site_id
    topo.design_intro = (
        json.dumps(snapshot.design_intro.model_dump(), ensure_ascii=False)
        if snapshot.design_intro is not None else None
    )

    # 删除现有点和边（外键 CASCADE 会自动清理边）
    for node in list(db.scalars(select(TopologyNode).where(TopologyNode.topology_id == topo_id))):
        db.delete(node)
    db.flush()

    # 旧节点 ID -> 新节点 ID 映射，保证边的连接关系在恢复后不变
    id_map: dict[int, int] = {}
    for node_data in snapshot.nodes:
        old_id = node_data.id
        create_data = node_data.model_dump(exclude={"id"})
        from app.schemas.topology import NodeCreate
        node = create_node(db, topo_id, NodeCreate(**create_data))
        id_map[old_id] = node.id

    for edge_data in snapshot.edges:
        source = id_map.get(edge_data.source_node_id)
        target = id_map.get(edge_data.target_node_id)
        if source is None or target is None:
            continue
        data = edge_data.model_dump(exclude={"id"})
        data["source_node_id"] = source
        data["target_node_id"] = target
        db.add(TopologyEdge(topology_id=topo_id, **data))
    db.flush()
    bump_revision(db, topo_id)
