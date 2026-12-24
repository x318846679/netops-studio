"""拓扑 AI 变更草稿：生成预览、规则校验、差异对比与事务性应用。

遵循评审报告的 P0 闭环：Draft → Validate → Preview → Apply。
草稿在用户确认前不修改正式拓扑、资产或 IPAM；应用时检查 base_revision，
覆盖前自动保存版本快照，保证任何失败均可完整回滚。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, RevisionConflictError
from app.models.auth import User
from app.models.network import TopologyDraft, TopologyEdge, TopologyNode
from app.schemas.topology import (
    DraftApplyResult,
    DraftDiff,
    DraftValidation,
    EdgeCreate,
    EdgeUpdate,
    NodeCreate,
    NodeUpdate,
    TopologyDraftOut,
    TopologyIntro,
)
from app.services import topology_ai, topology_patch, topology_service
from app.services.topology_patch import describe_operations as topology_patch_describe

_IPV4_RE = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$")


def _parse_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def validate_draft(
    db: Session,
    topo_id: int,
    payload: dict[str, Any],
    *,
    replace: bool = True,
) -> DraftValidation:
    """对草稿做确定性的规则校验与设计体检（权威校验，AI 不可绕过）。"""
    nodes = payload.get("nodes") or []
    edges = payload.get("edges") or []
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(nodes, list) or not nodes:
        errors.append("草稿中没有可用节点")
        return DraftValidation(valid=False, errors=errors, warnings=warnings)
    if len(nodes) > topology_ai.MAX_NODES:
        errors.append(f"节点数量超过上限 {topology_ai.MAX_NODES}")
    if len(edges) > topology_ai.MAX_EDGES:
        errors.append(f"连线数量超过上限 {topology_ai.MAX_EDGES}")

    keys: set[str] = set()
    names: set[str] = set()
    ips: dict[str, str] = {}
    node_by_key: dict[str, dict[str, Any]] = {}
    for node in nodes:
        key = str(node.get("key") or "")
        name = str(node.get("name") or "").strip()
        ip = str(node.get("device_ip") or "").strip()
        if not key or key in keys:
            errors.append(f"节点标识重复或为空：{key or '未命名'}")
        keys.add(key)
        node_by_key[key] = node
        if not name:
            errors.append(f"节点名称为空：{key}")
        elif name in names:
            errors.append(f"节点名称重复：{name}")
        names.add(name)
        if ip:
            if not _IPV4_RE.match(ip):
                errors.append(f"节点 {name} 的 IP 地址格式非法：{ip}")
            elif ip in ips:
                errors.append(f"IP 地址冲突：{ip} 同时分配给 {ips[ip]} 与 {name}")
            else:
                ips[ip] = name
        if not (node.get("config_note") or "").strip():
            warnings.append(f"节点「{name}」缺少建议网络配置")

    if not replace:
        existing_names = {
            row[0] for row in db.execute(
                select(TopologyNode.name).where(TopologyNode.topology_id == topo_id)
            )
        }
        collide = sorted(names & existing_names)
        if collide:
            errors.append("追加模式下与现有节点重名：" + "、".join(collide[:5]))

    degree: dict[str, int] = {key: 0 for key in keys}
    pair_seen: set[tuple[str, str]] = set()
    for edge in edges:
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source not in keys or target not in keys:
            errors.append(f"连线引用不存在的节点：{source} → {target}")
            continue
        if source == target:
            errors.append(f"连线不允许自环：{source}")
            continue
        pair = (source, target)
        if pair in pair_seen:
            errors.append(f"存在重复连线：{node_by_key[source].get('name')} → {node_by_key[target].get('name')}")
        pair_seen.add(pair)
        degree[source] += 1
        degree[target] += 1
        if edge.get("link_role") not in ("physical", "logical", "backup"):
            errors.append(f"连线 {source} → {target} 的角色非法")
        if edge.get("line_style") not in ("straight", "orthogonal"):
            errors.append(f"连线 {source} → {target} 的线型非法")
        src_layer = node_by_key[source].get("layer")
        tgt_layer = node_by_key[target].get("layer")
        if isinstance(src_layer, int) and isinstance(tgt_layer, int) and src_layer > tgt_layer:
            warnings.append(
                f"连线方向逆层级：{node_by_key[source].get('name')} → {node_by_key[target].get('name')}"
            )

    isolated = [
        str(node_by_key[key].get("name") or key)
        for key, count in degree.items() if count == 0
    ]
    if isolated:
        warnings.append("孤立设备（未连线）：" + "、".join(isolated[:5]))

    types = {str(node.get("device_type") or "") for node in nodes}
    if "firewall" not in types and "security" not in types:
        warnings.append("未包含边界防火墙/安全设备，请确认出口安全策略")
    cores = [
        node for node in nodes
        if int(node.get("layer") or 0) == 3 or "核心" in str(node.get("name") or "")
    ]
    if len(cores) == 1:
        warnings.append("仅有一台核心设备，建议双机冗余以避免单点故障")
    if not any(edge.get("label") for edge in edges):
        warnings.append("所有连线均未标注带宽或端口，建议补充链路规格")

    return DraftValidation(valid=not errors, errors=errors, warnings=warnings)


def diff_draft(
    db: Session,
    topo_id: int,
    payload: dict[str, Any],
    *,
    replace: bool = True,
) -> DraftDiff:
    """计算草稿相对当前拓扑的差异（仅用于预览，不写库）。"""
    current = list(db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id)
    ))
    by_name = {node.name: node for node in current}
    draft_nodes = payload.get("nodes") or []
    draft_names = {str(node.get("name") or "").strip() for node in draft_nodes}

    added_nodes = sorted(draft_names - set(by_name)) if replace else sorted(draft_names)
    removed_nodes = sorted(set(by_name) - draft_names) if replace else []
    modified_nodes: list[str] = []
    compare_fields = ("device_type", "device_ip", "layer", "zone", "config_note")
    for node in draft_nodes:
        existing = by_name.get(str(node.get("name") or "").strip())
        if existing is None:
            continue
        for field in compare_fields:
            if str(node.get(field) or "") != str(getattr(existing, field, None) or ""):
                modified_nodes.append(existing.name)
                break
    current_edge_count = db.scalar(
        select(func.count()).select_from(TopologyEdge)
        .where(TopologyEdge.topology_id == topo_id)
    ) or 0

    topo = topology_service._get_topology(db, topo_id)
    current_intro = _parse_json(topo.design_intro, {}) or {}
    draft_intro = payload.get("intro") or {}
    intro_changed = (
        json.dumps(current_intro, sort_keys=True, ensure_ascii=False)
        != json.dumps(draft_intro, sort_keys=True, ensure_ascii=False)
    )
    return DraftDiff(
        replace=replace,
        added_nodes=added_nodes,
        removed_nodes=removed_nodes,
        modified_nodes=sorted(set(modified_nodes)),
        added_edges=len(payload.get("edges") or []),
        removed_edges=current_edge_count if replace else 0,
        intro_changed=intro_changed,
    )


def draft_to_out(db: Session, row: TopologyDraft) -> TopologyDraftOut:
    payload = _parse_json(row.draft_json, {})
    if payload.get("mode") == "patch":
        operations = payload.get("operations") or []
        errors, warnings = topology_patch_validate(db, row.topology_id, operations)
        return TopologyDraftOut(
            id=row.id,
            topology_id=row.topology_id,
            source=row.source,
            description=row.description,
            status=row.status,
            base_revision=row.base_revision,
            replace=False,
            mode="patch",
            created_at=row.created_at,
            applied_at=row.applied_at,
            summary=str(payload.get("analysis") or ""),
            model=payload.get("model"),
            fallback_reason=payload.get("fallback_reason"),
            nodes=[],
            edges=[],
            intro=None,
            operation_summaries=topology_patch_describe(operations),
            validation=DraftValidation(valid=not errors, errors=errors, warnings=warnings),
            diff=diff_patch(db, row.topology_id, operations),
        )
    validation = DraftValidation.model_validate(
        _parse_json(row.validation_result, {"valid": True})
    )
    diff = diff_draft(db, row.topology_id, payload, replace=bool(row.replace))
    intro_raw = payload.get("intro")
    intro = TopologyIntro.model_validate(intro_raw) if isinstance(intro_raw, dict) else None
    return TopologyDraftOut(
        id=row.id,
        topology_id=row.topology_id,
        source=row.source,
        description=row.description,
        status=row.status,
        base_revision=row.base_revision,
        replace=bool(row.replace),
        mode="replace",
        created_at=row.created_at,
        applied_at=row.applied_at,
        summary=str(payload.get("summary") or ""),
        model=payload.get("model"),
        fallback_reason=payload.get("fallback_reason"),
        nodes=payload.get("nodes") or [],
        edges=payload.get("edges") or [],
        intro=intro,
        operation_summaries=[],
        validation=validation,
        diff=diff,
    )


def create_draft(
    db: Session,
    user: User,
    topo_id: int,
    description: str,
    *,
    replace: bool = True,
    expected_revision: int | None = None,
) -> TopologyDraftOut:
    """生成并持久化一份待审核草稿；正式拓扑保持不变。

    草稿生成是只读语义（不修改正式拓扑），因此客户端携带的
    expected_revision 过期时不应拒绝本次生成，只作为基线版本记录；
    真正写入拓扑的 apply 阶段才做严格并发校验。
    """
    topo = topology_service._get_topology(db, topo_id)
    generated = topology_ai.generate_topology(
        db, user, topo_id, description, apply=False, replace=replace,
    )
    payload = generated.model_dump(mode="json")
    validation = validate_draft(db, topo_id, payload, replace=replace)
    row = TopologyDraft(
        topology_id=topo_id,
        source=generated.source,
        description=(description or "").strip(),
        draft_json=json.dumps(payload, ensure_ascii=False),
        validation_result=validation.model_dump_json(),
        status="pending",
        base_revision=int(topo.revision or 1),
        replace=replace,
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    return draft_to_out(db, row)


def list_drafts(db: Session, topo_id: int, status: str = "pending") -> list[TopologyDraftOut]:
    topology_service._get_topology(db, topo_id)
    rows = list(db.scalars(
        select(TopologyDraft)
        .where(TopologyDraft.topology_id == topo_id, TopologyDraft.status == status)
        .order_by(TopologyDraft.id.desc())
    ))
    return [draft_to_out(db, row) for row in rows]


def get_draft(db: Session, topo_id: int, draft_id: int) -> TopologyDraft:
    row = db.scalar(
        select(TopologyDraft).where(
            TopologyDraft.id == draft_id, TopologyDraft.topology_id == topo_id
        )
    )
    if row is None:
        raise NotFoundError(f"草稿不存在：{draft_id}")
    return row


def create_redraw_draft(
    db: Session,
    user: User,
    topo_id: int,
    description: str,
    *,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    intro: dict[str, Any] | None = None,
    analysis: str = "",
    source: str = "ai",
    model: str | None = None,
    base_revision: int | None = None,
) -> TopologyDraftOut:
    """把「整体重绘」结果保存为待审核草稿（replace 语义）。

    与补丁草稿不同：这类草稿会替换全部节点与连线，
    应用时要求 revision 严格一致，避免覆盖他人的并发修改。
    """
    topo = topology_service._get_topology(db, topo_id)
    payload = {
        "mode": "replace",
        "summary": analysis or "整体重绘演示拓扑",
        "analysis": analysis,
        "nodes": nodes,
        "edges": edges,
        "intro": intro,
        "source": source,
        "model": model,
    }
    validation = validate_draft(db, topo_id, payload, replace=True)
    row = TopologyDraft(
        topology_id=topo_id,
        source=source,
        description=(description or "").strip(),
        draft_json=json.dumps(payload, ensure_ascii=False),
        validation_result=validation.model_dump_json(),
        status="pending",
        base_revision=int(base_revision if base_revision is not None else (topo.revision or 1)),
        replace=True,
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    return draft_to_out(db, row)


def create_patch_draft(
    db: Session,
    user: User,
    topo_id: int,
    session_id: int | None,
    *,
    text: str,
    operations: list[dict[str, Any]],
    analysis: str = "",
    source: str = "ai",
    model: str | None = None,
    base_revision: int | None = None,
) -> TopologyDraftOut:
    """把 AI 对话给出的增量补丁保存为待审核草稿。

    与「整体重画」草稿不同，补丁草稿只描述要改什么，
    应用时按操作逐条修改现有拓扑，保留人工布局与其它设备。
    """
    from app.services import topology_patch  # 局部导入避免循环依赖

    topo = topology_service._get_topology(db, topo_id)
    payload = {
        "mode": "patch",
        "summary": topology_patch.describe_operations(operations),
        "analysis": analysis,
        "operations": operations,
        "source": source,
        "model": model,
        "session_id": session_id,
    }
    row = TopologyDraft(
        topology_id=topo_id,
        source=source,
        description=(text or "").strip(),
        draft_json=json.dumps(payload, ensure_ascii=False),
        validation_result=DraftValidation(
            valid=True,
            errors=[],
            warnings=[],
        ).model_dump_json(),
        status="pending",
        base_revision=int(base_revision if base_revision is not None else (topo.revision or 1)),
        replace=False,
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    return draft_to_out(db, row)


def diff_patch(db: Session, topo_id: int, operations: list[dict[str, Any]]) -> DraftDiff:
    """计算增量补丁相对当前拓扑的差异（预览用，不写库）。"""
    from app.services import topology_patch  # 局部导入避免循环依赖

    nodes = list(db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id)
    ))
    by_name = {node.name: node for node in nodes}
    node_by_id = {node.id: node for node in nodes}
    edges = list(db.scalars(
        select(TopologyEdge).where(TopologyEdge.topology_id == topo_id)
    ))
    current_pairs = {
        (node_by_id[edge.source_node_id].name, node_by_id[edge.target_node_id].name)
        for edge in edges
        if edge.source_node_id in node_by_id and edge.target_node_id in node_by_id
    }

    added_nodes: list[str] = []
    removed_nodes: list[str] = []
    modified_nodes: list[str] = []
    added_edges = 0
    removed_edges = 0
    intro_changed = False

    for operation in operations:
        op = operation.get("op")
        if op == topology_patch.OP_ADD_NODE:
            added_nodes.append(operation["name"])
        elif op == topology_patch.OP_REMOVE_NODE:
            removed_nodes.append(operation["name"])
        elif op in (topology_patch.OP_UPDATE_NODE, topology_patch.OP_SET_CONFIG):
            name = operation["name"]
            existing = by_name.get(name)
            if existing is None:
                added_nodes.append(name)
                continue
            fields = operation.get("fields") or {"config_note": operation.get("config_note")}
            changed = any(
                str(fields.get(key) or "") != str(getattr(existing, key, None) or "")
                for key in fields
            )
            if changed:
                modified_nodes.append(name)
        elif op == topology_patch.OP_ADD_EDGE:
            added_edges += 1
        elif op == topology_patch.OP_REMOVE_EDGE:
            removed_edges += 1
        elif op == topology_patch.OP_UPDATE_EDGE:
            pass

    return DraftDiff(
        replace=False,
        added_nodes=sorted(set(added_nodes)),
        removed_nodes=sorted(set(removed_nodes)),
        modified_nodes=sorted(set(modified_nodes)),
        added_edges=added_edges,
        removed_edges=removed_edges,
        intro_changed=intro_changed,
    )


def apply_patch(
    db: Session,
    topo_id: int,
    operations: list[dict[str, Any]],
    *,
    user_id: int | None = None,
) -> dict[str, Any]:
    """按增量补丁逐条修改现有拓扑（节点/连线增删改）。

    保持人工布局与其它节点不变；补丁涉及的节点若不存在则跳过并记录。
    """
    from app.services import topology_patch  # 局部导入避免循环依赖

    nodes = list(db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id)
    ))
    by_name = {node.name: node for node in nodes}
    edges = list(db.scalars(
        select(TopologyEdge).where(TopologyEdge.topology_id == topo_id)
    ))
    node_by_id = {node.id: node for node in nodes}
    skipped: list[str] = []

    created_nodes = 0
    created_edges = 0
    updated_nodes = 0
    removed_nodes = 0
    removed_edges = 0

    icons = topology_ai._icon_lookup(db)

    def _resolve_edge(source: str, target: str) -> TopologyEdge | None:
        for edge in edges:
            source_node = node_by_id.get(edge.source_node_id)
            target_node = node_by_id.get(edge.target_node_id)
            if source_node is None or target_node is None:
                continue
            pair = {source_node.name, target_node.name}
            if pair == {source, target}:
                return edge
        return None

    for operation in operations:
        op = operation.get("op")
        try:
            if op == topology_patch.OP_ADD_NODE:
                name = operation["name"]
                if name in by_name:
                    skipped.append(f"节点已存在：{name}")
                    continue
                node = topology_service.create_node(db, topo_id, NodeCreate(
                    node_type="device",
                    name=name,
                    device_type=operation.get("device_type"),
                    device_ip=operation.get("device_ip"),
                    status=operation.get("status"),
                    icon_id=icons.get(str(operation.get("device_type") or "")),
                    layer=int(operation.get("layer") or 0),
                    zone=operation.get("zone"),
                    notes=operation.get("notes"),
                    config_note=operation.get("config_note"),
                ))
                by_name[name] = node
                node_by_id[node.id] = node
                created_nodes += 1
            elif op in (topology_patch.OP_UPDATE_NODE, topology_patch.OP_SET_CONFIG):
                name = operation["name"]
                node = by_name.get(name)
                if node is None:
                    skipped.append(f"节点不存在：{name}")
                    continue
                if op == topology_patch.OP_SET_CONFIG:
                    fields = {"config_note": operation.get("config_note")}
                else:
                    fields = operation.get("fields") or {}
                payload = NodeUpdate(**{
                    key: value for key, value in fields.items()
                    if key in (
                        "device_type", "device_ip", "layer", "zone", "status",
                        "notes", "config_note",
                    )
                })
                if not payload.model_dump(exclude_unset=True):
                    skipped.append(f"节点无可更新字段：{name}")
                    continue
                topology_service.update_node(db, topo_id, node.id, payload)
                updated_nodes += 1
            elif op == topology_patch.OP_REMOVE_NODE:
                name = operation["name"]
                node = by_name.get(name)
                if node is None:
                    skipped.append(f"节点不存在：{name}")
                    continue
                topology_service.delete_node(db, topo_id, node.id)
                by_name.pop(name, None)
                node_by_id.pop(node.id, None)
                edges = [
                    edge for edge in edges
                    if edge.source_node_id != node.id and edge.target_node_id != node.id
                ]
                removed_nodes += 1
            elif op == topology_patch.OP_ADD_EDGE:
                source = by_name.get(operation["source"])
                target = by_name.get(operation["target"])
                if source is None or target is None:
                    skipped.append(
                        f"连线端点不存在：{operation['source']} → {operation['target']}"
                    )
                    continue
                topology_service.create_edge(db, topo_id, EdgeCreate(
                    source_node_id=source.id,
                    target_node_id=target.id,
                    is_decorative=True,
                    line_style=operation.get("line_style") or "straight",
                    link_role=operation.get("link_role") or "physical",
                    notes=operation.get("notes"),
                ))
                created_edges += 1
            elif op == topology_patch.OP_UPDATE_EDGE:
                edge = _resolve_edge(operation["source"], operation["target"])
                if edge is None:
                    skipped.append(
                        f"连线不存在：{operation['source']} → {operation['target']}"
                    )
                    continue
                fields = operation.get("fields") or {}
                payload = EdgeUpdate(**{
                    key: value for key, value in fields.items()
                    if key in ("notes", "link_role", "line_style", "is_decorative")
                })
                topology_service.update_edge(db, topo_id, edge.id, payload)
                updated_nodes += 0
            elif op == topology_patch.OP_REMOVE_EDGE:
                edge = _resolve_edge(operation["source"], operation["target"])
                if edge is None:
                    skipped.append(
                        f"连线不存在：{operation['source']} → {operation['target']}"
                    )
                    continue
                topology_service.delete_edge(db, topo_id, edge.id)
                edges = [item for item in edges if item.id != edge.id]
                removed_edges += 1
        except Exception as exc:  # 单条失败不影响其它操作
            skipped.append(f"操作执行失败（{op}）：{exc}")

    db.flush()
    topo = topology_service._get_topology(db, topo_id)
    return {
        "created_nodes": created_nodes,
        "created_edges": created_edges,
        "updated_nodes": updated_nodes,
        "removed_nodes": removed_nodes,
        "removed_edges": removed_edges,
        "skipped": skipped,
        "revision": int(topo.revision or 1),
    }


def apply_draft(
    db: Session,
    user: User,
    topo_id: int,
    draft_id: int,
    *,
    expected_revision: int | None = None,
) -> DraftApplyResult:
    """校验规则后事务性应用草稿；已处理草稿不可重复应用。

    并发语义分两类：
    - 增量补丁（patch）：只改动明确列出的节点/连线，基线漂移不构成冲突，
      仍逐条校验目标对象是否可执行，避免把他人的并发修改覆盖掉；
    - 整体重绘（replace）：会清空全部内容，必须要求 revision 严格一致。
    """
    row = get_draft(db, topo_id, draft_id)
    if row.status != "pending":
        raise ConflictError("草稿已处理，不能重复应用")

    payload = _parse_json(row.draft_json, {})
    if payload.get("mode") == "patch":
        result = _apply_patch_draft(db, user, topo_id, row, payload)
        _commit_draft(db, row)
        return result

    topo = topology_service.check_revision(
        db, topo_id, expected_revision if expected_revision is not None else row.base_revision
    )
    if int(row.base_revision) != int(topo.revision or 1):
        raise RevisionConflictError(row.base_revision, int(topo.revision or 1))

    validation = validate_draft(db, topo_id, payload, replace=bool(row.replace))
    if not validation.valid:
        row.validation_result = validation.model_dump_json()
        db.flush()
        raise ConflictError("草稿校验未通过，请重新生成", detail={"errors": validation.errors})

    applied = topology_ai.apply_draft(
        db, topo_id,
        payload.get("nodes") or [],
        payload.get("edges") or [],
        replace=bool(row.replace),
        intro=payload.get("intro"),
        user_id=user.id,
    )
    row.status = "applied"
    row.applied_at = datetime.now(timezone.utc)
    db.flush()
    return DraftApplyResult(
        draft_id=row.id,
        created_nodes=applied["created_nodes"],
        created_edges=applied["created_edges"],
        revision=applied["revision"],
        auto_snapshot_version=applied["auto_snapshot_version"],
        message=(
            f"已应用草稿：写入 {applied['created_nodes']} 个节点、"
            f"{applied['created_edges']} 条连线"
            + (f"，覆盖前已自动保存 v{applied['auto_snapshot_version']}" if applied["auto_snapshot_version"] else "")
        ),
    )


def _apply_patch_draft(
    db: Session,
    user: User,
    topo_id: int,
    row: TopologyDraft,
    payload: dict[str, Any],
) -> DraftApplyResult:
    """应用增量补丁草稿：先自动快照，再逐条执行操作。"""
    operations = payload.get("operations") or []
    errors, warnings = topology_patch_validate(
        db, topo_id, operations,
    )
    if errors:
        row.validation_result = DraftValidation(
            valid=False, errors=errors, warnings=warnings,
        ).model_dump_json()
        db.flush()
        raise ConflictError("补丁校验未通过，请重新生成", detail={"errors": errors})

    # 覆盖前自动快照，保证增量修改也可回滚
    auto_snapshot_version = topology_service.save_version(
        db, topo_id, "AI 增量修改前自动快照", user.id,
    )
    applied = apply_patch(db, topo_id, operations, user_id=user.id)
    row.status = "applied"
    row.applied_at = datetime.now(timezone.utc)
    row.validation_result = DraftValidation(
        valid=True, errors=[], warnings=warnings,
    ).model_dump_json()
    db.flush()
    message = (
        f"已应用增量补丁：新增 {applied['created_nodes']} 个节点、"
        f"{applied['created_edges']} 条连线，修改 {applied['updated_nodes']} 处，"
        f"删除 {applied['removed_nodes']} 个节点、{applied['removed_edges']} 条连线"
        + (f"；修改前已自动保存 v{auto_snapshot_version}" if auto_snapshot_version else "")
    )
    if applied["skipped"]:
        message += f"；跳过 {len(applied['skipped'])} 项"
    return DraftApplyResult(
        draft_id=row.id,
        created_nodes=applied["created_nodes"],
        created_edges=applied["created_edges"],
        revision=applied["revision"],
        auto_snapshot_version=auto_snapshot_version,
        message=message,
    )


def _commit_draft(db: Session, row: TopologyDraft) -> None:
    db.flush()


def topology_patch_validate(
    db: Session,
    topo_id: int,
    operations: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """校验增量补丁在当前拓扑上是否可执行。"""
    from app.services import topology_patch  # 局部导入避免循环依赖

    nodes = list(db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id)
    ))
    edges = list(db.scalars(
        select(TopologyEdge).where(TopologyEdge.topology_id == topo_id)
    ))
    node_by_id = {node.id: node for node in nodes}
    node_names = {node.name for node in nodes}
    edge_pairs = {
        (node_by_id[edge.source_node_id].name, node_by_id[edge.target_node_id].name)
        for edge in edges
        if edge.source_node_id in node_by_id and edge.target_node_id in node_by_id
    }
    return topology_patch.validate_patch(operations, node_names, edge_pairs)


def discard_draft(db: Session, topo_id: int, draft_id: int) -> dict[str, Any]:
    row = get_draft(db, topo_id, draft_id)
    if row.status == "pending":
        row.status = "discarded"
        db.flush()
    return {"draft_id": row.id, "status": row.status}
