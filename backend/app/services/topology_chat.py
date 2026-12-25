"""拓扑 AI 助手：多轮对话式分析与改进。

与「一次性生成演示拓扑」不同，本模块面向**持续改进**场景：
每一轮对话都会把当前拓扑的真实状态（节点、连线、层级、配置说明缺口）
以及设计体检结果一起交给大模型，让它既能给出专业结论，
也能提出细粒度的增量补丁，由用户预览差异后确认应用。

对话历史持久化在 topology_ai_sessions / topology_ai_messages，
刷新页面后仍可继续之前的讨论。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models.auth import User
from app.models.network import (
    TopologyAiMessage,
    TopologyAiSession,
    TopologyEdge,
    TopologyNode,
    Topology,
)
from app.services import ai_service, topology_ai, topology_draft, topology_patch, topology_service

logger = logging.getLogger(__name__)

# 送入模型的对话历史条数上限，防止上下文无限增长
MAX_HISTORY_MESSAGES = 12
MAX_CONTEXT_NODES = 60
MAX_CONTEXT_EDGES = 120

_CHAT_SYSTEM_PROMPT = """你是 NetOps Studio 的网络架构顾问，正在与用户围绕**一张已有的网络拓扑图**持续协作。

你的任务分两部分：
1. **分析**：结合当前拓扑的真实状态与体检结果，指出结构性问题与改进方向，语言专业、直接、可执行。
2. **改图**：如果用户明确要求增删设备、改链路或补充配置，输出增量补丁（operations），
   补丁会在用户预览差异并确认后才真正写入拓扑。

【当前拓扑上下文】会随每轮对话提供，包含节点清单、连线清单与体检问题。
节点用名称标识；补丁中的 source/target/name 必须使用上下文里出现的**真实节点名称**，
不要臆造名称，也不要使用编号或别名。

【补丁操作格式】只输出 JSON 对象，不要 Markdown 代码块：
{"analysis":"面向用户的专业结论与建议（中文，200 字以内，可分点）",
 "operations":[{"op":"add_node","name":"汇聚交换机-01","device_type":"switch","layer":4,"zone":"汇聚区","config_note":"该设备应做的网络配置"},
               {"op":"update_node","name":"核心交换机-01","fields":{"layer":3,"config_note":"补充后的配置说明"}},
               {"op":"remove_node","name":"旧汇聚交换机"},
               {"op":"add_edge","source":"核心交换机-01","target":"汇聚交换机-01","notes":"2×10GE Eth-Trunk","link_role":"physical"},
               {"op":"update_edge","source":"防火墙-01","target":"核心交换机-01","fields":{"notes":"10GE","link_role":"backup"}},
               {"op":"remove_edge","source":"旧汇聚交换机","target":"接入交换机-01"},
               {"op":"set_config","name":"接入交换机-01","config_note":"VLAN 划分与端口配置要点"}]}

【整体重绘格式】当用户明确要求「重新画一张…」「按描述重绘整张图」时，改用：
{"analysis":"说明重绘思路","mode":"redraw",
 "principle":"拓扑原理","scenarios":["应用场景"],"key_points":["设计要点"],
 "nodes":[{"key":"n1","name":"核心交换机-01","device_type":"switch","layer":3,"config_note":"配置要点"}],
 "edges":[{"source":"n1","target":"n2","label":"10GE","link_role":"physical"}]}

规则：
1. operations 为空数组表示只做分析不改图；不要为了显得有产出而强行给出补丁。
2. 增量改进用 operations（只动必要的部分，保留其余设备）；整体重绘才用 mode=redraw。
3. device_type 只能取：network_cloud、router、firewall、switch、security、server、wireless_ap、access_device、printer、terminal。
4. layer 层级：0 互联网出口，1 路由器，2 防火墙，3 核心交换机，4 汇聚交换机，5 接入交换机/负载均衡，6 服务器，7 终端/无线AP。
5. 不要编造 IP 地址；用户没提供就不要填 device_ip。
6. 补丁中的节点名称必须与上下文完全一致；新增节点才使用新名称。
7. 删除节点属于破坏性操作，仅在用户明确要求时给出。
8. 每个新增/修改的节点都要写 config_note，写清 VLAN/网关/路由协议/安全策略等具体要点，不要空洞套话。
9. 必须输出**完整闭合的单个 JSON 对象**，不能中途截断；重绘时控制篇幅：节点通常不超过 12 个、连线不超过 20 条，
   analysis 150 字以内，config_note 60 字以内，principle 120 字以内，scenarios 2~3 条，key_points 3~5 条。
"""


def _load_nodes(db: Session, topo_id: int) -> list[TopologyNode]:
    return list(db.scalars(
        select(TopologyNode).where(TopologyNode.topology_id == topo_id).order_by(TopologyNode.id)
    ))


def _load_edges(db: Session, topo_id: int) -> list[TopologyEdge]:
    return list(db.scalars(
        select(TopologyEdge).where(TopologyEdge.topology_id == topo_id).order_by(TopologyEdge.id)
    ))


def build_context(db: Session, topo_id: int) -> dict[str, Any]:
    """构造当前拓扑的结构化上下文，供模型理解现状。"""
    topo = topology_service._get_topology(db, topo_id)
    nodes = _load_nodes(db, topo_id)
    edges = _load_edges(db, topo_id)
    node_by_id = {node.id: node for node in nodes}

    node_items = []
    for node in nodes[:MAX_CONTEXT_NODES]:
        node_items.append({
            "name": node.name,
            "device_type": node.device_type,
            "layer": node.layer,
            "zone": node.zone,
            "device_ip": node.device_ip,
            "has_config": bool((node.config_note or "").strip()),
            "is_real_device": node.device_id is not None,
        })

    edge_items = []
    for edge in edges[:MAX_CONTEXT_EDGES]:
        source = node_by_id.get(edge.source_node_id)
        target = node_by_id.get(edge.target_node_id)
        if source is None or target is None:
            continue
        edge_items.append({
            "source": source.name,
            "target": target.name,
            "label": edge.notes,
            "link_role": edge.link_role,
        })

    intro = {}
    if topo.design_intro:
        try:
            parsed = json.loads(topo.design_intro)
            intro = parsed if isinstance(parsed, dict) else {}
        except ValueError:
            intro = {}

    return {
        "topology_name": topo.name,
        "revision": int(topo.revision or 1),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": node_items,
        "edges": edge_items,
        "design_intro": intro,
    }


def build_health_context(db: Session, topo_id: int) -> list[str]:
    """复用既有草稿校验规则生成体检问题，作为分析输入。"""
    from app.services import topology_draft  # 局部导入避免循环依赖

    nodes = _load_nodes(db, topo_id)
    edges = _load_edges(db, topo_id)
    node_by_id = {node.id: node for node in nodes}
    payload = {
        "nodes": [
            {
                "key": f"n{node.id}",
                "name": node.name,
                "device_type": node.device_type,
                "device_ip": node.device_ip,
                "layer": node.layer,
                "config_note": node.config_note,
            }
            for node in nodes
        ],
        "edges": [
            {
                "source": f"n{edge.source_node_id}",
                "target": f"n{edge.target_node_id}",
                "label": edge.notes,
                "link_role": edge.link_role,
                "line_style": edge.line_style,
            }
            for edge in edges
            if edge.source_node_id in node_by_id and edge.target_node_id in node_by_id
        ],
    }
    validation = topology_draft.validate_draft(db, topo_id, payload, replace=True)
    return validation.errors + validation.warnings


# ---------------- 会话管理 ----------------

def create_session(db: Session, user: User, topo_id: int, title: str | None = None) -> TopologyAiSession:
    topology_service._get_topology(db, topo_id)
    session = TopologyAiSession(
        topology_id=topo_id,
        title=(title or "新会话").strip()[:128] or "新会话",
        base_revision=int(topology_service._get_topology(db, topo_id).revision or 1),
        created_by=user.id,
    )
    db.add(session)
    db.flush()
    return session


def list_sessions(db: Session, topo_id: int) -> list[TopologyAiSession]:
    topology_service._get_topology(db, topo_id)
    return list(db.scalars(
        select(TopologyAiSession)
        .where(TopologyAiSession.topology_id == topo_id)
        .order_by(TopologyAiSession.updated_at.desc(), TopologyAiSession.id.desc())
    ))


def get_session(db: Session, topo_id: int, session_id: int) -> TopologyAiSession:
    session = db.scalar(
        select(TopologyAiSession).where(
            TopologyAiSession.id == session_id, TopologyAiSession.topology_id == topo_id
        )
    )
    if session is None:
        raise NotFoundError(f"AI 会话不存在：{session_id}")
    return session


def list_messages(db: Session, topo_id: int, session_id: int) -> list[TopologyAiMessage]:
    get_session(db, topo_id, session_id)
    return list(db.scalars(
        select(TopologyAiMessage)
        .where(TopologyAiMessage.session_id == session_id)
        .order_by(TopologyAiMessage.id)
    ))


def delete_session(db: Session, topo_id: int, session_id: int) -> dict[str, Any]:
    session = get_session(db, topo_id, session_id)
    db.delete(session)
    db.flush()
    return {"session_id": session_id, "deleted": True}


def _append_message(
    db: Session,
    session_id: int,
    role: str,
    content: str,
    *,
    payload: dict[str, Any] | None = None,
    base_revision: int = 1,
) -> TopologyAiMessage:
    message = TopologyAiMessage(
        session_id=session_id,
        role=role,
        content=content,
        payload=json.dumps(payload, ensure_ascii=False) if payload else None,
        base_revision=base_revision,
    )
    db.add(message)
    db.flush()
    return message


def _message_payload(message: TopologyAiMessage) -> dict[str, Any]:
    if not message.payload:
        return {}
    try:
        parsed = json.loads(message.payload)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _normalize_assistant_content(content: str, depth: int = 0) -> str:
    """兼容旧数据：早期版本可能把模型整段 JSON 原文存成 assistant 消息内容，展示/续聊前提取 analysis。"""
    text = (content or "").strip()
    if not _looks_like_json(text) or depth > 2:
        return text
    parsed = ai_service._parse_json_object(text)
    if parsed is not None:
        analysis = str(parsed.get("analysis") or parsed.get("reply") or "").strip()
        if analysis:
            return _normalize_assistant_content(analysis, depth + 1) if _looks_like_json(analysis) else analysis
    # 旧数据可能是被截断的 JSON，或解析到的是内部嵌套对象：直接从原文提取 analysis 字段
    partial = _extract_partial_analysis(text)
    if partial:
        return _normalize_assistant_content(partial, depth + 1) if _looks_like_json(partial) else partial
    return text


def message_to_out(message: TopologyAiMessage) -> dict[str, Any]:
    payload = _message_payload(message)
    content = message.content
    if message.role == "assistant":
        content = _normalize_assistant_content(content)
        if payload.get("analysis"):
            payload = {
                **payload,
                "analysis": _normalize_assistant_content(str(payload.get("analysis") or "")),
            }
    return {
        "id": message.id,
        "session_id": message.session_id,
        "role": message.role,
        "content": content,
        "payload": payload,
        "base_revision": message.base_revision,
        "created_at": message.created_at,
    }


# ---------------- 对话主流程 ----------------

def _build_messages(
    db: Session,
    session: TopologyAiSession,
    user_text: str,
    context: dict[str, Any],
    health: list[str],
) -> list[dict[str, str]]:
    """组装发给模型的消息：系统提示 + 历史对话 + 当前拓扑状态 + 用户提问。"""
    messages: list[dict[str, str]] = [
        {"role": "system", "content": _CHAT_SYSTEM_PROMPT},
    ]

    history = list(db.scalars(
        select(TopologyAiMessage)
        .where(TopologyAiMessage.session_id == session.id)
        .order_by(TopologyAiMessage.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
    ))
    for item in reversed(history):
        if item.role not in ("user", "assistant"):
            continue
        content = item.content
        if item.role == "assistant":
            content = _normalize_assistant_content(content)
            extra = _message_payload(item).get("analysis")
            if extra:
                extra_text = _normalize_assistant_content(str(extra))
                if extra_text and extra_text not in content:
                    content = f"{content}\n（当时给出的分析：{extra_text}）"
        messages.append({"role": item.role, "content": content})

    state = {
        "当前拓扑状态": context,
        "体检问题": health or ["暂无明显问题"],
    }
    messages.append({
        "role": "user",
        "content": (
            f"【当前拓扑状态】\n{json.dumps(state, ensure_ascii=False)}\n\n"
            f"【本轮问题】{user_text}"
        ),
    })
    return messages


def _looks_like_json(text: str) -> bool:
    """判断模型回答是否像 JSON（用于区分纯文本闲聊与半截/非法 JSON）。"""
    stripped = (text or "").lstrip()
    if stripped.startswith("{"):
        return True
    if stripped.startswith("```"):
        body = stripped.strip("`").strip()
        return body.lower().startswith("json") or body.lstrip().startswith("{")
    return False


def _extract_partial_analysis(text: str) -> str | None:
    """从被截断的 JSON 文本里尽量摘出 analysis 字段，避免把半截 JSON 展示给用户。"""
    match = re.search(r'"analysis"\s*:\s*"((?:\\.|[^"\\])*)"', text or "")
    if not match:
        return None
    try:
        value = json.loads('"' + match.group(1) + '"')
    except ValueError:
        value = match.group(1)
    value = str(value or "").strip()
    return value or None


def chat(
    db: Session,
    user: User,
    topo_id: int,
    user_text: str,
    *,
    session_id: int | None = None,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """执行一轮对话：分析当前拓扑并给出增量补丁建议。

    返回 {session_id, messages: [...], analysis, operations, draft_id, source, model, fallback_reason}

    注意：对话本身是只读语义（只写会话与草稿，不改正式拓扑），
    因此客户端携带的 expected_revision 过期时不应拒绝本次对话，
    只用于标记建议所基于的基线版本，真正写入拓扑时才做严格并发校验。
    """
    topo = topology_service._get_topology(db, topo_id)
    text = (user_text or "").strip()
    if len(text) < 2:
        raise ValueError("请输入需要分析或改进的内容")

    if session_id:
        session = get_session(db, topo_id, session_id)
    else:
        session = create_session(db, user, topo_id, title=text[:32])

    revision = int(topo.revision or 1)
    stale_base = expected_revision is not None and int(expected_revision) != revision
    _append_message(db, session.id, "user", text, base_revision=revision)

    context = build_context(db, topo_id)
    health = build_health_context(db, topo_id)
    messages = _build_messages(db, session, text, context, health)

    analysis = ""
    operations: list[dict[str, Any]] = []
    dropped: list[str] = []
    draft_id: int | None = None
    draft_mode = "patch"
    source = "rule"
    model_name: str | None = None
    fallback_reason: str | None = None

    config: dict[str, Any] = {}
    api_key: str | None = None
    try:
        config = ai_service.get_effective_config()
        if config.get("enabled"):
            api_key = ai_service.get_api_key(config)
    except Exception as exc:  # 配置读取异常不应阻断对话
        logger.warning("读取 AI 配置失败：%s", exc)
        fallback_reason = f"读取 AI 配置失败：{exc}"
    if not config.get("enabled") or not api_key:
        fallback_reason = fallback_reason or "未启用大模型或未配置 API Key"

    if config.get("enabled") and api_key:
        try:
            # 整图重绘 JSON 较长（含每节点配置），初始额度不低于 8192；
            # 若仍被 finish_reason=length 截断，call_model_with_retry 会继续升额重试。
            answer, _ = ai_service.call_model_with_retry(
                config, api_key, messages, min_tokens=8192,
            )
            raw_answer = (answer or "").strip()
            parsed = ai_service._parse_json_object(raw_answer)
            if parsed is None:
                if _looks_like_json(raw_answer):
                    # JSON 被截断/损坏：不要把半截 JSON 当正文展示，尽量摘出 analysis 并说明原因
                    partial = _extract_partial_analysis(raw_answer)
                    fallback_reason = (
                        "模型输出因长度限制被截断，未生成完整拓扑草稿；请重试，或精简节点与配置描述后再试"
                    )
                    notice = "（提示：模型输出超出长度限制被截断，本轮未生成拓扑草稿，请重试。）"
                    analysis = f"{partial}\n\n{notice}" if partial else notice
                else:
                    # 模型返回纯文本（未按 JSON 约定输出）：直接作为分析回答，不丢内容也不报错
                    analysis = raw_answer
                operations, dropped = [], []
            else:
                analysis = str(
                    parsed.get("analysis") or parsed.get("reply") or ""
                ).strip()
                mode = str(parsed.get("mode") or "patch").strip().lower()
                if mode == "redraw":
                    # 用户要求整体重绘：产出整图草稿，走既有「replace」草稿闭环
                    redraw_nodes, redraw_edges = topology_ai.normalize_draft(parsed)
                    if redraw_nodes:
                        redraw_intro = topology_ai.normalize_intro(parsed, redraw_nodes)
                        draft = topology_draft.create_redraw_draft(
                            db, user, topo_id, text,
                            nodes=redraw_nodes, edges=redraw_edges, intro=redraw_intro,
                            analysis=analysis, source="ai",
                            model=str(config.get("model") or "") or None,
                            base_revision=revision,
                        )
                        draft_id = draft.id
                        draft_mode = "replace"
                    else:
                        # 声明了重绘但没有可用节点：尝试按普通补丁解析
                        operations, dropped = topology_patch.normalize_patch(parsed)
                else:
                    operations, dropped = topology_patch.normalize_patch(parsed)
                if not analysis and not operations:
                    analysis = raw_answer
            source = "ai"
            model_name = str(config.get("model") or "") or None
        except Exception as exc:
            logger.warning("AI 对话失败：%s", exc)
            fallback_reason = str(exc)

    if source != "ai":
        analysis = _rule_analysis(context, health, fallback_reason)

    node_names = {item["name"] for item in context["nodes"]}
    edge_pairs = {
        (item["source"], item["target"]) for item in context["edges"]
    }
    errors, warnings = topology_patch.validate_patch(operations, node_names, edge_pairs)

    if draft_id is None and operations and not errors:
        draft = topology_draft.create_patch_draft(
            db, user, topo_id, session.id,
            text=text, operations=operations, analysis=analysis,
            source=source, model=model_name,
            base_revision=revision,
        )
        draft_id = draft.id

    payload = {
        "analysis": analysis,
        "mode": draft_mode,
        "operations": operations,
        "operation_summaries": topology_patch.describe_operations(operations),
        "dropped": dropped,
        "errors": errors,
        "warnings": warnings,
        "draft_id": draft_id,
        "source": source,
        "model": model_name,
        "fallback_reason": fallback_reason,
        "stale_base": stale_base,
    }
    reply = analysis or "已完成本轮分析。"
    if source != "ai":
        reply = f"{reply}\n\n（本次未调用大模型：{fallback_reason}）"
    assistant = _append_message(
        db, session.id, "assistant", reply, payload=payload, base_revision=revision,
    )
    session.base_revision = revision

    return {
        "session_id": session.id,
        "session_title": session.title,
        "messages": [message_to_out(item) for item in list_messages(db, topo_id, session.id)],
        "analysis": analysis,
        "mode": draft_mode,
        "operations": operations,
        "operation_summaries": payload["operation_summaries"],
        "dropped": dropped,
        "errors": errors,
        "warnings": warnings,
        "draft_id": draft_id,
        "source": source,
        "model": model_name,
        "fallback_reason": fallback_reason,
        "stale_base": stale_base,
        "message_id": assistant.id,
        "revision": revision,
    }


def _rule_analysis(
    context: dict[str, Any],
    health: list[str],
    fallback_reason: str | None,
) -> str:
    """未启用大模型时的本地分析结论，保证对话链路仍然可用。"""
    node_count = context.get("node_count", 0)
    edge_count = context.get("edge_count", 0)
    lines = [
        f"当前拓扑「{context.get('topology_name', '')}」共 {node_count} 个节点、{edge_count} 条连线。",
    ]
    missing_config = [
        item["name"] for item in context.get("nodes", [])
        if not item.get("has_config")
    ]
    if missing_config:
        lines.append("以下设备缺少建议网络配置：" + "、".join(missing_config[:8]))
    if health:
        lines.append("体检发现：" + "；".join(health[:8]))
    else:
        lines.append("结构体检未发现明显问题。")
    lines.append("启用大模型后可获得更深入的结构分析与具体改图建议。")
    return "\n".join(lines)
