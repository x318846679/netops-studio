"""设备接口台账业务逻辑：配置文本解析、差异比对、同步与状态汇总。

设计对标（全球专业实践）：
- **配置即事实来源**：解析 H3C / Huawei VRP / Cisco IOS 的 ``interface`` 段落，
  从采集到的配置文本还原接口清单与属性（描述、速率、双工、IP、MAC、管理状态）。
- **变更前先出差异预览**（NAPALM / Ansible idempotency 实践）：解析结果与台账比对，
  先给出「新增 / 变更 / 消失」清单，人工确认后再落库，避免配置覆盖掉现场信息。
- **人工设置优先**：人工显式改过的字段记入 ``manual_fields``，配置同步时跳过，
  实现「以配置为准」与「人工维护优先」两种诉求共存。
- **接口统计服务于拓扑**（ITIL / 网络可视化惯例）：按 up / down / admin-down / unknown
  聚合，供拓扑节点徽标与接口面板使用。
"""
from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device, DeviceInterface
from app.models.network import DeviceConfigBackup, Vlan
from app.schemas.interfaces import (
    InterfaceAnalyzeResult,
    InterfaceFieldDiff,
    InterfaceSummaryOut,
    InterfaceSyncResult,
    ParsedInterfaceOut,
)

# 配置同步时以配置文本为准的字段；status（运行状态）配置中无法推导，始终保留人工值
CONFIG_DERIVED_FIELDS: tuple[str, ...] = (
    "interface_type",
    "speed",
    "duplex",
    "mac_address",
    "ip_address",
    "admin_status",
    "description",
    "if_index",
)

_INTERFACE_START_RE = re.compile(r"^interface\s+(?!range\b)(\S+)\s*$", re.IGNORECASE)
_SPLIT_DIGITS_RE = re.compile(r"(\d+)")

# 接口名前缀 -> 归一化接口类型（顺序敏感：长前缀必须排在短前缀之前）
_TYPE_PREFIX_RULES: tuple[tuple[str, str], ...] = (
    ("hundredgigabitethernet", "hundredgigabitethernet"),
    ("fortygigabitethernet", "hundredgigabitethernet"),
    ("100gige", "hundredgigabitethernet"),
    ("40gige", "hundredgigabitethernet"),
    ("100ge", "hundredgigabitethernet"),
    ("40ge", "hundredgigabitethernet"),
    ("twentyfivegigabitethernet", "tengigabitethernet"),
    ("ten-gigabitethernet", "tengigabitethernet"),
    ("xgigabitethernet", "tengigabitethernet"),
    ("tengigabitethernet", "tengigabitethernet"),
    ("25gige", "tengigabitethernet"),
    ("10gige", "tengigabitethernet"),
    ("25ge", "tengigabitethernet"),
    ("10ge", "tengigabitethernet"),
    ("gigabitethernet", "gigabitethernet"),
    ("fastethernet", "fastethernet"),
    ("ethernet", "ethernet"),
    ("eth-trunk", "trunk"),
    ("bridge-aggregation", "trunk"),
    ("vlanif", "vlan"),
    ("vlan-interface", "vlan"),
    ("loopback", "loopback"),
    ("tunnel", "tunnel"),
    ("serial", "serial"),
    ("null", "null"),
    ("meth", "management"),
    ("management", "management"),
    ("wlan", "wlan"),
    ("ge", "gigabitethernet"),
    ("fa", "fastethernet"),
    ("eth", "ethernet"),
)

_SPEED_MAP = {
    "10": "10Mbps",
    "100": "100Mbps",
    "1000": "1Gbps",
    "10000": "10Gbps",
    "25000": "25Gbps",
    "40000": "40Gbps",
    "100000": "100Gbps",
    "auto": "Auto",
    "10g": "10Gbps",
    "25g": "25Gbps",
    "40g": "40Gbps",
    "100g": "100Gbps",
    "1g": "1Gbps",
}

_VLAN_NAME_RE = re.compile(r"^(?:vlanif|vlan-interface)\s*(\d+)$", re.IGNORECASE)
_DOT1Q_RE = re.compile(r"^encapsulation\s+dot1[qQ]\s+(\d+)", re.IGNORECASE)


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _natural_key(name: str) -> tuple[Any, ...]:
    """自然排序键：``GE0/0/2`` 排在 ``GE0/0/10`` 之前。"""
    return tuple(
        int(part) if part.isdigit() else part.lower()
        for part in _SPLIT_DIGITS_RE.split(name)
    )


def normalize_mac(value: str) -> str | None:
    raw = re.sub(r"[^0-9a-fA-F]", "", value).lower()
    if len(raw) != 12:
        return None
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


def normalize_speed(value: str) -> str | None:
    token = value.strip().lower()
    if not token:
        return None
    return _SPEED_MAP.get(token, value.strip())


def normalize_interface_type(name: str) -> str:
    """按接口名前缀推导归一化接口类型。"""
    lowered = name.strip().lower()
    for prefix, type_name in _TYPE_PREFIX_RULES:
        if lowered.startswith(prefix):
            return type_name
    return "other"


def _mask_to_prefix(mask: str) -> str | None:
    token = mask.strip()
    if token.isdigit():
        return str(int(token))
    try:
        return str(ipaddress.IPv4Network(f"0.0.0.0/{token}").prefixlen)
    except ValueError:
        return None


def _parse_ip_address(value: str) -> str | None:
    parts = value.split()
    if not parts:
        return None
    ip = parts[0]
    if ip.lower() == "dhcp":
        return "dhcp"
    if len(parts) >= 2:
        prefix = _mask_to_prefix(parts[1])
        if prefix:
            return f"{ip}/{prefix}"
    return ip


@dataclass
class ParsedInterface:
    """从配置文本解析出的单个接口。"""

    name: str
    interface_type: str | None = None
    speed: str | None = None
    duplex: str | None = None
    mac_address: str | None = None
    ip_address: str | None = None
    vlan_id: int | None = None
    admin_status: str | None = None
    description: str | None = None
    if_index: int | None = None

    def to_out(self) -> ParsedInterfaceOut:
        return ParsedInterfaceOut(**self.__dict__)


def _apply_config_line(block: ParsedInterface, line: str) -> None:
    """把接口段落内的一行配置应用到解析结果上。"""
    lowered = line.lower()
    if lowered.startswith("description "):
        block.description = line[len("description "):].strip() or None
    elif lowered.startswith("speed "):
        block.speed = normalize_speed(line[len("speed "):])
    elif lowered.startswith("duplex "):
        block.duplex = line[len("duplex "):].strip().lower() or None
    elif lowered.startswith("ip address "):
        block.ip_address = _parse_ip_address(line[len("ip address "):])
    elif lowered.startswith("mac-address ") or lowered.startswith("mac address "):
        block.mac_address = normalize_mac(line.split(" ", 1)[1])
    elif lowered == "shutdown" or lowered.startswith("shutdown "):
        block.admin_status = "down"
    elif lowered in ("undo shutdown", "no shutdown"):
        block.admin_status = "up"
    elif _DOT1Q_RE.match(line):
        match = _DOT1Q_RE.match(line)
        if match:
            block.vlan_id = int(match.group(1))


def parse_config_interfaces(config_text: str) -> list[ParsedInterface]:
    """解析配置文本中的 interface 段落。

    支持 H3C / Huawei VRP / Cisco IOS 常见格式：以顶格 ``interface <name>`` 开启段落，
    以缩进子命令填充属性，遇到下一个顶格命令即结束当前段落。
    """
    results: list[ParsedInterface] = []
    current: ParsedInterface | None = None
    for raw_line in config_text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        if line[:1].isspace():
            if current is not None:
                _apply_config_line(current, stripped)
            continue
        # 顶格命令：开启或结束 interface 段落
        match = _INTERFACE_START_RE.match(stripped)
        if match:
            current = ParsedInterface(name=match.group(1))
            results.append(current)
        else:
            current = None
    # 二次加工：类型、VLAN 推断与端口序号
    for index, item in enumerate(results, start=1):
        item.if_index = index
        item.interface_type = normalize_interface_type(item.name)
        vlan_match = _VLAN_NAME_RE.match(item.name.strip())
        if vlan_match and item.vlan_id is None:
            item.vlan_id = int(vlan_match.group(1))
    return results


# ---------- 人工字段锁定 ----------

def read_manual_fields(iface: DeviceInterface) -> list[str]:
    """读取被人工显式修改过的字段列表。"""
    raw = iface.manual_fields
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data]


def write_manual_fields(iface: DeviceInterface, fields: list[str]) -> None:
    """写回被人工显式修改过的字段列表。"""
    iface.manual_fields = json.dumps(sorted(set(fields)), ensure_ascii=False)


def mark_manual_fields(iface: DeviceInterface, changed_fields: list[str]) -> None:
    """把本次人工修改过的字段追加进锁定列表。"""
    merged = sorted(set(read_manual_fields(iface)) | set(changed_fields))
    write_manual_fields(iface, merged)


# ---------- 查询与统计 ----------

def _load_device(db: Session, device_id: int) -> Device:
    device = db.get(Device, device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    return device


def list_interfaces(db: Session, device_id: int) -> list[DeviceInterface]:
    """列出设备全部接口（按端口序号 / 名称自然序）。"""
    _load_device(db, device_id)
    rows = list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == device_id)))
    return sorted(rows, key=lambda i: (i.if_index if i.if_index is not None else 10**9, _natural_key(i.name)))


def summarize(rows: list[DeviceInterface]) -> InterfaceSummaryOut:
    """按状态聚合接口统计。"""
    summary = InterfaceSummaryOut(total=len(rows))
    for iface in rows:
        oper = (iface.status or "").strip().lower()
        admin = (iface.admin_status or "").strip().lower()
        if oper == "up":
            summary.up += 1
        elif oper == "down":
            summary.down += 1
        else:
            summary.unknown += 1
        if admin == "down":
            summary.admin_down += 1
        if (iface.source or "manual") == "config":
            summary.config_count += 1
        else:
            summary.manual_count += 1
    return summary


def interface_summary(db: Session, device_id: int) -> InterfaceSummaryOut:
    return summarize(list_interfaces(db, device_id))


def summary_by_device(db: Session, device_ids: list[int]) -> dict[int, InterfaceSummaryOut]:
    """批量统计多台设备的接口数量（拓扑节点徽标使用，避免 N+1 查询）。"""
    if not device_ids:
        return {}
    rows = db.execute(
        select(
            DeviceInterface.device_id,
            DeviceInterface.status,
            DeviceInterface.admin_status,
            DeviceInterface.source,
            func.count(),
        )
        .where(DeviceInterface.device_id.in_(device_ids))
        .group_by(
            DeviceInterface.device_id,
            DeviceInterface.status,
            DeviceInterface.admin_status,
            DeviceInterface.source,
        )
    ).all()
    result: dict[int, InterfaceSummaryOut] = {
        device_id: InterfaceSummaryOut() for device_id in device_ids
    }
    for device_id, status, admin_status, source, count in rows:
        summary = result[int(device_id)]
        oper = (status or "").strip().lower()
        admin = (admin_status or "").strip().lower()
        if oper == "up":
            summary.up += int(count)
        elif oper == "down":
            summary.down += int(count)
        else:
            summary.unknown += int(count)
        if admin == "down":
            summary.admin_down += int(count)
        if (source or "manual") == "config":
            summary.config_count += int(count)
        else:
            summary.manual_count += int(count)
    for summary in result.values():
        summary.total = summary.up + summary.down + summary.unknown
    return result


# ---------- 配置解析与差异 ----------

def _resolve_backup(db: Session, device_id: int, backup_id: int | None) -> DeviceConfigBackup:
    if backup_id is not None:
        backup = db.get(DeviceConfigBackup, backup_id)
        if backup is None:
            raise NotFoundError("配置备份不存在")
        if backup.device_id != device_id:
            raise ConflictError("配置备份不属于该设备")
        return backup
    backup = db.scalar(
        select(DeviceConfigBackup)
        .where(DeviceConfigBackup.device_id == device_id)
        .order_by(DeviceConfigBackup.version.desc())
    )
    if backup is None:
        raise ConflictError("该设备暂无配置备份，请先执行配置采集")
    return backup


def _str_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


# 差异比对统一用字符串表示，落库时按列类型还原
_FIELD_CASTS: dict[str, Any] = {"if_index": int, "vlan_id": int}


def _cast_value(field: str, value: str | None) -> Any:
    """把差异中的字符串值还原为列的真实类型，避免把文本写进整型列。"""
    if value is None:
        return None
    caster = _FIELD_CASTS.get(field)
    if caster is None:
        return value
    try:
        return caster(value)
    except (TypeError, ValueError):
        return None


def analyze_interfaces(
    db: Session, device_id: int, backup_id: int | None = None
) -> InterfaceAnalyzeResult:
    """分析配置文本中的接口，并与现有台账比对差异。"""
    _load_device(db, device_id)
    backup = _resolve_backup(db, device_id, backup_id)
    parsed = parse_config_interfaces(backup.config_text)
    existing = {i.name: i for i in db.scalars(
        select(DeviceInterface).where(DeviceInterface.device_id == device_id)
    )}

    added: list[ParsedInterface] = []
    changed: list[InterfaceFieldDiff] = []
    unchanged: list[str] = []
    parsed_names: set[str] = set()

    for item in parsed:
        parsed_names.add(item.name)
        current = existing.get(item.name)
        if current is None:
            added.append(item)
            continue
        diff_count = 0
        for f in CONFIG_DERIVED_FIELDS:
            old_value = _str_value(getattr(current, f, None))
            new_value = _str_value(getattr(item, f, None))
            if old_value != new_value:
                changed.append(InterfaceFieldDiff(
                    name=item.name, field=f, old_value=old_value, new_value=new_value
                ))
                diff_count += 1
        if diff_count == 0:
            unchanged.append(item.name)

    removed = [
        name for name, iface in existing.items()
        if name not in parsed_names and (iface.source or "manual") == "config"
    ]

    return InterfaceAnalyzeResult(
        backup_id=backup.id,
        backup_version=backup.version,
        collected_at=backup.collected_at,
        parsed_count=len(parsed),
        added=[item.to_out() for item in added],
        changed=changed,
        removed=sorted(removed),
        unchanged=sorted(unchanged),
        items=[item.to_out() for item in parsed],
    )


def _resolve_vlan_ids(db: Session, device_id: int, numbers: set[int]) -> dict[int, int]:
    """把配置里的 VLAN 编号映射到 vlans 表主键；未登记的 VLAN 不落库，避免外键失败。"""
    if not numbers:
        return {}
    device = db.get(Device, device_id)
    site_id = device.site_id if device else None
    rows = list(db.scalars(select(Vlan).where(Vlan.vlan_id.in_(numbers))))
    matched: dict[int, int] = {}
    fallback: dict[int, int] = {}
    for row in rows:
        if site_id is not None and row.site_id == site_id:
            matched[row.vlan_id] = row.id
        else:
            fallback.setdefault(row.vlan_id, row.id)
    for number, row_id in fallback.items():
        matched.setdefault(number, row_id)
    return matched


def sync_interfaces(
    db: Session, device_id: int, backup_id: int | None = None, prune: bool = False
) -> InterfaceSyncResult:
    """把配置解析结果同步到接口台账。

    - 新接口：新建并标记 ``source='config'``；
    - 变更接口：更新配置可推导的字段，人工锁定字段（``manual_fields``）跳过；
    - 消失接口：仅在 ``prune=True`` 时删除，且只删除 ``source='config'`` 的记录。
    """
    _load_device(db, device_id)
    analysis = analyze_interfaces(db, device_id, backup_id)
    backup = db.get(DeviceConfigBackup, analysis.backup_id)
    if backup is None:  # pragma: no cover - analyze 已保证存在
        raise NotFoundError("配置备份不存在")

    now = _now_text()
    existing = {i.name: i for i in db.scalars(
        select(DeviceInterface).where(DeviceInterface.device_id == device_id)
    )}

    created = 0
    updated = 0
    skipped_locked = 0
    vlan_map = _resolve_vlan_ids(
        db, device_id, {i.vlan_id for i in analysis.added if i.vlan_id is not None}
    )
    for item in analysis.added:
        payload = item.model_dump()
        if payload.get("vlan_id") is not None:
            payload["vlan_id"] = vlan_map.get(payload["vlan_id"])
        db.add(DeviceInterface(
            device_id=device_id,
            source="config",
            last_synced_at=now,
            **payload,
        ))
        created += 1

    locked_by_name: dict[str, set[str]] = {}
    for name, iface in existing.items():
        locked_by_name[name] = set(read_manual_fields(iface))

    for diff in analysis.changed:
        iface = existing.get(diff.name)
        if iface is None:
            continue
        if diff.field in locked_by_name.get(diff.name, set()):
            skipped_locked += 1
            continue
        setattr(iface, diff.field, _cast_value(diff.field, diff.new_value))
        updated += 1
    # 仅标记真正参与本次同步（出现在配置文本中）的接口
    parsed_names = {item.name for item in analysis.items}
    for name, iface in existing.items():
        if name in parsed_names:
            iface.last_synced_at = now

    removed = 0
    if prune:
        for name in analysis.removed:
            iface = existing.get(name)
            if iface is None:
                continue
            db.delete(iface)
            removed += 1

    db.flush()
    items = list_interfaces(db, device_id)
    message = (
        f"同步完成：新增 {created} 个，更新 {updated} 项，删除 {removed} 个，"
        f"跳过人工锁定 {skipped_locked} 项"
    )
    return InterfaceSyncResult(
        backup_id=analysis.backup_id,
        backup_version=analysis.backup_version,
        created=created,
        updated=updated,
        removed=removed,
        skipped_locked=skipped_locked,
        unchanged=len(analysis.unchanged),
        items=[to_out(item) for item in items],
        message=message,
    )


def to_out(iface: DeviceInterface):
    """把 ORM 接口转换为输出模型（含人工锁定字段）。"""
    from app.schemas.assets import InterfaceOut

    data = InterfaceOut.model_validate(iface).model_dump()
    data["manual_fields"] = read_manual_fields(iface)
    return InterfaceOut(**data)


def list_interfaces_out(db: Session, device_id: int) -> tuple[list[DeviceInterface], InterfaceSummaryOut]:
    rows = list_interfaces(db, device_id)
    return rows, summarize(rows)
