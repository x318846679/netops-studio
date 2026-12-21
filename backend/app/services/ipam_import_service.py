"""IPAM 地址批量导入导出服务（CSV）。

约定：
- 导出与模板均使用中文表头，同时兼容英文表头。
- 引用字段（站点 / 设备 / 接口 / VLAN / VRF / 网段）必须已存在于台账中，
  预览阶段逐行校验，避免导入到一半才失败。
- 导入默认更新已存在地址，便于导出后批量修改 IP 归属再导回。
- 空白单元格：更新场景下，站点 / 设备 / 接口 / VLAN / VRF / 用途 / 备注
  会清空对应归属；状态与网段留空则保持原值，网段留空时按 IP 自动匹配。
"""
from __future__ import annotations

import csv
import io
import ipaddress
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.models.assets import Device, DeviceInterface, Site
from app.models.network import IpAddress, IpPrefix, Vlan, Vrf
from app.schemas.ipam import AddressCreate, AddressUpdate
from app.services import ipam_service

# 导入模板列定义：(中文列名, 字段键, 说明, 是否必填)
COLUMNS: tuple[tuple[str, str, str, bool], ...] = (
    ("IP地址", "address", "要分配或更新的 IP 地址，必填", True),
    ("所属网段", "prefix", "网段 CIDR；留空时按 IP 自动匹配现有网段", False),
    ("状态", "status", "未分配/已分配/已预留/已使用/冲突/未知，默认已分配", False),
    ("站点", "site", "所属站点名称，需已存在", False),
    ("关联设备", "device", "关联设备名称，需已存在", False),
    ("关联接口", "interface", "关联接口名称，需同时填写关联设备", False),
    ("VLAN ID", "vlan_id", "VLAN 业务编号（如 100），需已存在", False),
    ("VRF", "vrf", "VRF 名称，需已存在", False),
    ("用途", "purpose", "IP 用途说明", False),
    ("备注", "notes", "备注", False),
)

_COLUMN_KEYS: dict[str, str] = {cn.lower(): key for cn, key, _desc, _req in COLUMNS}
_ENGLISH_KEYS: dict[str, str] = {
    "address": "address",
    "ip": "address",
    "ipaddress": "address",
    "ip_address": "address",
    "prefix": "prefix",
    "prefix_cidr": "prefix",
    "cidr": "prefix",
    "status": "status",
    "site": "site",
    "site_name": "site",
    "device": "device",
    "device_name": "device",
    "interface": "interface",
    "interface_name": "interface",
    "vlan": "vlan_id",
    "vlan_id": "vlan_id",
    "vrf": "vrf",
    "vrf_name": "vrf",
    "purpose": "purpose",
    "notes": "notes",
    "note": "notes",
}

STATUS_LABELS = {
    "available": "未分配",
    "allocated": "已分配",
    "reserved": "已预留",
    "used": "已使用",
    "conflict": "冲突",
    "unknown": "未知",
}

_STATUS_ALIASES = {code: code for code in STATUS_LABELS}
_STATUS_ALIASES.update({label: code for code, label in STATUS_LABELS.items()})

MAX_IMPORT_ROWS = 2000


def _normalize_header(raw: str) -> str:
    return (raw or "").replace("\ufeff", "").strip().lower()


def _resolve_key(header: str) -> str | None:
    key = _normalize_header(header)
    if not key:
        return None
    if key in _COLUMN_KEYS:
        return _COLUMN_KEYS[key]
    if key in _ENGLISH_KEYS:
        return _ENGLISH_KEYS[key]
    trimmed = key.rstrip("*：: ")
    if trimmed in _COLUMN_KEYS:
        return _COLUMN_KEYS[trimmed]
    if trimmed in _ENGLISH_KEYS:
        return _ENGLISH_KEYS[trimmed]
    return None


def build_template() -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([cn for cn, _k, _d, _r in COLUMNS])
    writer.writerow([
        "10.90.0.10", "10.90.0.0/24", "已分配", "总部",
        "核心交换机", "GE0/0/1", "100", "prod",
        "服务器管理口", "示例行，导入前请删除",
    ])
    return buffer.getvalue()


def _decode_upload(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ConflictError("文件编码无法识别，请另存为 UTF-8 或 GBK 编码的 CSV")


def parse_rows(raw: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    """解析 CSV；返回 (行列表, 表头错误)。

    所有可识别表头都会写入每行字典（允许空字符串），用于区分
    「列不存在」与「列存在但留空（清空归属）」。
    """
    text = _decode_upload(raw)
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ConflictError("CSV 文件为空，没有表头行")

    mapping: dict[int, str] = {}
    for idx, col in enumerate(header):
        key = _resolve_key(col)
        if key is not None:
            mapping[idx] = key

    header_errors: list[str] = []
    missing = [cn for cn, key, _d, req in COLUMNS if req and key not in mapping.values()]
    if missing:
        header_errors.append(f"缺少必需列：{'、'.join(missing)}")
        return [], header_errors

    rows: list[dict[str, Any]] = []
    for line_no, raw_row in enumerate(reader, start=2):
        if not any((cell or "").strip() for cell in raw_row):
            continue
        row: dict[str, Any] = {"_line": line_no}
        for key in set(mapping.values()):
            row[key] = ""
        for idx, cell in enumerate(raw_row):
            key = mapping.get(idx)
            if key is None:
                continue
            row[key] = (cell or "").strip()
        rows.append(row)
    return rows, header_errors


def _normalize_status(raw: str) -> str:
    value = raw.strip()
    code = _STATUS_ALIASES.get(value) or _STATUS_ALIASES.get(value.lower())
    if code is None:
        allowed = "、".join(f"{code}({label})" for code, label in STATUS_LABELS.items())
        raise ValueError(f"无效的 IP 状态：{raw}，允许值：{allowed}")
    return code


class _Lookup:
    """一次导入/预览内复用的引用缓存。"""

    def __init__(self, db: Session):
        self.db = db
        self.prefixes = list(db.scalars(select(IpPrefix).order_by(IpPrefix.id)))
        sites = list(db.scalars(select(Site)))
        self.sites_by_name = {site.name: site for site in sites}
        self.sites_by_id = {site.id: site for site in sites}
        devices = list(db.scalars(select(Device).order_by(Device.id)))
        self.devices_by_name: dict[str, list[Device]] = {}
        for device in devices:
            self.devices_by_name.setdefault(device.name, []).append(device)
        self.devices_by_id = {device.id: device for device in devices}
        vlans = list(db.scalars(select(Vlan).order_by(Vlan.id)))
        self.vlans_by_number: dict[int, list[Vlan]] = {}
        for vlan in vlans:
            self.vlans_by_number.setdefault(vlan.vlan_id, []).append(vlan)
        self.vrfs = {vrf.name: vrf for vrf in db.scalars(select(Vrf))}
        self._interfaces: dict[int, dict[str, DeviceInterface]] = {}

    def resolve_prefix(self, raw_cidr: str | None, ip) -> tuple[IpPrefix | None, str | None]:
        if raw_cidr:
            try:
                network = ipaddress.ip_network(raw_cidr, strict=False)
            except ValueError as exc:
                raise ValueError(f"无效的网段格式：{raw_cidr}") from exc
            cidr = str(network)
            matches = [p for p in self.prefixes if p.cidr == cidr]
            if not matches:
                raise ValueError(f"网段不存在：{cidr}")
            if len(matches) > 1:
                raise ValueError(f"存在多个相同 CIDR 的网段：{cidr}")
            prefix = matches[0]
            if ip not in ipaddress.ip_network(prefix.cidr, strict=False):
                raise ValueError(f"IP {ip} 不在网段 {prefix.cidr} 内")
            return prefix, prefix.cidr

        matched: list[tuple[int, IpPrefix]] = []
        for prefix in self.prefixes:
            network = ipaddress.ip_network(prefix.cidr, strict=False)
            if network.version == ip.version and ip in network:
                matched.append((network.prefixlen, prefix))
        if not matched:
            return None, None
        longest = max(item[0] for item in matched)
        best = [prefix for prefixlen, prefix in matched if prefixlen == longest]
        if len(best) > 1:
            raise ValueError("该 IP 匹配到多个网段，请填写所属网段")
        return best[0], best[0].cidr

    def resolve_device(self, name: str) -> Device:
        matches = self.devices_by_name.get(name, [])
        if not matches:
            raise ValueError(f"关联设备不存在：{name}")
        if len(matches) > 1:
            raise ValueError(f"存在多台同名设备：{name}，请先消除设备重名")
        return matches[0]

    def resolve_interface(self, device_id: int, name: str) -> DeviceInterface:
        if device_id not in self._interfaces:
            rows = db_scalars_interface(self.db, device_id)
            self._interfaces[device_id] = {row.name: row for row in rows}
        iface = self._interfaces[device_id].get(name)
        if iface is None:
            raise ValueError(f"设备接口不存在：{name}")
        return iface

    def resolve_vlan(self, raw: str, site_id: int | None) -> Vlan:
        try:
            number = int(raw)
        except ValueError as exc:
            raise ValueError(f"VLAN ID 必须是数字：{raw}") from exc
        if not 1 <= number <= 4094:
            raise ValueError(f"VLAN ID 超出范围（1-4094）：{number}")
        candidates = self.vlans_by_number.get(number, [])
        if not candidates:
            raise ValueError(f"VLAN 不存在：{number}")
        if site_id is not None:
            scoped = [vlan for vlan in candidates if vlan.site_id == site_id]
            if len(scoped) == 1:
                return scoped[0]
            if len(candidates) == 1:
                return candidates[0]
            raise ValueError(f"站点下不存在 VLAN {number}")
        if len(candidates) > 1:
            raise ValueError(f"VLAN {number} 存在多个站点记录，请填写站点")
        return candidates[0]

    def find_existing(
        self, address_text: str, prefix: IpPrefix | None, explicit_prefix: bool
    ) -> tuple[IpAddress | None, str | None]:
        candidates = list(self.db.scalars(
            select(IpAddress).where(IpAddress.address == address_text).order_by(IpAddress.id)
        ))
        if not candidates:
            return None, None
        if explicit_prefix:
            if prefix is None:
                return None, None
            matches = [row for row in candidates if row.prefix_id == prefix.id]
            return (matches[0] if matches else None), None
        if len(candidates) == 1:
            return candidates[0], None
        if prefix is not None:
            matches = [row for row in candidates if row.prefix_id == prefix.id]
            if len(matches) == 1:
                return matches[0], None
        return None, "该 IP 地址存在多条记录，请填写所属网段"


def db_scalars_interface(db: Session, device_id: int) -> list[DeviceInterface]:
    return list(db.scalars(
        select(DeviceInterface).where(DeviceInterface.device_id == device_id).order_by(DeviceInterface.id)
    ))


def _evaluate_row(ctx: _Lookup, row: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    raw_address = (row.get("address") or "").strip()
    address_text = raw_address
    ip = None
    if not raw_address:
        errors.append("IP 地址不能为空")
    else:
        try:
            ip = ipaddress.ip_address(raw_address.split("/")[0])
            address_text = str(ip)
        except ValueError:
            errors.append(f"IP 地址不合法：{raw_address}")

    prefix_input = (row.get("prefix") or "").strip()
    prefix_provided = "prefix" in row
    prefix_obj: IpPrefix | None = None
    if ip is not None:
        try:
            prefix_obj, _prefix_display = ctx.resolve_prefix(prefix_input or None, ip)
        except ValueError as exc:
            errors.append(str(exc))

    existing: IpAddress | None = None
    if ip is not None:
        try:
            existing, existing_error = ctx.find_existing(
                address_text, prefix_obj, explicit_prefix=bool(prefix_input)
            )
            if existing_error:
                errors.append(existing_error)
        except Exception as exc:  # noqa: BLE001 - 预览阶段逐行收集错误
            errors.append(str(exc))

    raw_status = (row.get("status") or "").strip()
    status_provided = bool(raw_status)
    status_code: str | None = None
    if status_provided:
        try:
            status_code = _normalize_status(raw_status)
        except ValueError as exc:
            errors.append(str(exc))

    site_provided = "site" in row
    raw_site = (row.get("site") or "").strip()
    site_obj: Site | None = None
    if raw_site:
        site_obj = ctx.sites_by_name.get(raw_site)
        if site_obj is None:
            errors.append(f"站点不存在：{raw_site}")

    effective_site_id: int | None = None
    if site_provided:
        effective_site_id = site_obj.id if site_obj else None
    elif existing is not None:
        effective_site_id = existing.site_id
    elif prefix_obj is not None:
        effective_site_id = prefix_obj.site_id
    display_site = None
    if effective_site_id is not None and effective_site_id in ctx.sites_by_id:
        display_site = ctx.sites_by_id[effective_site_id].name

    device_provided = "device" in row
    raw_device = (row.get("device") or "").strip()
    device_obj: Device | None = None
    if raw_device:
        try:
            device_obj = ctx.resolve_device(raw_device)
        except ValueError as exc:
            errors.append(str(exc))

    effective_device: Device | None = None
    if device_provided:
        effective_device = device_obj
    elif existing is not None and existing.device_id is not None:
        effective_device = ctx.devices_by_id.get(existing.device_id)
    effective_device_id = effective_device.id if effective_device else None

    interface_provided = "interface" in row
    raw_interface = (row.get("interface") or "").strip()
    interface_obj: DeviceInterface | None = None
    if raw_interface:
        if effective_device_id is None:
            errors.append("填写关联接口时必须同时填写关联设备")
        else:
            try:
                interface_obj = ctx.resolve_interface(effective_device_id, raw_interface)
            except ValueError as exc:
                errors.append(str(exc))

    vlan_provided = "vlan_id" in row
    raw_vlan = (row.get("vlan_id") or "").strip()
    vlan_obj: Vlan | None = None
    if raw_vlan:
        try:
            vlan_obj = ctx.resolve_vlan(raw_vlan, effective_site_id)
        except ValueError as exc:
            errors.append(str(exc))

    vrf_provided = "vrf" in row
    raw_vrf = (row.get("vrf") or "").strip()
    vrf_obj: Vrf | None = None
    if raw_vrf:
        vrf_obj = ctx.vrfs.get(raw_vrf)
        if vrf_obj is None:
            errors.append(f"VRF 不存在：{raw_vrf}")

    purpose_provided = "purpose" in row
    notes_provided = "notes" in row
    purpose = (row.get("purpose") or "").strip()
    notes = (row.get("notes") or "").strip()

    display_status = status_code
    if display_status is None and not raw_status:
        display_status = existing.status if existing is not None else "allocated"

    return {
        "line": row.get("_line", 0),
        "address_text": address_text,
        "raw_address": raw_address,
        "prefix_obj": prefix_obj,
        "prefix_input": prefix_input,
        "prefix_provided": prefix_provided,
        "status": status_code,
        "status_provided": status_provided,
        "display_status": display_status,
        "site_obj": site_obj,
        "site_provided": site_provided,
        "display_site": display_site,
        "device_obj": device_obj,
        "device_provided": device_provided,
        "display_device": effective_device.name if effective_device else None,
        "interface_obj": interface_obj,
        "interface_provided": interface_provided,
        "display_interface": interface_obj.name if interface_obj else (raw_interface or None),
        "vlan_obj": vlan_obj,
        "vlan_provided": vlan_provided,
        "display_vlan": vlan_obj.vlan_id if vlan_obj else None,
        "vrf_obj": vrf_obj,
        "vrf_provided": vrf_provided,
        "display_vrf": vrf_obj.name if vrf_obj else (raw_vrf or None),
        "purpose": purpose,
        "purpose_provided": purpose_provided,
        "notes": notes,
        "notes_provided": notes_provided,
        "existing": existing,
        "errors": errors,
    }


def _mark_duplicate(errors: list[str], seen: set[str], address_text: str) -> None:
    if address_text:
        if address_text in seen:
            if "CSV 内存在重复 IP 地址" not in errors:
                errors.append("CSV 内存在重复 IP 地址")
        else:
            seen.add(address_text)


def preview_addresses(db: Session, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ctx = _Lookup(db)
    seen: set[str] = set()
    preview_rows: list[dict[str, Any]] = []
    valid_count = 0
    for row in rows:
        info = _evaluate_row(ctx, row)
        errors: list[str] = list(info["errors"])
        _mark_duplicate(errors, seen, info["address_text"])
        valid = not errors
        if valid:
            valid_count += 1
        preview_rows.append({
            "line": info["line"],
            "address": info["address_text"] or info["raw_address"],
            "prefix": info["prefix_obj"].cidr if info["prefix_obj"] else None,
            "status": info["display_status"],
            "site": info["display_site"],
            "device": info["display_device"],
            "interface": info["display_interface"],
            "vlan_id": info["display_vlan"],
            "vrf": info["display_vrf"],
            "purpose": info["purpose"] or None,
            "exists": info["existing"] is not None,
            "valid": valid,
            "errors": errors,
        })

    warnings: list[str] = []
    if len(rows) > MAX_IMPORT_ROWS:
        warnings.append(f"共 {len(rows)} 行，超过单次上限 {MAX_IMPORT_ROWS} 行")
    return {
        "total": len(rows),
        "valid_count": valid_count,
        "invalid_count": len(rows) - valid_count,
        "rows": preview_rows,
        "warnings": warnings,
    }


def _build_update_payload(info: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if info["prefix_provided"] and info["prefix_input"] and info["prefix_obj"] is not None:
        payload["prefix_id"] = info["prefix_obj"].id
    if info["status_provided"] and info["status"]:
        payload["status"] = info["status"]
    if info["site_provided"]:
        payload["site_id"] = info["site_obj"].id if info["site_obj"] else None
    if info["device_provided"]:
        payload["device_id"] = info["device_obj"].id if info["device_obj"] else None
    if info["interface_provided"]:
        payload["interface_id"] = info["interface_obj"].id if info["interface_obj"] else None
    if info["vlan_provided"]:
        payload["vlan_id"] = info["vlan_obj"].id if info["vlan_obj"] else None
    if info["vrf_provided"]:
        payload["vrf_id"] = info["vrf_obj"].id if info["vrf_obj"] else None
    if info["purpose_provided"]:
        payload["purpose"] = info["purpose"] or None
    if info["notes_provided"]:
        payload["notes"] = info["notes"] or None
    return payload


def _build_create_payload(info: dict[str, Any]) -> dict[str, Any]:
    return {
        "prefix_id": info["prefix_obj"].id if info["prefix_obj"] else None,
        "address": info["address_text"],
        "status": info["status"] or "allocated",
        "site_id": info["site_obj"].id if info["site_obj"] else None,
        "device_id": info["device_obj"].id if info["device_obj"] else None,
        "interface_id": info["interface_obj"].id if info["interface_obj"] else None,
        "vlan_id": info["vlan_obj"].id if info["vlan_obj"] else None,
        "vrf_id": info["vrf_obj"].id if info["vrf_obj"] else None,
        "purpose": info["purpose"] or None,
        "notes": info["notes"] or None,
    }


def _error_message(exc: Exception) -> str:
    return str(exc) or exc.__class__.__name__


def import_addresses(
    db: Session,
    rows: list[dict[str, Any]],
    *,
    update_existing: bool = True,
) -> dict[str, Any]:
    if len(rows) > MAX_IMPORT_ROWS:
        raise ConflictError(f"单次最多导入 {MAX_IMPORT_ROWS} 行，当前 {len(rows)} 行")

    ctx = _Lookup(db)
    seen: set[str] = set()
    results: list[dict[str, Any]] = []
    created = updated = skipped = failed = 0

    for row in rows:
        info = _evaluate_row(ctx, row)
        errors: list[str] = list(info["errors"])
        _mark_duplicate(errors, seen, info["address_text"])
        address_text = info["address_text"] or info["raw_address"] or ""
        existing: IpAddress | None = info["existing"]

        if errors:
            failed += 1
            results.append({
                "line": info["line"], "address": address_text, "action": "failed",
                "address_id": None, "message": "；".join(errors),
            })
            continue

        if existing is not None:
            if not update_existing:
                skipped += 1
                results.append({
                    "line": info["line"], "address": address_text, "action": "skipped",
                    "address_id": existing.id,
                    "message": "IP 地址已存在，未勾选「更新已存在地址」",
                })
                continue
            payload_dict = _build_update_payload(info)
            try:
                with db.begin_nested():
                    addr = ipam_service.update_address(
                        db, existing.id, AddressUpdate(**payload_dict)
                    )
                    db.flush()
                updated += 1
                results.append({
                    "line": info["line"], "address": address_text, "action": "updated",
                    "address_id": addr.id, "message": "已更新归属信息",
                })
            except Exception as exc:  # noqa: BLE001 - 逐行隔离错误，不影响其它行
                failed += 1
                results.append({
                    "line": info["line"], "address": address_text, "action": "failed",
                    "address_id": existing.id, "message": _error_message(exc),
                })
            continue

        create_dict = _build_create_payload(info)
        try:
            with db.begin_nested():
                addr = ipam_service.create_address(db, AddressCreate(**create_dict))
                db.flush()
            created += 1
            results.append({
                "line": info["line"], "address": address_text, "action": "created",
                "address_id": addr.id, "message": "已创建 IP 地址",
            })
        except Exception as exc:  # noqa: BLE001 - 逐行隔离错误，不影响其它行
            failed += 1
            results.append({
                "line": info["line"], "address": address_text, "action": "failed",
                "address_id": None, "message": _error_message(exc),
            })

    warnings: list[str] = []
    return {
        "total": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
        "rows": results,
        "warnings": warnings,
    }


def export_addresses_csv(
    db: Session,
    *,
    prefix_id: int | None = None,
    status: str | None = None,
    device_id: int | None = None,
    keyword: str | None = None,
) -> str:
    query = select(IpAddress)
    if prefix_id is not None:
        query = query.where(IpAddress.prefix_id == prefix_id)
    if status:
        query = query.where(IpAddress.status == status)
    if device_id is not None:
        query = query.where(IpAddress.device_id == device_id)
    if keyword:
        cond = IpAddress.address.like(f"%{keyword}%") | IpAddress.purpose.like(f"%{keyword}%")
        query = query.where(cond)
    addresses = list(db.scalars(query.order_by(IpAddress.version, IpAddress.id)))

    prefix_ids = {a.prefix_id for a in addresses if a.prefix_id}
    site_ids = {a.site_id for a in addresses if a.site_id}
    device_ids = {a.device_id for a in addresses if a.device_id}
    interface_ids = {a.interface_id for a in addresses if a.interface_id}
    vlan_ids = {a.vlan_id for a in addresses if a.vlan_id}
    vrf_ids = {a.vrf_id for a in addresses if a.vrf_id}

    prefixes = {p.id: p.cidr for p in db.scalars(select(IpPrefix).where(IpPrefix.id.in_(list(prefix_ids))))} if prefix_ids else {}
    sites = {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(list(site_ids))))} if site_ids else {}
    devices = {d.id: d.name for d in db.scalars(select(Device).where(Device.id.in_(list(device_ids))))} if device_ids else {}
    interfaces = {i.id: i.name for i in db.scalars(select(DeviceInterface).where(DeviceInterface.id.in_(list(interface_ids))))} if interface_ids else {}
    vlans = {v.id: v.vlan_id for v in db.scalars(select(Vlan).where(Vlan.id.in_(list(vlan_ids))))} if vlan_ids else {}
    vrfs = {v.id: v.name for v in db.scalars(select(Vrf).where(Vrf.id.in_(list(vrf_ids))))} if vrf_ids else {}

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([cn for cn, _k, _d, _r in COLUMNS])
    for addr in addresses:
        writer.writerow([
            addr.address,
            prefixes.get(addr.prefix_id, "") if addr.prefix_id else "",
            STATUS_LABELS.get(addr.status, addr.status),
            sites.get(addr.site_id, "") if addr.site_id else "",
            devices.get(addr.device_id, "") if addr.device_id else "",
            interfaces.get(addr.interface_id, "") if addr.interface_id else "",
            str(vlans[addr.vlan_id]) if addr.vlan_id and addr.vlan_id in vlans else "",
            vrfs.get(addr.vrf_id, "") if addr.vrf_id else "",
            addr.purpose or "",
            addr.notes or "",
        ])
    return buffer.getvalue()
