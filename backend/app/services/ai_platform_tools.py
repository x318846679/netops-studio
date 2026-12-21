"""AI 平台数据操作工具：白名单资源 + 受控 CRUD。

严格边界：
- 只操作本模块 REGISTRY 中登记的本地 ORM 数据；
- 不提供任何 SSH/Telnet、远程命令、远程采集、ARP 探测等能力；
- 凭据、会话、审计、用户权限、配置备份正文等高敏感资源全部禁止；
- 每次写操作都沿用当前账号的模块写权限，并单独要求 ``ai:write``；
- 所有操作写入审计日志。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, JSON, String, select
from sqlalchemy.orm import Session

from app.audit.service import log_action
from app.models.assets import (
    Device, DeviceInterface, DeviceModel, IconRegistry, PowerConnection,
    PowerUnit, Rack, RackInstallation, RackUnit, Room, Site,
)
from app.models.auth import User
from app.models.inventory import Material, MaterialCategory, StorageLocation, Warehouse
from app.models.network import (
    IpAddress, IpPrefix, Link, LinkEndpoint, LinkFault, Topology, TopologyEdge,
    TopologyNode, Vlan, Vrf,
)
from app.models.tasks import WorkTask

WRITE_TOOLS = {
    "platform_create", "platform_update", "platform_delete", "inventory_quick_inbound",
}
MAX_ROWS = 100

# 这些资源即便模型存在，也不允许 AI 工具触碰；键为资源标识，值为拒绝原因。
FORBIDDEN_RESOURCES: dict[str, str] = {
    "device_credential": "远程登录凭据（含密钥）",
    "device_session": "远程会话",
    "arp_probe_config": "远程设备 ARP 探测配置",
    "arp_probe_record": "远程设备 ARP 探测记录",
    "collection_task": "远程采集任务",
    "collection_result": "远程采集结果",
    "device_config_backup": "设备配置备份正文",
    "site_backup_config": "备份目标配置",
    "backup_record": "备份执行记录",
    "network_tool_task": "主动网络探测任务",
    "user": "账号管理",
    "role": "角色管理",
    "permission": "权限定义",
    "audit_log": "审计日志",
    "topology_version": "拓扑版本快照",
}


@dataclass(frozen=True)
class ResourceSpec:
    key: str
    label: str
    model: Any
    module: str
    fields: tuple[str, ...]
    required: tuple[str, ...] = ()


REGISTRY: dict[str, ResourceSpec] = {}


def _register(spec: ResourceSpec) -> None:
    if spec.key in REGISTRY or spec.key in FORBIDDEN_RESOURCES:
        raise ValueError(f"AI 资源标识重复或已被禁止：{spec.key}")
    REGISTRY[spec.key] = spec


# ---- 资产、机房与机柜 ----
_register(ResourceSpec("site", "站点", Site, "rack", ("name", "code", "description"), ("name",)))
_register(ResourceSpec("room", "机房", Room, "rack", ("site_id", "name", "code", "description"), ("site_id", "name")))
_register(ResourceSpec("rack", "机柜", Rack, "rack",
    ("room_id", "name", "code", "total_u", "width_mm", "depth_mm", "max_weight_kg", "notes"),
    ("room_id", "name")))
_register(ResourceSpec("rack_unit", "机柜 U 位", RackUnit, "rack",
    ("rack_id", "position", "front_occupied", "rear_occupied"), ("rack_id", "position")))
_register(ResourceSpec("rack_installation", "设备上架记录", RackInstallation, "rack",
    ("device_id", "rack_id", "start_u", "height_u", "face", "power_feed", "notes"),
    ("device_id", "rack_id", "start_u")))
_register(ResourceSpec("power_unit", "PDU 供电单元", PowerUnit, "rack",
    ("rack_id", "name", "feed", "position_u", "rated_watts", "notes"), ("rack_id", "name")))
_register(ResourceSpec("power_connection", "设备供电连接", PowerConnection, "rack",
    ("device_id", "power_unit_id", "port_no", "feed"), ("device_id", "power_unit_id")))
_register(ResourceSpec("icon", "设备图标", IconRegistry, "device",
    ("icon_id", "original_name", "name_zh", "category", "file_path", "default_width",
     "default_height", "device_type", "enabled", "source"),
    ("icon_id", "original_name", "file_path")))
_register(ResourceSpec("device_model", "设备型号", DeviceModel, "device",
    ("vendor", "model", "device_type", "cli_type", "default_icon_id"),
    ("vendor", "model", "device_type")))
_register(ResourceSpec("device", "设备资产", Device, "device",
    ("name", "asset_no", "model_id", "icon_id", "vendor", "device_type", "management_ip",
     "mac_address", "serial_number", "software_version", "site_id", "room_id", "rack_id",
     "location", "status", "purchase_date", "warranty_date", "notes"),
    ("name", "device_type")))
_register(ResourceSpec("device_interface", "设备接口", DeviceInterface, "device",
    ("device_id", "name", "interface_type", "speed", "mac_address", "ip_address", "vlan_id",
     "status", "duplex", "description", "admin_status", "if_index"),
    ("device_id", "name")))

# ---- IPAM ----
_register(ResourceSpec("vrf", "VRF", Vrf, "ipam", ("name", "rd", "site_id", "description"), ("name",)))
_register(ResourceSpec("vlan", "VLAN", Vlan, "ipam",
    ("site_id", "vlan_id", "name", "description"), ("vlan_id", "name")))
_register(ResourceSpec("ip_prefix", "IP 网段", IpPrefix, "ipam",
    ("site_id", "cidr", "version", "gateway", "vlan_id", "vrf_id", "description"), ("cidr",)))
_register(ResourceSpec("ip_address", "IP 地址", IpAddress, "ipam",
    ("prefix_id", "address", "version", "status", "site_id", "device_id", "interface_id",
     "vlan_id", "vrf_id", "purpose", "notes"),
    ("address",)))

# ---- 链路与拓扑 ----
_register(ResourceSpec("link", "链路", Link, "link",
    ("name", "link_type", "bandwidth", "media", "provider", "vlan_id", "vrf_id", "site_id",
     "status", "notes", "redundant_link_id"),
    ("name", "link_type")))
_register(ResourceSpec("link_endpoint", "链路端点", LinkEndpoint, "link",
    ("link_id", "device_id", "interface_id", "role", "notes"), ("link_id", "device_id", "role")))
_register(ResourceSpec("link_fault", "链路故障记录", LinkFault, "link",
    ("link_id", "severity", "description", "started_at", "resolved_at"), ("link_id",)))
_register(ResourceSpec("topology", "拓扑", Topology, "topology",
    ("name", "category", "description", "site_id"), ("name",)))
_register(ResourceSpec("topology_node", "拓扑节点", TopologyNode, "topology",
    ("topology_id", "device_id", "icon_id", "name", "device_type", "device_ip", "site_id",
     "status", "connection_type", "is_group", "layer", "zone", "pos_x", "pos_y", "notes"),
    ("topology_id", "name")))
_register(ResourceSpec("topology_edge", "拓扑连线", TopologyEdge, "topology",
    ("topology_id", "source_node_id", "target_node_id", "link_id", "is_decorative", "notes"),
    ("topology_id", "source_node_id", "target_node_id")))

# ---- IT 项目管理 ----
_register(ResourceSpec("work_task", "IT 项目管理", WorkTask, "task",
    ("title", "description", "status", "priority", "progress", "assignee", "category",
     "due_date", "task_type", "impact", "urgency", "parent_id", "start_date",
     "estimate_hours", "spent_hours", "labels", "duration_days", "is_milestone",
     "calendar_key", "blocked_reason"),
    ("title",)))

# ---- IT 物资主数据 ----
_register(ResourceSpec("warehouse", "仓库", Warehouse, "inventory",
    ("code", "name", "site_id", "address", "manager", "phone", "enabled", "notes"),
    ("code", "name")))
_register(ResourceSpec("storage_location", "库位", StorageLocation, "inventory",
    ("warehouse_id", "code", "name", "zone", "rack", "capacity", "enabled", "notes"),
    ("warehouse_id", "code", "name")))
_register(ResourceSpec("material_category", "物料分类", MaterialCategory, "inventory",
    ("code", "name", "parent_id", "sort_order", "enabled", "notes"), ("code", "name")))
_register(ResourceSpec("material", "物料", Material, "inventory",
    ("code", "name", "category_id", "spec", "unit", "vendor", "model_name", "is_serialized",
     "safety_stock", "reorder_point", "max_stock", "abc_class", "unit_price", "currency",
     "lead_time_days", "warranty_months", "min_stock", "enabled", "notes"),
    ("code", "name")))


class ToolError(Exception):
    """可安全回显给模型与前端的工具调用错误。"""


def _has_permission(user: User, code: str) -> bool:
    if user.is_superuser:
        return True
    perms = set(user.permissions or [])
    if "*" in perms or code in perms:
        return True
    module = code.split(":", 1)[0]
    return f"{module}:*" in perms


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _column(spec: ResourceSpec, field: str):
    return spec.model.__table__.columns[field]


def _coerce(spec: ResourceSpec, field: str, value: Any) -> Any:
    if value is None:
        return None
    column = _column(spec, field)
    type_ = column.type
    if isinstance(type_, Boolean):
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in ("true", "1", "yes", "false", "0", "no"):
            return value.strip().lower() in ("true", "1", "yes")
        raise ToolError(f"字段 {field} 必须是布尔值")
    if isinstance(type_, Integer):
        if isinstance(value, bool):
            raise ToolError(f"字段 {field} 必须是整数")
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
        raise ToolError(f"字段 {field} 必须是整数")
    if isinstance(type_, Float):
        if isinstance(value, bool):
            raise ToolError(f"字段 {field} 必须是数字")
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ToolError(f"字段 {field} 必须是数字") from exc
    if isinstance(type_, JSON):
        if isinstance(value, (list, dict)):
            return value
        if isinstance(value, str):
            import json
            try:
                return json.loads(value)
            except ValueError as exc:
                raise ToolError(f"字段 {field} 必须是 JSON 值") from exc
        raise ToolError(f"字段 {field} 必须是 JSON 值")
    if isinstance(type_, DateTime):
        if not isinstance(value, str):
            raise ToolError(f"字段 {field} 必须是 ISO 时间字符串")
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ToolError(f"字段 {field} 时间格式无效") from exc
    if isinstance(type_, Date):
        if not isinstance(value, str):
            raise ToolError(f"字段 {field} 必须是 YYYY-MM-DD 日期字符串")
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ToolError(f"字段 {field} 日期格式无效") from exc
    if isinstance(type_, String):
        text = str(value)
        max_length = getattr(type_, "length", None)
        if max_length and len(text) > max_length:
            raise ToolError(f"字段 {field} 超过最大长度 {max_length}")
        return text
    return value


def _normalize_data(spec: ResourceSpec, data: Any, *, for_create: bool) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ToolError("data 必须是对象")
    unknown = sorted(set(data) - set(spec.fields))
    if unknown:
        raise ToolError(f"资源 {spec.key} 不支持字段：{', '.join(unknown)}")
    if for_create:
        missing = [field for field in spec.required
                   if field not in data or data[field] is None or data[field] == ""]
        if missing:
            raise ToolError(f"缺少必填字段：{', '.join(missing)}")
    elif not data:
        raise ToolError("data 不能为空")
    return {field: _coerce(spec, field, value) for field, value in data.items()}


def _optional_int(value: Any, field: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ToolError(f"{field} 必须是整数")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{field} 必须是整数") from exc


def _optional_float(
    value: Any, field: str, *, required: bool = False, positive: bool = False
) -> float | None:
    if value is None or value == "":
        if required:
            raise ToolError(f"缺少必填字段：{field}")
        return None
    if isinstance(value, bool):
        raise ToolError(f"{field} 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{field} 必须是数字") from exc
    if number != number or number < 0 or (positive and number <= 0):
        raise ToolError(f"{field} 必须{'大于 0' if positive else '大于等于 0'}")
    return number


def _optional_text(
    value: Any, field: str, limit: int, *, required: bool = False
) -> str | None:
    if value is None:
        if required:
            raise ToolError(f"缺少必填字段：{field}")
        return None
    text = str(value).strip()
    if not text:
        if required:
            raise ToolError(f"缺少必填字段：{field}")
        return None
    if len(text) > limit:
        raise ToolError(f"{field} 超过最大长度 {limit}")
    return text


def _auto_material_code(db: Session) -> str:
    """为未提供编码的新物料生成唯一 AI 编码。"""
    prefix = f"AI-{datetime.now().strftime('%Y%m%d')}-"
    for _ in range(20):
        code = f"{prefix}{uuid4().hex[:6].upper()}"
        if db.scalar(select(Material).where(Material.code == code)) is None:
            return code
    raise ToolError("自动生成物料编码失败，请显式提供 material_code")


def _execute_inventory_quick_inbound(
    db: Session, user: User, arguments: dict[str, Any]
) -> dict[str, Any]:
    """原子地完成「物料不存在则创建 + 登记入库」。

    库存流水必须走 ``inventory_service.register_movement``，不能直接
    ``platform_create``：单据号、方向、金额与时间都需要服务层计算。
    """
    from app.schemas.inventory import INBOUND_TYPES, MaterialCreate, StockMovementCreate
    from app.services import inventory_service

    if not _has_permission(user, "inventory:read") or not _has_permission(user, "inventory:write"):
        raise ToolError("当前账号缺少 inventory:write 权限，AI 不能登记物资入库")
    if not _has_permission(user, "ai:write"):
        raise ToolError("当前账号缺少 ai:write 权限，AI 不能直接修改数据")

    quantity = _optional_float(
        arguments.get("quantity"), "quantity", required=True, positive=True
    )
    unit_price = _optional_float(arguments.get("unit_price"), "unit_price")
    movement_type = str(arguments.get("movement_type") or "purchase_in").strip()
    if movement_type not in INBOUND_TYPES:
        raise ToolError(f"movement_type 只能是 {', '.join(INBOUND_TYPES)}")

    material_id = _optional_int(arguments.get("material_id"), "material_id")
    material = db.get(Material, material_id) if material_id else None
    if material_id and material is None:
        raise ToolError(f"物料 ID={material_id} 不存在")

    material_created = False
    if material is None:
        code = _optional_text(arguments.get("material_code"), "material_code", 64)
        name = _optional_text(arguments.get("material_name"), "material_name", 128)
        if code:
            material = db.scalar(select(Material).where(Material.code == code.upper()))
        if material is None and name:
            matches = list(db.scalars(select(Material).where(Material.name == name)))
            if len(matches) > 1:
                raise ToolError(f"名称 {name} 对应多个物料，请提供 material_code")
            if matches:
                material = matches[0]
        if material is None:
            if not name:
                raise ToolError("未匹配到物料；请提供 material_name（可选 material_code）以自动新建")
            code = (code or _auto_material_code(db)).upper()
            existing = db.scalar(select(Material).where(Material.code == code))
            if existing is not None:
                material = existing
            else:
                payload = MaterialCreate(
                    code=code,
                    name=name,
                    category_id=_optional_int(arguments.get("category_id"), "category_id"),
                    spec=_optional_text(arguments.get("spec"), "spec", 255),
                    unit=_optional_text(arguments.get("unit"), "unit", 16) or "台",
                    vendor=_optional_text(arguments.get("vendor"), "vendor", 64),
                    model_name=_optional_text(arguments.get("model_name"), "model_name", 128),
                    safety_stock=_optional_float(arguments.get("safety_stock"), "safety_stock") or 0,
                    max_stock=_optional_float(arguments.get("max_stock"), "max_stock") or 0,
                    min_stock=_optional_float(arguments.get("min_stock"), "min_stock") or 0,
                    unit_price=unit_price or 0,
                    notes=_optional_text(arguments.get("notes"), "notes", 2000) or "由 AI 助手自动创建",
                )
                material = inventory_service.create_material(db, payload)
                material_created = True

    if not material.enabled:
        raise ToolError(f"物料 {material.code} 已停用，不可入库")

    movement = inventory_service.register_movement(
        db,
        StockMovementCreate(
            material_id=material.id,
            movement_type=movement_type,
            quantity=quantity,
            unit_price=unit_price,
            handler=_optional_text(arguments.get("handler"), "handler", 64),
            receiver=_optional_text(arguments.get("receiver"), "receiver", 64),
            department=_optional_text(arguments.get("department"), "department", 64),
            remark=_optional_text(arguments.get("remark"), "remark", 2000),
        ),
    )
    data = {
        "material": {
            "id": material.id,
            "code": material.code,
            "name": material.name,
            "unit": material.unit,
            "unit_price": _jsonable(material.unit_price),
            "created": material_created,
        },
        "movement": {
            "id": movement.id,
            "doc_no": movement.doc_no,
            "movement_type": movement.movement_type,
            "direction": movement.direction,
            "quantity": _jsonable(movement.quantity),
            "unit_price": _jsonable(movement.unit_price),
            "amount": _jsonable(movement.amount),
        },
    }
    log_action(
        db, "ai.tool.inventory_quick_inbound", user_id=user.id, username=user.username,
        target_type="inventory_stock_movement", target_id=movement.id,
        after=data, commit=False,
    )
    db.commit()
    prefix = "已新建物料并入库" if material_created else "已入库"
    return {
        "tool": "inventory_quick_inbound",
        "resource": "inventory",
        "action": "quick_inbound",
        "status": "success",
        "target_id": movement.id,
        "summary": (
            f"{prefix}：{material.code} {material.name}，"
            f"{movement.quantity:g} {material.unit}，单据 {movement.doc_no}"
        ),
        "data": data,
    }


def _row_to_dict(spec: ResourceSpec, row: Any) -> dict[str, Any]:
    fields = ("id",) + spec.fields + ("created_at", "updated_at")
    return {field: _jsonable(getattr(row, field, None)) for field in fields}


def _find_spec(resource: Any) -> ResourceSpec:
    key = str(resource or "").strip().lower()
    if key in FORBIDDEN_RESOURCES:
        raise ToolError(
            f"资源 {key} 属于{FORBIDDEN_RESOURCES[key]}，AI 不允许操作；"
            "远程登录、远程命令与设备采集必须由人工在对应模块执行。"
        )
    spec = REGISTRY.get(key)
    if spec is None:
        raise ToolError(f"未知资源 {key}；允许的资源可由 ai.tools 获取")
    return spec


def _check_permission(user: User, spec: ResourceSpec, *, write: bool) -> None:
    if not _has_permission(user, f"{spec.module}:read"):
        raise ToolError(f"当前账号缺少 {spec.module}:read 权限")
    if write:
        if not _has_permission(user, "ai:write"):
            raise ToolError("当前账号缺少 ai:write 权限，AI 不能直接修改数据")
        if not _has_permission(user, f"{spec.module}:write"):
            raise ToolError(f"当前账号缺少 {spec.module}:write 权限")


def describe_tools(user: User, allow_write: bool = True) -> dict[str, Any]:
    """返回当前账号可用资源与操作，供系统提示词使用。"""
    resources = []
    for spec in REGISTRY.values():
        if not _has_permission(user, f"{spec.module}:read"):
            continue
        writable = (
            allow_write
            and _has_permission(user, "ai:write")
            and _has_permission(user, f"{spec.module}:write")
        )
        resources.append({
            "resource": spec.key, "label": spec.label, "module": spec.module,
            "fields": list(spec.fields), "required": list(spec.required),
            "writable": writable,
        })
    operations = ["platform_list", "platform_get"]
    if allow_write:
        operations.extend(["platform_create", "platform_update", "platform_delete"])
        if (
            _has_permission(user, "ai:write")
            and _has_permission(user, "inventory:write")
            and _has_permission(user, "inventory:read")
        ):
            operations.append("inventory_quick_inbound")
    return {
        "resources": resources,
        "operations": operations,
        "forbidden": "禁止远程登录/命令/采集/ARP 探测；禁止操作凭据、会话、审计、账号权限、配置备份正文。",
    }


def prompt_text(user: User, allow_write: bool = True) -> str:
    description = describe_tools(user, allow_write)
    lines = [
        "【平台数据操作工具】",
        "如需查询或修改平台数据，必须在回答中先输出工具调用块（不要夹杂解释）：",
        "<<<AI_TOOLS>>>",
        '[{"name":"platform_update","arguments":{"resource":"device","id":12,"data":{"status":"offline"}}}]',
        "<<<END_AI_TOOLS>>>",
        f"允许的操作：{', '.join(description['operations'])}。",
        f"边界：{description['forbidden']}",
        "调用参数：platform_list 用 resource/filters/limit；platform_get 用 resource/id；"
        "platform_create 用 resource/data；platform_update 用 resource/id/data；"
        "platform_delete 用 resource/id。",
    ]
    if "inventory_quick_inbound" in description["operations"]:
        lines.append(
            "物资建账入库：用户要求新建物料并入库时，直接调用 inventory_quick_inbound；"
            "参数用 material_id，或 material_code/material_name + quantity，可选 unit_price、"
            "movement_type(purchase_in/return_in)、handler、receiver、department、remark。"
            "物料不存在会自动创建，未给编码会自动生成 AI- 前缀编码；"
            "不要先 platform_create 物料再尝试写库存。"
        )
    lines.append("可用资源（resource / 可写字段 / 是否可写）：")
    for item in description["resources"]:
        flag = "可写" if item["writable"] else "只读"
        lines.append(f"- {item['resource']}（{item['label']}，{flag}）：{', '.join(item['fields'])}")
    lines.append("一次最多 8 个调用。工具执行结果会再次发给你，请据此给出中文总结，不要声称执行了未列出的操作。")
    return "\n".join(lines)


def _get_row(db: Session, spec: ResourceSpec, row_id: int) -> Any:
    row = db.get(spec.model, row_id)
    if row is None:
        raise ToolError(f"{spec.label} ID={row_id} 不存在")
    return row


def execute_tool_call(
    db: Session, user: User, name: str, arguments: dict[str, Any], allow_write: bool = True
) -> dict[str, Any]:
    """执行一个已解析的 AI 工具调用，返回可序列化结果。"""
    tool = str(name or "").strip()
    result: dict[str, Any] = {
        "tool": tool,
        "resource": str(arguments.get("resource") or "-") if isinstance(arguments, dict) else "-",
        "action": tool.removeprefix("platform_"),
    }
    if tool not in {"platform_list", "platform_get", *WRITE_TOOLS}:
        return {**result, "status": "error", "summary": f"未知工具 {tool}", "error": f"未知工具 {tool}"}
    if not isinstance(arguments, dict):
        return {**result, "status": "error", "summary": "arguments 必须是对象", "error": "invalid_arguments"}
    write = tool in WRITE_TOOLS
    if write and not allow_write:
        message = "本次会话已关闭 AI 直接修改数据，写操作被拒绝"
        return {**result, "status": "error", "summary": message, "error": message}

    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    target_id: int | None = None

    try:
        if tool == "inventory_quick_inbound":
            return _execute_inventory_quick_inbound(db, user, arguments)
        spec = _find_spec(arguments.get("resource"))
        result["resource"] = spec.key
        _check_permission(user, spec, write=write)
        if tool == "platform_list":
            filters = arguments.get("filters") or {}
            if not isinstance(filters, dict):
                raise ToolError("filters 必须是对象")
            unknown = sorted(set(filters) - set(spec.fields))
            if unknown:
                raise ToolError(f"filters 不支持字段：{', '.join(unknown)}")
            stmt = select(spec.model)
            for field, value in filters.items():
                if value is not None:
                    stmt = stmt.where(_column(spec, field) == _coerce(spec, field, value))
            limit = int(arguments.get("limit", 20))
            if limit < 1 or limit > MAX_ROWS:
                raise ToolError(f"limit 必须在 1 到 {MAX_ROWS} 之间")
            rows = db.scalars(stmt.order_by(spec.model.id.desc()).limit(limit)).all()
            result.update(status="success", count=len(rows), data=[_row_to_dict(spec, row) for row in rows],
                          summary=f"查询到 {len(rows)} 条{spec.label}")
            return result

        if tool == "platform_get":
            target_id = int(arguments["id"])
            row = _get_row(db, spec, target_id)
            result.update(status="success", target_id=target_id, data=_row_to_dict(spec, row),
                          summary=f"已读取{spec.label} ID={target_id}")
            return result

        if tool == "platform_create":
            data = _normalize_data(spec, arguments.get("data"), for_create=True)
            row = spec.model(**data)
            db.add(row)
            db.flush()
            target_id = int(row.id)
            after = _row_to_dict(spec, row)
            result.update(status="success", target_id=target_id, data=after,
                          summary=f"已创建{spec.label} ID={target_id}")
        elif tool == "platform_update":
            target_id = int(arguments["id"])
            row = _get_row(db, spec, target_id)
            before = _row_to_dict(spec, row)
            data = _normalize_data(spec, arguments.get("data"), for_create=False)
            for field, value in data.items():
                setattr(row, field, value)
            db.flush()
            after = _row_to_dict(spec, row)
            result.update(status="success", target_id=target_id, data=after,
                          summary=f"已更新{spec.label} ID={target_id}")
        else:  # platform_delete
            target_id = int(arguments["id"])
            row = _get_row(db, spec, target_id)
            before = _row_to_dict(spec, row)
            db.delete(row)
            db.flush()
            result.update(status="success", target_id=target_id,
                          summary=f"已删除{spec.label} ID={target_id}")

        log_action(
            db, f"ai.tool.{tool}", user_id=user.id, username=user.username,
            target_type=spec.model.__tablename__, target_id=target_id,
            before=before, after=after, commit=False,
        )
        db.commit()
        return result
    except Exception as exc:
        db.rollback()
        if isinstance(exc, ToolError):
            return {**result, "status": "error", "error": str(exc), "summary": str(exc)}
        return {
            **result, "status": "error", "error": f"{type(exc).__name__}: {exc}",
            "summary": f"操作失败：{type(exc).__name__}",
        }


__all__ = [
    "FORBIDDEN_RESOURCES", "MAX_ROWS", "REGISTRY", "WRITE_TOOLS", "ToolError",
    "describe_tools", "execute_tool_call", "prompt_text",
]
