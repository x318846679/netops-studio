"""AI 助手服务：本地配置、只读上下文组装与 OpenAI 兼容模型调用。"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import PROJECT_ROOT, settings
from app.core.errors import AppError
from app.core.logging import logger
from app.models.assets import (
    Device, DeviceInterface, DeviceSession, PowerUnit, Rack,
    RackInstallation, Room, Site,
)
from app.models.auth import User
from app.models.network import (
    CollectionResult, CollectionTask, DeviceConfigBackup, IpAddress, IpPrefix,
    Link, LinkEndpoint, LinkFault, Topology, TopologyEdge, TopologyNode,
    Vlan, Vrf,
)
from app.schemas.ai import AiChatOut, AiConfigOut, AiConfigUpdate, AiModule, AiSuggestionOut
from app.security.credential_vault import CredentialVaultError, decrypt_secret, encrypt_secret
from app.services import ai_platform_tools

_CONFIG_FIELDS = ("enabled", "base_url", "model", "temperature", "max_tokens", "timeout_seconds")
_MODULE_PERMISSION: dict[str, str] = {
    "devices": "device:read",
    "topology": "topology:read",
    "ipam": "ipam:read",
    "links": "link:read",
    "racks": "rack:read",
    "remote": "remote:read",
    "backups": "backup:read",
    "inventory": "inventory:read",
    "tasks": "task:read",
}

_AI_KEY_LOCK = threading.RLock()
# 记录最近一次 call_model 的 finish_reason（线程内），供 call_model_with_retry 判断输出是否被截断
_LAST_FINISH_REASON = threading.local()
_LOCAL_KEY_SOURCE = "local_keyfile"
# Windows 文本模式会把 0x0A 改写为 0x0D0A，密钥写入必须使用二进制模式
_O_BINARY = getattr(os, "O_BINARY", 0)

SYSTEM_PROMPT = """你是 NetOps Studio 网络运维平台的中文 AI 助手。
平台会给你的上下文来自本地数据库，可能包含设备、拓扑、IPAM、链路、机房机柜、远程会话、配置备份、IT 物资库存与 IT 项目任务的只读信息。
你可以直接查询和变更平台本地数据：按系统提示中的【平台数据操作工具】输出工具调用块，平台会真实执行并把结果回传。
你严禁远程操作设备：不能登录 SSH/Telnet，不能下发命令，不能触发远程采集、ARP 探测或配置备份。

要求：
1. 只依据给定上下文和工具结果回答问题；上下文不足时明确说明缺少哪些数据，不得编造。
2. 不输出密码、密钥、API Key、SSH 凭据等敏感信息；平台不会把凭据明文传给你。
3. 只有工具结果显示 success 时才能说已经执行；失败时必须如实说明原因，不得声称完成。
4. 涉及删除设备、释放地址、下架设备等高风险操作时，先说明影响面和回滚方式；用户明确要求时可直接执行，执行后给出核对结果。
5. 回答使用简体中文，结构清晰，尽量给出可执行的下一步。"""

SUGGESTIONS: dict[str, list[tuple[str, str]]] = {
    "general": [
        ("整体健康度", "请根据当前平台数据，概述设备、链路和备份的整体状态，并列出前三项风险。"),
        ("今日巡检清单", "请生成一份适合本平台数据的网络巡检清单，按优先级排序。"),
        ("创建站点", "请新建站点 AI-演示站点，编码 AI-DEMO，描述为 AI 助手创建。"),
        ("查询设备", "请列出当前所有名称包含 AI- 的设备资产。"),
    ],
    "dashboard": [
        ("解释统计", "请解释当前仪表盘统计数据的含义，并指出最值得关注的变化。"),
        ("风险概览", "根据当前平台上下文，列出可能导致业务中断的前三项风险。"),
    ],
    "devices": [
        ("设备健康分析", "请分析当前设备的状态分布、管理 IP 覆盖情况和需要优先处理的设备。"),
        ("巡检建议", "针对这些设备生成一份巡检与配置核对建议。"),
        ("登记设备", "请登记一台名为 AI-接入交换机-01、设备类型 switch、管理 IP 192.0.2.31 的设备。"),
        ("修改状态", "请把名称包含 AI-接入交换机-01 的设备状态改为 online。"),
    ],
    "topology": [
        ("拓扑解读", "请解释当前拓扑的节点分层、连接关系与可能的单点故障。"),
        ("连线建议", "根据拓扑上下文，建议应该补充哪些冗余连线并说明理由。"),
    ],
    "ipam": [
        ("地址使用分析", "请分析当前网段使用率、地址状态分布与潜在冲突风险。"),
        ("地址规划建议", "基于现有 VLAN/VRF/网段，给出后续地址规划建议。"),
    ],
    "links": [
        ("链路风险分析", "请分析当前链路状态、故障记录与冗余覆盖情况。"),
        ("故障排查步骤", "针对当前链路数据给出一套按顺序执行的排查步骤。"),
    ],
    "racks": [
        ("机柜容量分析", "请分析机柜 U 位占用、PDU 供电与上架密度风险。"),
        ("上架建议", "基于当前机柜数据，给出新设备上架位置建议。"),
    ],
    "remote": [
        ("远程连接排查", "请分析当前 SSH 凭据与会话状态，给出连接失败的排查顺序。"),
        ("运维安全建议", "基于当前远程运维数据，给出账号与凭据管理改进建议。"),
    ],
    "backups": [
        ("备份覆盖分析", "请分析当前配置备份覆盖情况、版本链与采集任务失败原因。"),
        ("备份策略建议", "基于当前备份数据给出配置备份策略改进建议。"),
    ],
    "inventory": [
        ("新建物料并入库", "请新建物料：编码 SW-AI-01，名称 24口千兆交换机，单位 台，单价 1200，并采购入库 5 台。"),
        ("库存健康分析", "请分析当前库存的低于最低库存、低于安全库存与超储情况，给出优先补货清单。"),
        ("出入库效率建议", "根据近期出入库流水和借用逾期情况，给出减少重复登记和加快周转的建议。"),
        ("借用催办文案", "请为当前逾期借用生成一段简洁的催还通知，可直接复制到群里。"),
    ],
    "tasks": [
        ("项目进度总结", "请汇总当前 IT 项目任务的进度、阻塞与 SLA 超期情况，生成一段可直接汇报的周报。"),
        ("风险优先级建议", "请结合健康度、关键路径和排期冲突，列出最该先处理的五个任务并说明理由。"),
        ("任务拆解建议", "针对当前任务，请给出可执行的拆解步骤、依赖关系和建议工期。"),
    ],
}

_SECRET_LINE = re.compile(
    r"(?im)^(?P<prefix>.*(?:password|secret|key|token|community)\s*[:=]\s*)(?P<value>.+)$"
)


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _row(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: _jsonable(getattr(row, field, None)) for field in fields}


def _truncate(text: str, limit: int = 24000) -> str:
    return text if len(text) <= limit else text[:limit] + "\n…（上下文已截断）"


_TOOL_BLOCK_RE = re.compile(r"<<<AI_TOOLS>>>\s*(.*?)\s*<<<END_AI_TOOLS>>>", re.DOTALL)
_MAX_TOOL_CALLS = 8


def _parse_tool_calls(answer: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    match = _TOOL_BLOCK_RE.search(answer or "")
    if match is None:
        return None, None
    try:
        payload = json.loads(match.group(1))
    except (TypeError, ValueError) as exc:
        return [], f"工具调用块不是合法 JSON：{exc}"
    if not isinstance(payload, list):
        return [], "工具调用块必须是数组"
    calls: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            return [], "工具调用项必须是对象"
        name = str(item.get("name") or "").strip()
        arguments = item.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        calls.append({"name": name, "arguments": arguments})
    return calls, None


def _run_tool_calls(
    db: Session, user: User, calls: list[dict[str, Any]], allow_write: bool
) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    for call in calls[:_MAX_TOOL_CALLS]:
        try:
            operations.append(ai_platform_tools.execute_tool_call(
                db, user, call["name"], call["arguments"], allow_write
            ))
        except Exception as exc:  # 防御性：执行器内部已捕获绝大多数异常
            operations.append({
                "tool": call["name"], "resource": "-", "action": "error",
                "status": "error", "summary": f"工具执行失败：{type(exc).__name__}",
                "error": str(exc),
            })
    if len(calls) > _MAX_TOOL_CALLS:
        operations.append({
            "tool": "platform_tools", "resource": "-", "action": "limit",
            "status": "error",
            "summary": f"本次工具调用超过 {_MAX_TOOL_CALLS} 个，超出部分已忽略",
            "error": "tool_call_limit",
        })
    return operations


def _redact_config(text: str) -> str:
    return _SECRET_LINE.sub(lambda m: f"{m.group('prefix')}<redacted>", text)


def _config_path() -> Path:
    raw = os.environ.get("NETOPS_AI_CONFIG_PATH") or settings.ai.config_path
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _write_private_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY, 0o600)
    try:
        remaining = memoryview(data)
        while remaining:
            remaining = remaining[os.write(fd, remaining):]
    finally:
        os.close(fd)
    try:
        os.chmod(temp_path, 0o600)
    except OSError:
        pass
    os.replace(temp_path, path)


def _ai_key_path() -> Path:
    raw = os.environ.get("NETOPS_AI_KEY_PATH") or "data/ai_config.key"
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _load_or_create_local_key() -> bytes:
    path = _ai_key_path()
    with _AI_KEY_LOCK:
        if path.exists():
            key = path.read_bytes()
            if len(key) == 32:
                return key
            backup = path.with_name(path.name + ".invalid")
            try:
                os.replace(path, backup)
            except OSError:
                pass
        key = os.urandom(32)
        _write_private_file(path, key)
        return key


def _encrypt_with_local_key(secret: str) -> tuple[str, str, str]:
    key = _load_or_create_local_key()
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("utf-8"), None)
    return (
        base64.b64encode(ciphertext).decode("ascii"),
        base64.b64encode(nonce).decode("ascii"),
        _LOCAL_KEY_SOURCE,
    )


def _decrypt_with_local_key(ciphertext: str, nonce: str) -> str:
    key = _load_or_create_local_key()
    plaintext = AESGCM(key).decrypt(
        base64.b64decode(nonce), base64.b64decode(ciphertext), None
    )
    return plaintext.decode("utf-8")


def _encrypt_api_key(secret: str) -> tuple[str, str, str]:
    # 优先复用平台凭据库；若历史 DPAPI 主密钥不可用，则回退到 AI 专用本地密钥。
    try:
        return encrypt_secret(secret)
    except CredentialVaultError:
        return _encrypt_with_local_key(secret)


def _decrypt_api_key(ciphertext: str, nonce: str, source: str | None) -> str:
    if source == _LOCAL_KEY_SOURCE:
        return _decrypt_with_local_key(ciphertext, nonce)
    return decrypt_secret(ciphertext, nonce, source or "")


def _read_store() -> dict[str, Any]:
    path = _config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _defaults() -> dict[str, Any]:
    return {
        "enabled": settings.ai.enabled,
        "base_url": settings.ai.base_url.rstrip("/"),
        "model": settings.ai.model,
        "temperature": settings.ai.temperature,
        "max_tokens": settings.ai.max_tokens,
        "timeout_seconds": settings.ai.timeout_seconds,
        "api_key_ciphertext": None,
        "api_key_nonce": None,
        "key_source": None,
    }


def get_effective_config() -> dict[str, Any]:
    config = _defaults()
    for key in _CONFIG_FIELDS:
        value = _read_store().get(key)
        if value is not None:
            config[key] = value
    store = _read_store()
    config["api_key_ciphertext"] = store.get("api_key_ciphertext")
    config["api_key_nonce"] = store.get("api_key_nonce")
    config["key_source"] = store.get("key_source")
    return config


def get_public_config() -> AiConfigOut:
    config = get_effective_config()
    env_key = os.environ.get("NETOPS_AI_API_KEY", "").strip()
    has_key = bool(env_key or config["api_key_ciphertext"])
    return AiConfigOut(
        enabled=bool(config["enabled"]),
        base_url=config["base_url"],
        model=config["model"],
        temperature=float(config["temperature"]),
        max_tokens=int(config["max_tokens"]),
        timeout_seconds=int(config["timeout_seconds"]),
        has_api_key=has_key,
        api_key_source="env" if env_key else (config["key_source"] if has_key else None),
    )


def save_config(payload: AiConfigUpdate) -> AiConfigOut:
    store = _read_store()
    changes = payload.model_dump(exclude_unset=True)
    for key in _CONFIG_FIELDS:
        if key in changes:
            store[key] = changes[key]

    if "api_key" in changes:
        api_key = changes["api_key"] or ""
        if api_key:
            try:
                ciphertext, nonce, source = _encrypt_api_key(api_key)
            except (CredentialVaultError, OSError) as exc:
                raise AppError(
                    "AI_KEY_STORAGE_ERROR",
                    "无法加密保存 API Key，请检查 AI 密钥文件目录权限",
                    500,
                ) from exc
            store["api_key_ciphertext"] = ciphertext
            store["api_key_nonce"] = nonce
            store["key_source"] = source
        else:
            store.pop("api_key_ciphertext", None)
            store.pop("api_key_nonce", None)
            store.pop("key_source", None)

    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY, 0o600)
    try:
        os.write(fd, json.dumps(store, ensure_ascii=False, indent=2).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(temp_path, 0o600)
    except OSError:
        pass
    os.replace(temp_path, path)
    return get_public_config()


def get_api_key(config: dict[str, Any] | None = None) -> str | None:
    config = config or get_effective_config()
    env_key = os.environ.get("NETOPS_AI_API_KEY", "").strip()
    if env_key:
        return env_key
    if not config["api_key_ciphertext"] or not config["api_key_nonce"]:
        return None
    try:
        return _decrypt_api_key(
            config["api_key_ciphertext"], config["api_key_nonce"], config.get("key_source")
        )
    except (CredentialVaultError, OSError, ValueError) as exc:
        raise AppError("AI_KEY_ERROR", "AI API Key 解密失败，请重新保存 API Key", 500) from exc


def suggestions(module: AiModule) -> list[AiSuggestionOut]:
    items = SUGGESTIONS.get(module, SUGGESTIONS["general"])
    return [AiSuggestionOut(module=module, label=label, question=question) for label, question in items]


def _allowed(user: User, permission: str) -> bool:
    perms = user.permissions
    module = permission.split(":", 1)[0]
    return (
        user.is_superuser
        or "*" in perms
        or "*:read" in perms
        or f"{module}:*" in perms
        or permission in perms
    )


def _count(db: Session, model: Any, *conditions: Any) -> int:
    stmt = select(func.count()).select_from(model)
    for condition in conditions:
        stmt = stmt.where(condition)
    return int(db.scalar(stmt) or 0)


def _context_dashboard(db: Session, user: User, context_id: int | None = None) -> tuple[dict[str, Any], str]:
    context: dict[str, Any] = {"概览": {}}
    if _allowed(user, "device:read"):
        context["概览"]["设备"] = {
            "总数": _count(db, Device),
            "在线": _count(db, Device, Device.status == "online"),
            "离线": _count(db, Device, Device.status == "offline"),
        }
    if _allowed(user, "link:read"):
        context["概览"]["链路"] = {
            "总数": _count(db, Link),
            "中断": _count(db, Link, Link.status == "down"),
        }
    if _allowed(user, "topology:read"):
        context["概览"]["拓扑数"] = _count(db, Topology)
    if _allowed(user, "backup:read"):
        context["概览"]["配置备份数"] = _count(db, DeviceConfigBackup)
    return context, "仪表盘统计快照"


def _context_devices(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "device:read"):
        return {}, "当前账号无设备读取权限，未注入设备上下文"
    stmt = select(Device)
    if context_id is not None:
        stmt = stmt.where(Device.id == context_id)
    devices = db.scalars(stmt.limit(50)).all()
    fields = ("id", "name", "device_type", "management_ip", "vendor", "status",
              "site_id", "room_id", "rack_id", "location", "notes")
    items = [_row(device, fields) for device in devices]
    if context_id is not None:
        interfaces = db.scalars(
            select(DeviceInterface).where(DeviceInterface.device_id == context_id).limit(100)
        ).all()
        for item in items:
            item["interfaces"] = [
                _row(i, ("id", "name", "interface_type", "speed", "ip_address", "status", "description"))
                for i in interfaces
            ]
    return {"devices": items}, f"设备 {len(items)} 台"


def _context_topology(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "topology:read"):
        return {}, "当前账号无拓扑读取权限，未注入拓扑上下文"
    topologies = db.scalars(select(Topology).limit(50)).all()
    context: dict[str, Any] = {
        "topologies": [_row(t, ("id", "name", "category", "description", "site_id", "current_version")) for t in topologies]
    }
    if context_id is not None:
        nodes = db.scalars(select(TopologyNode).where(TopologyNode.topology_id == context_id).limit(200)).all()
        edges = db.scalars(select(TopologyEdge).where(TopologyEdge.topology_id == context_id).limit(300)).all()
        context["nodes"] = [
            _row(n, ("id", "name", "device_id", "device_ip", "status", "is_group", "layer", "zone", "notes"))
            for n in nodes
        ]
        context["edges"] = [
            _row(e, ("id", "source_node_id", "target_node_id", "link_id", "is_decorative", "notes"))
            for e in edges
        ]
        summary = f"拓扑 {len(topologies)} 张，当前拓扑节点 {len(nodes)} 个、连线 {len(edges)} 条"
    else:
        summary = f"拓扑 {len(topologies)} 张"
    return context, summary


def _context_ipam(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "ipam:read"):
        return {}, "当前账号无 IPAM 读取权限，未注入 IPAM 上下文"
    vrfs = db.scalars(select(Vrf).limit(50)).all()
    vlans = db.scalars(select(Vlan).limit(50)).all()
    prefixes_stmt = select(IpPrefix)
    if context_id is not None:
        prefixes_stmt = prefixes_stmt.where(IpPrefix.id == context_id)
    prefixes = db.scalars(prefixes_stmt.limit(50)).all()
    address_stmt = select(IpAddress)
    prefix_ids = [p.id for p in prefixes]
    if context_id is not None:
        address_stmt = address_stmt.where(IpAddress.prefix_id == context_id)
    elif prefix_ids:
        address_stmt = address_stmt.where(IpAddress.prefix_id.in_(prefix_ids))
    addresses = db.scalars(address_stmt.limit(100)).all()
    return {
        "vrfs": [_row(v, ("id", "name", "rd", "description")) for v in vrfs],
        "vlans": [_row(v, ("id", "site_id", "vlan_id", "name", "description")) for v in vlans],
        "prefixes": [_row(p, ("id", "site_id", "cidr", "version", "gateway", "vlan_id", "vrf_id", "description")) for p in prefixes],
        "addresses": [_row(a, ("id", "prefix_id", "address", "status", "device_id", "purpose", "notes", "conflict_with")) for a in addresses],
    }, f"VRF {len(vrfs)}、VLAN {len(vlans)}、网段 {len(prefixes)}、地址记录 {len(addresses)}"


def _context_links(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "link:read"):
        return {}, "当前账号无链路读取权限，未注入链路上下文"
    stmt = select(Link)
    if context_id is not None:
        stmt = stmt.where(Link.id == context_id)
    links = db.scalars(stmt.limit(50)).all()
    link_ids = [link.id for link in links]
    endpoints = db.scalars(select(LinkEndpoint).where(LinkEndpoint.link_id.in_(link_ids))).all() if link_ids else []
    faults = db.scalars(
        select(LinkFault).where(
            LinkFault.link_id.in_(link_ids), LinkFault.resolved_at.is_(None)
        )
    ).all() if link_ids else []
    return {
        "links": [_row(l, ("id", "name", "link_type", "bandwidth", "media", "provider", "status", "notes", "redundant_link_id")) for l in links],
        "endpoints": [_row(e, ("id", "link_id", "device_id", "role", "notes")) for e in endpoints],
        "active_faults": [_row(f, ("id", "link_id", "severity", "description", "started_at")) for f in faults],
    }, f"链路 {len(links)}，未解决故障 {len(faults)}"


def _context_racks(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "rack:read"):
        return {}, "当前账号无机柜读取权限，未注入机柜上下文"
    sites = db.scalars(select(Site).limit(50)).all()
    rooms = db.scalars(select(Room).limit(50)).all()
    stmt = select(Rack)
    if context_id is not None:
        stmt = stmt.where(Rack.id == context_id)
    racks = db.scalars(stmt.limit(50)).all()
    rack_ids = [rack.id for rack in racks]
    installations = db.scalars(
        select(RackInstallation).where(RackInstallation.rack_id.in_(rack_ids))
    ).all() if rack_ids else []
    power_units = db.scalars(
        select(PowerUnit).where(PowerUnit.rack_id.in_(rack_ids))
    ).all() if rack_ids else []
    return {
        "sites": [_row(s, ("id", "name", "code", "description")) for s in sites],
        "rooms": [_row(r, ("id", "site_id", "name", "code", "description")) for r in rooms],
        "racks": [_row(r, ("id", "room_id", "name", "code", "total_u", "max_weight_kg", "notes")) for r in racks],
        "installations": [_row(i, ("id", "rack_id", "device_id", "start_u", "height_u", "face", "power_feed")) for i in installations],
        "power_units": [_row(p, ("id", "rack_id", "name", "feed", "position_u", "rated_watts")) for p in power_units],
    }, f"站点 {len(sites)}、机房 {len(rooms)}、机柜 {len(racks)}、上架记录 {len(installations)}"


def _context_remote(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "remote:read"):
        return {}, "当前账号无远程运维读取权限，未注入远程运维上下文"
    from app.models.assets import DeviceCredential

    stmt = select(DeviceCredential)
    if context_id is not None:
        stmt = stmt.where(DeviceCredential.device_id == context_id)
    credentials = db.scalars(stmt.limit(50)).all()
    sessions = db.scalars(select(DeviceSession).limit(50)).all()
    return {
        "credentials": [
            _row(c, ("id", "device_id", "name", "username", "auth_type", "port", "enabled", "priority"))
            for c in credentials
        ],
        "sessions": [
            _row(s, ("id", "device_id", "protocol", "status", "remote_addr", "connected_at", "disconnected_at"))
            for s in sessions
        ],
    }, f"SSH 凭据 {len(credentials)} 条（不含密钥）、会话 {len(sessions)} 条"


def _context_backups(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "backup:read"):
        return {}, "当前账号无配置备份读取权限，未注入备份上下文"
    stmt = select(DeviceConfigBackup)
    if context_id is not None:
        stmt = stmt.where(DeviceConfigBackup.id == context_id)
    backups = db.scalars(stmt.limit(50)).all()
    fields = ("id", "device_id", "version", "config_hash", "collected_at", "source", "notes")
    items = [_row(backup, fields) for backup in backups]
    if context_id is not None:
        for backup, item in zip(backups, items):
            item["config_preview"] = _redact_config(backup.config_text)[:6000]
    tasks = db.scalars(select(CollectionTask).limit(50)).all()
    results = db.scalars(select(CollectionResult).limit(50)).all()
    return {
        "backups": items,
        "collection_tasks": [_row(t, ("id", "name", "task_type", "device_id", "status", "started_at", "finished_at", "error")) for t in tasks],
        "collection_results": [_row(r, ("id", "task_id", "device_id", "result_type", "summary")) for r in results],
    }, f"备份 {len(items)} 份、采集任务 {len(tasks)}、采集结果 {len(results)}"


def _context_inventory(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "inventory:read"):
        return {}, "当前账号无 IT 物资读取权限，未注入库存上下文"
    from app.services import inventory_service

    rows = inventory_service.stock_rows(db)
    if context_id is not None:
        rows = [row for row in rows if row.material_id == context_id]
    stock = [row.model_dump() for row in rows[:50]]
    movements = inventory_service.list_movements(db, material_id=context_id)
    loans = inventory_service.list_loans(db, material_id=context_id)
    movement_fields = (
        "id", "doc_no", "movement_type", "direction", "material_id", "quantity",
        "unit_price", "handler", "receiver", "department", "occurred_at", "remark",
    )
    loan_fields = (
        "id", "loan_no", "material_id", "borrower", "department", "quantity",
        "due_at", "status", "loaned_at", "returned_at",
    )
    return {
        "summary": inventory_service.inventory_summary(db).model_dump(),
        "stock": stock,
        "recent_movements": [_row(row, movement_fields) for row in movements[:20]],
        "loans": [_row(row, loan_fields) for row in loans[:20]],
    }, f"库存 {len(stock)} 种物料、近期流水 {len(movements[:20])} 条、借用 {len(loans[:20])} 条"


def _context_tasks(db: Session, user: User, context_id: int | None) -> tuple[dict[str, Any], str]:
    if not _allowed(user, "task:read"):
        return {}, "当前账号无 IT 项目任务读取权限，未注入任务上下文"
    from app.models.tasks import WorkTask
    from app.services import task_service

    if context_id is not None:
        task = db.get(WorkTask, context_id)
        if task is None:
            return {}, f"任务 {context_id} 不存在，未注入单任务上下文"
        tasks = [task_service.build_detail(db, task).model_dump()]
    else:
        tasks = [
            task_service.to_out(db, task).model_dump()
            for task in task_service.list_tasks(db)[:50]
        ]
    return {
        "statistics": task_service.statistics(db).model_dump(),
        "tasks": tasks,
        "schedule_health": task_service.schedule_health_list(db)[:20],
        "schedule_conflicts": task_service.all_schedule_conflicts(db)[:20],
    }, f"任务 {len(tasks)} 条，含统计、排期健康度与冲突摘要"


_CONTEXT_BUILDERS = {
    "dashboard": _context_dashboard,
    "devices": _context_devices,
    "topology": _context_topology,
    "ipam": _context_ipam,
    "links": _context_links,
    "racks": _context_racks,
    "remote": _context_remote,
    "backups": _context_backups,
    "inventory": _context_inventory,
    "tasks": _context_tasks,
}


def build_context(
    db: Session, user: User, module: AiModule, context_id: int | None = None
) -> tuple[dict[str, Any], str]:
    if module == "general":
        return _context_dashboard(db, user)
    builder = _CONTEXT_BUILDERS.get(module)
    if builder is None:
        return {}, "未知模块，未注入上下文"
    if module in {
        "dashboard", "devices", "topology", "ipam", "links", "racks",
        "remote", "backups", "inventory", "tasks",
    }:
        return builder(db, user, context_id)
    return builder(db, user)


def call_model(
    config: dict[str, Any], api_key: str, messages: list[dict[str, str]]
) -> tuple[str, dict[str, Any] | None]:
    """调用 OpenAI 兼容的 /chat/completions；独立函数便于测试替换。"""
    url = f"{config['base_url'].rstrip('/')}/chat/completions"
    payload = {
        "model": config["model"],
        "messages": messages,
        "temperature": float(config["temperature"]),
        "max_tokens": int(config["max_tokens"]),
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=int(config["timeout_seconds"])) as client:
            response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as exc:
        try:
            body = exc.response.json()
            provider_message = body.get("error", {}).get("message") or body.get("message") or ""
        except ValueError:
            provider_message = exc.response.text[:300]
        suffix = f"：{provider_message}" if provider_message else ""
        raise AppError(
            "AI_PROVIDER_ERROR",
            f"大模型服务返回 HTTP {exc.response.status_code}{suffix}",
            502,
        ) from exc
    except httpx.RequestError as exc:
        raise AppError("AI_PROVIDER_ERROR", f"无法连接大模型服务：{exc}", 502) from exc
    except ValueError as exc:
        raise AppError("AI_PROVIDER_ERROR", "大模型服务返回了无效 JSON", 502) from exc

    try:
        choice = data["choices"][0]
        message = choice["message"]
        answer = str(message.get("content") or "").strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise AppError("AI_PROVIDER_ERROR", "大模型服务响应缺少 choices[0].message.content", 502) from exc
    finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None
    _LAST_FINISH_REASON.value = finish_reason
    if not answer:
        # 推理型模型会先输出 reasoning_content；若 max_tokens 不足会在推理阶段耗尽，
        # 这时 content 为空且 finish_reason=length，必须给出可操作提示而非笼统空回答。
        if message.get("reasoning_content") or finish_reason == "length":
            raise AppError(
                "AI_PROVIDER_ERROR",
                "大模型推理已耗尽输出额度，尚未生成正文；请在设置中调大 max_tokens 后重试",
                502,
            )
        raise AppError("AI_PROVIDER_ERROR", "大模型服务返回了空回答", 502)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
    return answer, usage


def call_model_with_retry(
    config: dict[str, Any],
    api_key: str,
    messages: list[dict[str, str]],
    *,
    min_tokens: int = 4096,
    max_attempts: int = 4,
    token_ceiling: int = 32768,
) -> tuple[str, dict[str, Any] | None]:
    """调用大模型；输出耗尽或被长度截断时自动提升 max_tokens 重试。

    两种场景都会按 2 倍额度重试，免去用户手工修改设置：
    1. 推理型模型先输出思维链，正文为空且 finish_reason=length；
    2. 正文非空但 finish_reason=length（例如整图重绘 JSON 超过 max_tokens 被截断），
       重试拿到完整 JSON，避免把半截输出返回给上层。
    """
    tokens = max(int(config.get("max_tokens") or 0), min_tokens)
    last_error: Exception | None = None
    truncated_result: tuple[str, dict[str, Any] | None] | None = None
    for attempt in range(max_attempts):
        call_config = dict(config)
        call_config["max_tokens"] = min(tokens, token_ceiling)
        _LAST_FINISH_REASON.value = None
        try:
            answer, usage = call_model(call_config, api_key, messages)
            finish_reason = getattr(_LAST_FINISH_REASON, "value", None)
            if finish_reason == "length":
                truncated_result = (answer, usage)
                if call_config["max_tokens"] >= token_ceiling or attempt >= max_attempts - 1:
                    logger.warning(
                        "大模型输出在 max_tokens=%d 下仍被截断，返回截断结果",
                        call_config["max_tokens"],
                    )
                    return answer, usage
                tokens = min(tokens * 2, token_ceiling)
                logger.info(
                    "大模型输出被长度截断（max_tokens=%d），提升至 %d 后重试（第 %d 次）",
                    call_config["max_tokens"], tokens, attempt + 1,
                )
                continue
            return answer, usage
        except AppError as exc:
            last_error = exc
            # 仅对「推理耗尽额度」类错误升额重试，其余错误直接抛出
            if exc.code != "AI_PROVIDER_ERROR" or "输出额度" not in exc.message:
                raise
            if call_config["max_tokens"] >= token_ceiling or attempt >= max_attempts - 1:
                if truncated_result is not None:
                    return truncated_result
                raise
            tokens = min(tokens * 2, token_ceiling)
            logger.info(
                "大模型推理耗尽输出额度，提升 max_tokens 至 %d 后重试（第 %d 次）",
                tokens, attempt + 1,
            )
    if truncated_result is not None:
        return truncated_result
    if last_error is not None:
        raise last_error
    raise AppError("AI_PROVIDER_ERROR", "大模型服务调用失败", 502)


def _parse_json_object(answer: str) -> dict[str, Any] | None:
    """容忍 Markdown 代码围栏与前后解释文字，只取第一个完整 JSON 对象。"""
    text = (answer or "").strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        whole = json.loads(text)
        if isinstance(whole, dict):
            return whole
    except ValueError:
        pass
    start = text.find("{")
    while start >= 0:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    snippet = text[start:index + 1]
                    try:
                        data = json.loads(snippet)
                        if isinstance(data, dict):
                            return data
                    except ValueError:
                        pass
                    break
        start = text.find("{", start + 1)
    return None


def structured_assist(
    name: str,
    system_prompt: str,
    context: dict[str, Any],
    fallback: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """结构化 AI 辅助：未启用、无 Key、超时或非法 JSON 都静默降级为规则结果。"""
    try:
        config = get_effective_config()
        if not config.get("enabled"):
            return fallback, "rule"
        api_key = get_api_key(config)
        if not api_key:
            return fallback, "rule"
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _truncate(json.dumps(context, ensure_ascii=False, default=str))},
        ]
        answer, _ = call_model(config, api_key, messages)
        data = _parse_json_object(answer)
        if data:
            return data, "ai"
    except Exception as exc:
        logger.warning("%s 的 AI 结构化辅助失败，改用规则结果：%s", name, exc)
    return fallback, "rule"


def ask(
    db: Session,
    user: User,
    question: str,
    module: AiModule,
    context_id: int | None = None,
    allow_write: bool = True,
) -> AiChatOut:
    # 批量物资清单不交给模型逐条生成：70 行会超过 8 次工具调用与
    # max_tokens 限制，模型容易返回空 content。直接走本地规则批量通道。
    from app.services import inventory_service

    if module == "inventory" and inventory_service.is_bulk_manifest_text(question):
        summary = "批量物资清单（本地规则解析，未调用模型）"
        if not allow_write:
            message = "本次会话已关闭 AI 直接修改数据，批量清单未登记。请开启开关后重试。"
            operations = [{
                "tool": "inventory_bulk_inbound", "resource": "inventory",
                "action": "bulk_inbound", "status": "error",
                "summary": message, "error": "write_disabled",
            }]
        elif not _allowed(user, "ai:write") or not _allowed(user, "inventory:write"):
            message = "当前账号缺少 ai:write 或 inventory:write 权限，批量清单未登记。"
            operations = [{
                "tool": "inventory_bulk_inbound", "resource": "inventory",
                "action": "bulk_inbound", "status": "error",
                "summary": message, "error": "permission_denied",
            }]
        else:
            result = inventory_service.bulk_inbound_text(db, question)
            from app.audit.service import log_action

            log_action(
                db, "inventory.ai.bulk_inbound", user_id=user.id, username=user.username,
                target_type="inventory",
                after={
                    "rows": result["rows"],
                    "materials_created": result["materials_created"],
                    "movements_created": result["movements_created"],
                },
                commit=False,
            )
            db.commit()
            message = str(result["message"])
            operations = [{
                "tool": "inventory_bulk_inbound", "resource": "inventory",
                "action": "bulk_inbound", "status": "success",
                "summary": message,
            }]
        return AiChatOut(
            answer=message,
            module=module,
            model="rule-bulk",
            context_summary=summary,
            operations=operations,
        )

    config = get_effective_config()
    if not config["enabled"]:
        raise AppError("AI_DISABLED", "AI 助手未启用，请在「AI 助手」页面启用并保存配置", 400)
    api_key = get_api_key(config)
    if not api_key:
        raise AppError(
            "AI_NO_API_KEY",
            "尚未配置大模型 API Key，请在「AI 助手」页面填写并保存，或设置环境变量 NETOPS_AI_API_KEY",
            400,
        )

    context, context_summary = build_context(db, user, module, context_id)
    context_text = _truncate(json.dumps(context, ensure_ascii=False, default=str))
    system_prompt = SYSTEM_PROMPT + "\n\n" + ai_platform_tools.prompt_text(user, allow_write)
    question_text = (
        f"当前模块：{module}\n"
        f"本轮是否允许 AI 直接修改平台数据：{'是' if allow_write else '否'}\n"
        f"上下文摘要：{context_summary}\n"
        f"用户问题：{question}\n\n"
        f"平台上下文（JSON）：\n{context_text}"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": question_text},
    ]
    answer, usage = call_model(config, api_key, messages)

    calls, parse_error = _parse_tool_calls(answer)
    operations: list[dict[str, Any]] = []
    if parse_error is not None:
        operations.append({
            "tool": "platform_tools", "resource": "-", "action": "parse",
            "status": "error", "summary": parse_error, "error": "invalid_tool_block",
        })
    elif calls is not None:
        operations = _run_tool_calls(db, user, calls, allow_write)

    if calls is not None or parse_error is not None:
        result_text = _truncate(json.dumps(operations, ensure_ascii=False, default=str), 12000)
        messages.append({"role": "assistant", "content": answer})
        messages.append({
            "role": "user",
            "content": (
                "平台已执行工具调用，结果如下：\n"
                f"{result_text}\n\n"
                "请根据工具结果给出中文总结：明确哪些操作成功、哪些失败及原因；"
                "不要声称执行了结果中未列出的操作。"
            ),
        })
        final_answer, final_usage = call_model(config, api_key, messages)
        answer = final_answer
        if final_usage:
            usage = final_usage

    return AiChatOut(
        answer=answer,
        module=module,
        model=config["model"],
        context_summary=context_summary,
        usage=usage,
        operations=operations,
    )


# ---------- 拓扑分析辅助解读 ----------

_ANALYSIS_SYSTEM_PROMPT = """你是 NetOps Studio 的网络拓扑分析助手。

平台已经用**规则解析**从设备采集配置中推断出了线路关系与 IP 划分草稿。
你的任务是**解释这些推断**，帮助运维人员判断是否应当采纳。

严格遵守：
1. 只依据给出的草稿数据说话，不要编造草稿中不存在的设备、链路或网段。
2. 不要输出 JSON、Markdown 表格或代码块，只用简体中文自然段说明。
3. 可以指出草稿中证据薄弱、可能存在误判的项，并说明理由。
4. 不要声称已经执行了任何写入操作——采纳与否由人工决定。
5. 控制在 400 字以内，重点突出。"""


def explain_topology_analysis(
    db: Session, user: User, analysis: dict[str, Any]
) -> str | None:
    """让 AI 用自然语言解读拓扑分析草稿。

    AI 在此**只做解释**：不新增、不修改任何拓扑或 IPAM 数据，也不参与判断
    哪些条目该被采纳。任何异常都被吞掉，调用方据此保证规则结果不受影响。
    """
    if not _allowed(user, "topology:read"):
        return None
    config = get_effective_config()
    if not config["enabled"]:
        return None
    api_key = get_api_key(config)
    if not api_key:
        return None

    links = analysis.get("links") or []
    prefixes = analysis.get("prefixes") or []
    devices = analysis.get("analyzed_devices") or []
    if not links and not prefixes:
        return None

    link_lines = []
    for item in links:
        link_lines.append(
            f"- {item.get('source_device_name')}（{item.get('source_interface') or '?'}）"
            f" → {item.get('target_device_name') or '未知对端'}"
            f"（{item.get('target_interface') or '?'}）"
            f"，置信度 {item.get('confidence')}，依据：{item.get('evidence')}"
        )
    prefix_lines = [
        f"- {item.get('cidr')}，来源 {item.get('source')}，依据：{item.get('evidence')}"
        for item in prefixes
    ]
    device_lines = [
        f"- {d.get('device_name')}（{d.get('management_ip')}）："
        f"{d.get('ip_interface_count')} 个带 IP 接口、"
        f"{d.get('static_route_count')} 条静态路由、"
        f"{d.get('address_set_count')} 个地址集合"
        for d in devices
    ]

    prompt = (
        "以下是平台规则解析得到的拓扑分析草稿：\n\n"
        f"参与分析的设备：\n{chr(10).join(device_lines) or '（无）'}\n\n"
        f"推断出的线路关系：\n{chr(10).join(link_lines) or '（无）'}\n\n"
        f"推断出的 IP 网段：\n{chr(10).join(prefix_lines) or '（无）'}\n\n"
        "请解读这些推断：说明整体网络结构，指出证据薄弱或可能误判的条目，"
        "并给出采纳前建议人工核对的重点。"
    )
    messages = [
        {"role": "system", "content": _ANALYSIS_SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    try:
        answer, _usage = call_model(config, api_key, messages)
    except Exception:
        return None
    return answer
