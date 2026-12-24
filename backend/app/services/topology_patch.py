"""AI 增量补丁：让大模型以「增删改」方式小步改进现有拓扑。

对话式 AI 与一次性生成的核心区别：一次性生成只能整体重画（replace），
而持续改进需要表达「加一台汇聚交换机」「把这条链路改成备份链路」
「补充该设备的配置说明」等细粒度意图。

本模块定义补丁协议、规范化与校验；实际落库仍走既有草稿事务机制，
保证「先预览差异、再确认应用、失败可回滚」。
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.services.topology_ai import _KNOWN_TYPES

MAX_PATCH_OPS = 40
MAX_NODE_NAME_LEN = 128

# 支持的补丁操作类型
OP_ADD_NODE = "add_node"
OP_UPDATE_NODE = "update_node"
OP_REMOVE_NODE = "remove_node"
OP_ADD_EDGE = "add_edge"
OP_UPDATE_EDGE = "update_edge"
OP_REMOVE_EDGE = "remove_edge"
OP_SET_CONFIG = "set_config"

_VALID_OPS = {
    OP_ADD_NODE, OP_UPDATE_NODE, OP_REMOVE_NODE,
    OP_ADD_EDGE, OP_UPDATE_EDGE, OP_REMOVE_EDGE, OP_SET_CONFIG,
}

# 节点可被 AI 修改的字段（白名单，防止越权改关联真实资产）
NODE_PATCH_FIELDS = (
    "device_type", "device_ip", "layer", "zone", "status",
    "notes", "config_note",
)
EDGE_PATCH_FIELDS = ("notes", "link_role", "line_style", "is_decorative")

_IPV4_RE = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$")

_LINK_ROLES = ("auto", "physical", "logical", "backup")
_LINE_STYLES = ("straight", "orthogonal")


def _clean_text(value: Any, limit: int = MAX_NODE_NAME_LEN) -> str:
    return str(value or "").strip()[:limit]


def _as_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number


def _normalize_node_spec(raw: dict[str, Any]) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "name": _clean_text(raw.get("name")),
        "device_type": _clean_text(raw.get("device_type"), 64) or None,
        "device_ip": _clean_text(raw.get("device_ip"), 64) or None,
        "layer": _as_int(raw.get("layer")) if raw.get("layer") is not None else None,
        "zone": _clean_text(raw.get("zone"), 128) or None,
        "status": _clean_text(raw.get("status"), 32) or None,
        "notes": _clean_text(raw.get("notes"), 512) or None,
        "config_note": _clean_text(raw.get("config_note"), 2000) or None,
    }
    return spec


def _normalize_edge_spec(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": _clean_text(raw.get("source")),
        "target": _clean_text(raw.get("target")),
        "notes": _clean_text(raw.get("notes"), 512) or None,
        "link_role": _clean_text(raw.get("link_role"), 16) or "auto",
        "line_style": _clean_text(raw.get("line_style"), 16) or "straight",
        "is_decorative": bool(raw.get("is_decorative", True)),
    }


def normalize_patch(parsed: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[str]]:
    """把模型返回的补丁规范化，返回 (操作列表, 丢弃原因列表)。

    只接受白名单操作与字段；不合规的操作直接丢弃并记录原因，
    避免模型输出直接污染正式拓扑。

    注意：模型只做分析、不打算改图时，可能省略 operations 字段
    或返回非数组值——这属于正常情况，不应算作「不安全输出」，
    因此返回空操作且不记录丢弃原因。
    """
    dropped: list[str] = []
    if not isinstance(parsed, dict):
        return [], []

    raw_ops: Any = None
    for key in ("operations", "ops", "actions", "changes", "patches"):
        candidate = parsed.get(key)
        if candidate is not None:
            raw_ops = candidate
            break
    # 单个操作对象容错包装为数组
    if isinstance(raw_ops, dict):
        raw_ops = [raw_ops]
    if not isinstance(raw_ops, list):
        return [], []

    operations: list[dict[str, Any]] = []
    for index, item in enumerate(raw_ops[:MAX_PATCH_OPS]):
        if not isinstance(item, dict):
            dropped.append(f"第 {index + 1} 个操作不是对象")
            continue
        op = _clean_text(item.get("op") or item.get("action"), 32)
        if op not in _VALID_OPS:
            dropped.append(f"不支持的操作类型：{op or '空'}")
            continue

        if op == OP_ADD_NODE:
            spec = _normalize_node_spec(item)
            if not spec["name"]:
                dropped.append("add_node 缺少节点名称")
                continue
            operations.append({"op": op, **spec})
        elif op == OP_UPDATE_NODE:
            spec = _normalize_node_spec(item)
            if not spec["name"]:
                dropped.append("update_node 缺少目标节点名称")
                continue
            # 模型可能把待改字段放在 fields 内，也可能平铺在顶层，两种都支持
            raw_fields = item.get("fields")
            merged = dict(item)
            if isinstance(raw_fields, dict):
                merged.update(raw_fields)
            fields = {
                key: value for key, value in _normalize_node_spec(merged).items()
                if key != "name" and key in NODE_PATCH_FIELDS and value is not None
            }
            if not fields:
                dropped.append(f"update_node 未提供可修改字段：{spec['name']}")
                continue
            operations.append({"op": op, "name": spec["name"], "fields": fields})
        elif op == OP_REMOVE_NODE:
            name = _clean_text(item.get("name"))
            if not name:
                dropped.append("remove_node 缺少节点名称")
                continue
            operations.append({"op": op, "name": name})
        elif op == OP_ADD_EDGE:
            spec = _normalize_edge_spec(item)
            if not spec["source"] or not spec["target"]:
                dropped.append("add_edge 缺少起点或终点")
                continue
            if spec["source"] == spec["target"]:
                dropped.append(f"add_edge 不允许自环：{spec['source']}")
                continue
            if spec["link_role"] not in _LINK_ROLES:
                spec["link_role"] = "auto"
            if spec["line_style"] not in _LINE_STYLES:
                spec["line_style"] = "straight"
            operations.append({"op": op, **spec})
        elif op == OP_UPDATE_EDGE:
            spec = _normalize_edge_spec(item)
            if not spec["source"] or not spec["target"]:
                dropped.append("update_edge 缺少起点或终点")
                continue
            raw_fields = item.get("fields")
            merged = dict(item)
            if isinstance(raw_fields, dict):
                merged.update(raw_fields)
            fields = {
                key: value for key, value in _normalize_edge_spec(merged).items()
                if key in EDGE_PATCH_FIELDS and value is not None
            }
            if not fields:
                dropped.append(f"update_edge 未提供可修改字段：{spec['source']} → {spec['target']}")
                continue
            operations.append({"op": op, "source": spec["source"], "target": spec["target"], "fields": fields})
        elif op == OP_REMOVE_EDGE:
            source = _clean_text(item.get("source"))
            target = _clean_text(item.get("target"))
            if not source or not target:
                dropped.append("remove_edge 缺少起点或终点")
                continue
            operations.append({"op": op, "source": source, "target": target})
        elif op == OP_SET_CONFIG:
            name = _clean_text(item.get("name"))
            config = _clean_text(item.get("config_note") or item.get("config"), 2000)
            if not name:
                dropped.append("set_config 缺少节点名称")
                continue
            if not config:
                dropped.append(f"set_config 未提供配置内容：{name}")
                continue
            operations.append({"op": op, "name": name, "config_note": config})

    if len(raw_ops) > MAX_PATCH_OPS:
        dropped.append(f"操作数量超过上限 {MAX_PATCH_OPS}，已截断")
    return operations, dropped


def validate_patch(
    operations: list[dict[str, Any]],
    node_names: set[str],
    edge_pairs: set[tuple[str, str]],
) -> tuple[list[str], list[str]]:
    """校验补丁在当前拓扑上是否可执行。

    node_names: 当前存在的节点名集合；edge_pairs: 当前存在的无向边对集合。
    返回 (错误列表, 警告列表)；存在错误时不允许应用。
    """
    errors: list[str] = []
    warnings: list[str] = []
    created_nodes = set(node_names)
    removed_nodes: set[str] = set()
    created_pairs = set(edge_pairs)

    for operation in operations:
        op = operation["op"]
        if op == OP_ADD_NODE:
            name = operation["name"]
            if name in created_nodes and name not in removed_nodes:
                errors.append(f"新增节点「{name}」与现有节点重名")
            created_nodes.add(name)
            device_type = operation.get("device_type")
            if device_type and device_type not in _KNOWN_TYPES:
                warnings.append(f"节点「{name}」的设备类型 {device_type} 不在标准类型目录中")
            ip = operation.get("device_ip")
            if ip and not _IPV4_RE.match(ip):
                errors.append(f"节点「{name}」的 IP 地址格式非法：{ip}")
        elif op == OP_UPDATE_NODE:
            name = operation["name"]
            if name not in node_names and name not in created_nodes:
                errors.append(f"要修改的节点「{name}」不存在")
            elif name in removed_nodes:
                errors.append(f"要修改的节点「{name}」已被本轮删除")
        elif op == OP_REMOVE_NODE:
            name = operation["name"]
            if name not in node_names:
                errors.append(f"要删除的节点「{name}」不存在")
            removed_nodes.add(name)
        elif op == OP_ADD_EDGE:
            source, target = operation["source"], operation["target"]
            for endpoint in (source, target):
                if endpoint not in created_nodes:
                    errors.append(f"连线 {source} → {target} 引用了不存在的节点「{endpoint}」")
            pair = (source, target)
            reverse = (target, source)
            if pair in created_pairs or reverse in created_pairs:
                errors.append(f"连线 {source} → {target} 与现有连线重复")
            created_pairs.add(pair)
        elif op == OP_UPDATE_EDGE:
            source, target = operation["source"], operation["target"]
            pair = (source, target)
            reverse = (target, source)
            if pair not in edge_pairs and reverse not in edge_pairs:
                errors.append(f"要修改的连线 {source} → {target} 不存在")
        elif op == OP_REMOVE_EDGE:
            source, target = operation["source"], operation["target"]
            pair = (source, target)
            reverse = (target, source)
            if pair not in edge_pairs and reverse not in edge_pairs:
                errors.append(f"要删除的连线 {source} → {target} 不存在")
        elif op == OP_SET_CONFIG:
            name = operation["name"]
            if name not in created_nodes:
                errors.append(f"要补充配置的节点「{name}」不存在")

    if any(op == OP_REMOVE_NODE for op in operations):
        warnings.append("补丁包含删除设备的操作，请确认不会破坏既有业务链路")
    return errors, warnings


def describe_operations(operations: list[dict[str, Any]]) -> list[str]:
    """把补丁操作转成中文摘要，供前端预览与审计日志使用。"""
    labels = {
        OP_ADD_NODE: "新增节点",
        OP_UPDATE_NODE: "修改节点",
        OP_REMOVE_NODE: "删除节点",
        OP_ADD_EDGE: "新增连线",
        OP_UPDATE_EDGE: "修改连线",
        OP_REMOVE_EDGE: "删除连线",
        OP_SET_CONFIG: "补充配置说明",
    }
    result: list[str] = []
    for operation in operations:
        op = operation["op"]
        label = labels.get(op, op)
        if op in (OP_ADD_NODE, OP_UPDATE_NODE, OP_REMOVE_NODE, OP_SET_CONFIG):
            result.append(f"{label}：{operation['name']}")
        else:
            result.append(f"{label}：{operation['source']} → {operation['target']}")
    return result


def patch_to_json(operations: list[dict[str, Any]]) -> str:
    return json.dumps(operations, ensure_ascii=False)
