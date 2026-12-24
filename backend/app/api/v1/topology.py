"""网络拓扑 API：拓扑 / 节点 / 边 / 版本 / 导入导出 / 草稿预览。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.core.errors import NotFoundError
from app.models.assets import Device
from app.models.auth import User
from app.schemas.interfaces import InterfaceListOut
from app.schemas.topology import (
    DraftApplyResult,
    EdgeCreate,
    EdgeOut,
    EdgePortsIn,
    EdgeUpdate,
    NodeCreate,
    NodeOut,
    NodeUpdate,
    SaveResult,
    TopologyAiChatIn,
    TopologyAiChatOut,
    TopologyAiMessageOut,
    TopologyAiSessionOut,
    TopologyCreate,
    TopologyDraftIn,
    TopologyDraftOut,
    TopologyGenerateIn,
    TopologyGenerateOut,
    TopologyOut,
    TopologySnapshot,
    TopologyUpdate,
    VersionOut,
)
from app.schemas.topology_analysis import (
    AnalysisDeviceOption,
    AnalysisRequest,
    ApplyRequest,
    ApplyResultOut,
    TopologyAnalysisOut,
)
from app.services import (
    ai_service, interface_service, topology_ai, topology_analysis,
    topology_apply, topology_chat, topology_draft, topology_service,
)

router = APIRouter(prefix="/topology", tags=["网络拓扑"])


def _commit(db: Session) -> None:
    """统一事务提交边界：任一步失败立即回滚，不留半成品。"""
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def _guard(db: Session, topo_id: int, expected_revision: int | None) -> None:
    """乐观锁守卫；客户端未传 revision 时保持向后兼容。"""
    topology_service.check_revision(db, topo_id, expected_revision)


# ---------- 拓扑 ----------

@router.get("", response_model=list[TopologyOut], summary="拓扑列表")
def list_topologies(
    category: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[TopologyOut]:
    return [topology_service.topology_to_out(db, t) for t in topology_service.list_topologies(db, category)]


@router.post("", response_model=TopologyOut, summary="创建拓扑")
def create_topology(
    payload: TopologyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> TopologyOut:
    topo = topology_service.create_topology(db, payload)
    log_action(db, "topology.create", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo.id, after=payload.model_dump())
    _commit(db)
    return topology_service.topology_to_out(db, topo)


@router.get("/{topo_id}", response_model=TopologyOut, summary="拓扑详情")
def get_topology(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> TopologyOut:
    return topology_service.topology_to_out(db, topology_service._get_topology(db, topo_id))


@router.put("/{topo_id}", response_model=TopologyOut, summary="编辑拓扑")
def update_topology(
    topo_id: int,
    payload: TopologyUpdate,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> TopologyOut:
    _guard(db, topo_id, expected_revision)
    topo = topology_service.update_topology(db, topo_id, payload)
    log_action(db, "topology.update", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after=payload.model_dump(exclude_unset=True))
    _commit(db)
    return topology_service.topology_to_out(db, topo)


@router.delete("/{topo_id}", summary="删除拓扑")
def delete_topology(
    topo_id: int,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:delete")),
) -> dict[str, str]:
    _guard(db, topo_id, expected_revision)
    topology_service.delete_topology(db, topo_id)
    log_action(db, "topology.delete", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id)
    _commit(db)
    return {"message": "拓扑已删除"}


# ---------- 节点 ----------

@router.get("/{topo_id}/nodes", response_model=list[NodeOut], summary="节点列表")
def list_nodes(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[NodeOut]:
    return topology_service.list_nodes(db, topo_id)


@router.post("/{topo_id}/nodes", response_model=NodeOut, summary="新增节点")
def create_node(
    topo_id: int,
    payload: NodeCreate,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> NodeOut:
    _guard(db, topo_id, expected_revision)
    node = topology_service.create_node(db, topo_id, payload)
    log_action(db, "topology.node.create", user_id=user.id, username=user.username,
               target_type="topology_node", target_id=f"topology:{topo_id}/node:{node.id}",
               after=payload.model_dump(mode="json"))
    _commit(db)
    return topology_service._enrich_node(db, node)


@router.put("/{topo_id}/nodes/{node_id}", response_model=NodeOut, summary="更新节点")
def update_node(
    topo_id: int,
    node_id: int,
    payload: NodeUpdate,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> NodeOut:
    _guard(db, topo_id, expected_revision)
    node = topology_service.update_node(db, topo_id, node_id, payload)
    log_action(db, "topology.node.update", user_id=user.id, username=user.username,
               target_type="topology_node", target_id=node_id, after=payload.model_dump(exclude_unset=True))
    _commit(db)
    return topology_service._enrich_node(db, node)


@router.delete("/{topo_id}/nodes/{node_id}", summary="删除节点")
def delete_node(
    topo_id: int,
    node_id: int,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:delete")),
) -> dict[str, str]:
    _guard(db, topo_id, expected_revision)
    topology_service.delete_node(db, topo_id, node_id)
    log_action(db, "topology.node.delete", user_id=user.id, username=user.username,
               target_type="topology_node", target_id=node_id)
    _commit(db)
    return {"message": "节点已删除"}


@router.get(
    "/{topo_id}/nodes/{node_id}/interfaces",
    response_model=InterfaceListOut,
    summary="节点设备接口清单（图形化展示）",
)
def list_node_interfaces(
    topo_id: int,
    node_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> InterfaceListOut:
    rows, summary = topology_service.node_interfaces(db, topo_id, node_id)
    return InterfaceListOut(
        items=[interface_service.to_out(i) for i in rows],
        summary=summary,
    )


# ---------- 边 ----------

@router.get("/{topo_id}/edges", response_model=list[EdgeOut], summary="边列表")
def list_edges(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[EdgeOut]:
    return topology_service.list_edges(db, topo_id)


@router.post("/{topo_id}/edges", response_model=EdgeOut, summary="新增连线")
def create_edge(
    topo_id: int,
    payload: EdgeCreate,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> EdgeOut:
    _guard(db, topo_id, expected_revision)
    edge = topology_service.create_edge(db, topo_id, payload)
    log_action(db, "topology.edge.create", user_id=user.id, username=user.username,
               target_type="topology_edge", target_id=edge.id, after=payload.model_dump())
    _commit(db)
    return topology_service._enrich_edge(db, edge)


@router.put("/{topo_id}/edges/{edge_id}", response_model=EdgeOut, summary="更新连线")
def update_edge(
    topo_id: int,
    edge_id: int,
    payload: EdgeUpdate,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> EdgeOut:
    _guard(db, topo_id, expected_revision)
    edge = topology_service.update_edge(db, topo_id, edge_id, payload)
    log_action(db, "topology.edge.update", user_id=user.id, username=user.username,
               target_type="topology_edge", target_id=edge_id, after=payload.model_dump(exclude_unset=True))
    _commit(db)
    return topology_service._enrich_edge(db, edge)


@router.put("/{topo_id}/edges/{edge_id}/ports", response_model=EdgeOut, summary="绑定连线两端设备端口（端口级连接）")
def bind_edge_ports(
    topo_id: int,
    edge_id: int,
    payload: EdgePortsIn,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> EdgeOut:
    _guard(db, topo_id, expected_revision)
    edge = topology_service.bind_edge_ports(
        db, topo_id, edge_id, payload.source_interface_id, payload.target_interface_id,
    )
    log_action(db, "topology.edge.ports", user_id=user.id, username=user.username,
               target_type="topology_edge", target_id=edge_id, after=payload.model_dump())
    _commit(db)
    return topology_service._enrich_edge(db, edge)


@router.delete("/{topo_id}/edges/{edge_id}", summary="删除连线")
def delete_edge(
    topo_id: int,
    edge_id: int,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:delete")),
) -> dict[str, str]:
    _guard(db, topo_id, expected_revision)
    topology_service.delete_edge(db, topo_id, edge_id)
    log_action(db, "topology.edge.delete", user_id=user.id, username=user.username,
               target_type="topology_edge", target_id=edge_id)
    _commit(db)
    return {"message": "连线已删除"}


# ---------- 快照 / 版本 / 导入导出 ----------

@router.get("/{topo_id}/snapshot", response_model=TopologySnapshot, summary="导出拓扑快照")
def export_snapshot(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:export")),
) -> TopologySnapshot:
    return topology_service.build_snapshot(db, topo_id)


@router.post("/{topo_id}/save", response_model=SaveResult, summary="保存版本")
def save_version(
    topo_id: int,
    description: str | None = None,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
) -> SaveResult:
    _guard(db, topo_id, expected_revision)
    version = topology_service.save_version(db, topo_id, description, user.id)
    log_action(db, "topology.version.save", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after={"version": version})
    _commit(db)
    return SaveResult(version=version, message=f"已保存版本 v{version}")


@router.get("/{topo_id}/versions", response_model=list[VersionOut], summary="版本列表")
def list_versions(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:read")),
) -> list[VersionOut]:
    return topology_service.list_versions(db, topo_id)


class RestoreRequest(BaseModel):
    version: int
    expected_revision: int | None = None


@router.post("/{topo_id}/restore", response_model=TopologySnapshot, summary="恢复版本")
def restore_version(
    topo_id: int,
    payload: RestoreRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:restore")),
) -> TopologySnapshot:
    _guard(db, topo_id, payload.expected_revision)
    snapshot = topology_service.restore_version(db, topo_id, payload.version, user.id)
    log_action(db, "topology.version.restore", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after={"version": payload.version})
    _commit(db)
    return snapshot


@router.put("/{topo_id}/import", response_model=TopologyOut, summary="导入拓扑数据")
def import_topology(
    topo_id: int,
    payload: TopologySnapshot,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:restore")),
) -> TopologyOut:
    _guard(db, topo_id, expected_revision)
    topology_service.apply_snapshot(db, topo_id, payload)
    log_action(db, "topology.import", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after={"nodes": len(payload.nodes)})
    _commit(db)
    return topology_service.topology_to_out(db, topology_service._get_topology(db, topo_id))


# ---------- 自动分析 ----------

def _analysis_device_ids(db: Session, topo_id: int, requested: list[int]) -> list[int]:
    """确定参与分析的设备清单。

    优先级：请求显式指定 > 拓扑内已关联设备 > **已采集过配置的设备**。

    最后一级回退是为了解决"用户已执行拓扑发现采集、但拓扑里还没建设备节点"
    的场景——此前这种情况会返回空清单，前端误提示"请先执行拓扑发现采集"，
    明明数据已经采好了却分析不出任何东西。
    """
    if requested:
        return [int(x) for x in requested]
    from app.models.network import CollectionResult, DeviceConfigBackup, TopologyNode

    nodes = db.scalars(select(TopologyNode).where(TopologyNode.topology_id == topo_id))
    device_ids = [node.device_id for node in nodes if node.device_id]
    if device_ids:
        return device_ids

    # 拓扑内没有关联设备：回退到有配置备份的设备（采集过的设备）
    backup_ids = {
        row[0] for row in db.execute(select(DeviceConfigBackup.device_id).distinct())
        if row[0] is not None
    }
    discovery_ids = {
        row[0] for row in db.execute(
            select(CollectionResult.device_id)
            .where(CollectionResult.result_type == "discovery")
            .distinct()
        )
        if row[0] is not None
    }
    collected = backup_ids | discovery_ids
    if collected:
        return sorted(collected)

    # 连采集数据都没有：返回拓扑节点（可能为空），让分析引擎给出空结果
    return device_ids


@router.get(
    "/{topo_id}/analysis/devices",
    response_model=list[AnalysisDeviceOption],
    summary="自动分析可选设备列表（采集状态）",
)
def analysis_device_options(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:analyze")),
) -> list[AnalysisDeviceOption]:
    """返回可参与分析的设备，供前端勾选。

    候选设备与分析范围一致：拓扑已关联设备优先，否则回退到已采集配置的
    设备。每项带上是否有配置备份 / 拓扑发现采集结果，便于用户判断。
    """
    from app.models.network import CollectionResult, DeviceConfigBackup

    topology_service._get_topology(db, topo_id)
    device_ids = _analysis_device_ids(db, topo_id, [])
    options: list[AnalysisDeviceOption] = []
    for device_id in device_ids:
        device = db.get(Device, device_id)
        if device is None:
            continue
        backup = db.scalar(
            select(DeviceConfigBackup)
            .where(DeviceConfigBackup.device_id == device_id)
            .order_by(DeviceConfigBackup.version.desc())
        )
        has_discovery = db.scalar(
            select(CollectionResult.id)
            .where(
                CollectionResult.device_id == device_id,
                CollectionResult.result_type == "discovery",
            )
            .limit(1)
        )
        options.append(AnalysisDeviceOption(
            device_id=device_id,
            device_name=device.name,
            management_ip=device.management_ip,
            has_backup=backup is not None,
            has_discovery=has_discovery is not None,
            backup_version=backup.version if backup else None,
        ))
    return options


@router.post(
    "/{topo_id}/analysis",
    response_model=TopologyAnalysisOut,
    summary="从采集配置自动分析线路关系与 IP 划分（生成草稿，不落库）",
)
def analyze_topology(
    topo_id: int,
    payload: AnalysisRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:analyze")),
) -> TopologyAnalysisOut:
    topology_service._get_topology(db, topo_id)
    device_ids = _analysis_device_ids(db, topo_id, payload.device_ids)
    analysis = topology_analysis.build_analysis(db, device_ids)
    result = TopologyAnalysisOut.model_validate(analysis)

    # AI 仅作辅助解释：失败不影响规则结果
    try:
        result.ai_comment = ai_service.explain_topology_analysis(db, user, analysis)
    except Exception:
        result.ai_comment = None
    return result


@router.post(
    "/{topo_id}/analysis/apply",
    response_model=ApplyResultOut,
    summary="确认后把分析草稿写入拓扑与 IPAM",
)
def apply_topology_analysis(
    topo_id: int,
    payload: ApplyRequest,
    expected_revision: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:apply")),
) -> ApplyResultOut:
    _guard(db, topo_id, expected_revision)
    device_ids = _analysis_device_ids(db, topo_id, payload.device_ids)
    analysis = topology_analysis.build_analysis(db, device_ids)
    result = topology_apply.apply_analysis(
        db, topo_id, analysis,
        link_keys=payload.link_keys,
        prefix_cidrs=payload.prefix_cidrs,
        create_missing_nodes=payload.create_missing_nodes,
    )
    log_action(db, "topology.analysis.apply", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after=result)
    _commit(db)
    return ApplyResultOut(**result)


# ---------- AI 生成演示拓扑（直接落库，保留兼容） ----------

@router.post(
    "/{topo_id}/ai-generate",
    response_model=TopologyGenerateOut,
    summary="按自然语言描述自动绘制演示拓扑（AI 优先，规则降级）",
)
def ai_generate_topology(
    topo_id: int,
    payload: TopologyGenerateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:ai")),
) -> TopologyGenerateOut:
    result = topology_ai.generate_topology(
        db, user, topo_id, payload.description,
        apply=payload.apply, replace=payload.replace,
        expected_revision=payload.expected_revision,
    )
    log_action(
        db, "topology.ai.generate", user_id=user.id, username=user.username,
        target_type="topology", target_id=topo_id,
        after={
            "source": result.source,
            "model": result.model,
            "description": payload.description[:200],
            "created_nodes": result.created_nodes,
            "created_edges": result.created_edges,
            "replace": payload.replace,
        },
    )
    _commit(db)
    return result


# ---------- AI 草稿预览 / 差异应用 ----------

@router.post(
    "/{topo_id}/ai-draft",
    response_model=TopologyDraftOut,
    summary="生成 AI 演示拓扑草稿并预览差异（不修改正式拓扑）",
)
def create_ai_draft(
    topo_id: int,
    payload: TopologyDraftIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:ai")),
) -> TopologyDraftOut:
    draft = topology_draft.create_draft(
        db, user, topo_id, payload.description,
        replace=payload.replace, expected_revision=payload.expected_revision,
    )
    log_action(db, "topology.ai.draft.create", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id,
               after={"draft_id": draft.id, "source": draft.source, "replace": payload.replace})
    _commit(db)
    return draft


@router.get(
    "/{topo_id}/drafts",
    response_model=list[TopologyDraftOut],
    summary="拓扑待审核草稿列表",
)
def list_topology_drafts(
    topo_id: int,
    status: str = Query(default="pending"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:read")),
) -> list[TopologyDraftOut]:
    return topology_draft.list_drafts(db, topo_id, status)


@router.get(
    "/{topo_id}/drafts/{draft_id}",
    response_model=TopologyDraftOut,
    summary="草稿详情与差异预览",
)
def get_topology_draft(
    topo_id: int,
    draft_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:read")),
) -> TopologyDraftOut:
    return topology_draft.draft_to_out(db, topology_draft.get_draft(db, topo_id, draft_id))


class DraftApplyIn(BaseModel):
    expected_revision: int | None = None


@router.post(
    "/{topo_id}/drafts/{draft_id}/apply",
    response_model=DraftApplyResult,
    summary="确认后事务性应用草稿",
)
def apply_topology_draft(
    topo_id: int,
    draft_id: int,
    payload: DraftApplyIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:apply")),
) -> DraftApplyResult:
    result = topology_draft.apply_draft(
        db, user, topo_id, draft_id,
        expected_revision=payload.expected_revision if payload else None,
    )
    log_action(db, "topology.ai.draft.apply", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id,
               after=result.model_dump())
    _commit(db)
    return result


@router.post(
    "/{topo_id}/drafts/{draft_id}/discard",
    summary="废弃待审核草稿",
)
def discard_topology_draft(
    topo_id: int,
    draft_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:ai")),
) -> dict[str, object]:
    result = topology_draft.discard_draft(db, topo_id, draft_id)
    log_action(db, "topology.ai.draft.discard", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after=result)
    _commit(db)
    return result


# ---------- 对话式拓扑 AI（持续分析与改进） ----------

@router.post(
    "/{topo_id}/ai/chat",
    response_model=TopologyAiChatOut,
    summary="与拓扑 AI 助手对话：分析现状并给出可预览的增量修改建议",
)
def chat_with_topology_ai(
    topo_id: int,
    payload: TopologyAiChatIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:ai")),
) -> TopologyAiChatOut:
    result = topology_chat.chat(
        db, user, topo_id, payload.message,
        session_id=payload.session_id,
        expected_revision=payload.expected_revision,
    )
    log_action(
        db, "topology.ai.chat", user_id=user.id, username=user.username,
        target_type="topology", target_id=topo_id,
        after={
            "session_id": result["session_id"],
            "source": result["source"],
            "operations": len(result["operations"]),
            "draft_id": result["draft_id"],
        },
    )
    _commit(db)
    return TopologyAiChatOut(**result)


@router.get(
    "/{topo_id}/ai/sessions",
    response_model=list[TopologyAiSessionOut],
    summary="AI 助手会话列表",
)
def list_topology_ai_sessions(
    topo_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:read")),
) -> list[TopologyAiSessionOut]:
    return [
        TopologyAiSessionOut.model_validate(row)
        for row in topology_chat.list_sessions(db, topo_id)
    ]


@router.get(
    "/{topo_id}/ai/sessions/{session_id}/messages",
    response_model=list[TopologyAiMessageOut],
    summary="AI 助手会话消息历史",
)
def list_topology_ai_messages(
    topo_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("topology:read")),
) -> list[TopologyAiMessageOut]:
    return [
        TopologyAiMessageOut.model_validate(topology_chat.message_to_out(row))
        for row in topology_chat.list_messages(db, topo_id, session_id)
    ]


@router.delete(
    "/{topo_id}/ai/sessions/{session_id}",
    summary="删除 AI 助手会话",
)
def delete_topology_ai_session(
    topo_id: int,
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:ai")),
) -> dict[str, object]:
    result = topology_chat.delete_session(db, topo_id, session_id)
    log_action(db, "topology.ai.session.delete", user_id=user.id, username=user.username,
               target_type="topology", target_id=topo_id, after=result)
    _commit(db)
    return result
