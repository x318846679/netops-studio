"""设备批量导入服务（设备 / 登录地址 / 凭据）。

支持用一份 CSV 一次导入三类信息：

- **设备台账**：名称、资产编号、类型、厂商、型号、MAC、SN、软件版本、位置等；
- **登录地址**：管理 IP（``management_ip``）与所属站点 / 机房；
- **登录凭据**：协议（SSH / Telnet）、端口、用户名、密码。

导入的关键约定：

- **模板驱动**：列名固定（见 :data:`COLUMNS`），同时兼容中文列名与英文列名，
  用户下载模板即可填写。模板可从 ``GET /assets/devices/import/template`` 获取。
- **站点 / 机房 / 型号按名字自动匹配或创建**：名字命中已有记录就复用，
  没命中就自动创建（可用 ``create_refs=false`` 关闭自动创建，只做匹配）。
- **凭据密码入库即加密**：密码走既有的凭据保险库（DPAPI / keyfile + AES-GCM），
  与手工新建凭据完全一致；**导入日志与返回值中绝不回显密码明文**。
- **行级成败隔离**：单行出错只影响该行，其余行照常导入；每行都返回处理结果，
  前端据此展示「成功 / 跳过 / 失败 + 原因」。
- **重复检测**：同一 ``asset_no`` 或同名设备已存在时默认跳过并说明原因，
  可选 ``update_existing=true`` 改为更新已有设备。
"""
from __future__ import annotations

import csv
import io
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device, DeviceCredential, DeviceModel, Room, Site
from app.security import credential_vault
from app.services import rack_service

# 导入模板的列定义：(CSV 列名, 字段键, 说明, 是否必填)
COLUMNS: tuple[tuple[str, str, str, bool], ...] = (
    ("设备名称", "name", "设备名称，必填", True),
    ("设备类型", "device_type", "switch / router / firewall / server / wireless_ap 之一", True),
    ("资产编号", "asset_no", "唯一资产编号，重复则跳过", False),
    ("厂商", "vendor", "设备厂商", False),
    ("设备型号", "model", "设备型号，不存在时自动创建", False),
    ("管理IP", "management_ip", "设备登录地址（管理 IP）", False),
    ("MAC地址", "mac_address", "设备 MAC 地址", False),
    ("序列号", "serial_number", "设备 SN", False),
    ("软件版本", "software_version", "当前软件版本", False),
    ("站点", "site", "所属站点名称，不存在时自动创建", False),
    ("机房", "room", "所属机房名称（需同时填站点）", False),
    ("位置", "location", "物理位置描述", False),
    ("设备状态", "status", "online / offline / unknown / maintenance，默认 unknown", False),
    ("凭据名称", "credential_name", "登录凭据名称，留空用「默认凭据」", False),
    ("协议", "protocol", "ssh / telnet，默认 ssh", False),
    ("端口", "port", "登录端口，留空按协议取默认（ssh 22 / telnet 23）", False),
    ("用户名", "username", "登录用户名", False),
    ("密码", "password", "登录密码（入库即加密，导入结果不回显）", False),
    ("凭据优先级", "credential_priority", "凭据优先级，数字越小越优先，默认 100", False),
    ("备注", "notes", "备注", False),
)

# 中文列名 → 字段键
_COLUMN_KEYS: dict[str, str] = {cn: key for cn, key, _desc, _req in COLUMNS}

# 英文列名（兼容用户自建表格）
_ENGLISH_KEYS: dict[str, str] = {
    "name": "name",
    "device_type": "device_type",
    "asset_no": "asset_no",
    "vendor": "vendor",
    "model": "model",
    "management_ip": "management_ip",
    "mac_address": "mac_address",
    "serial_number": "serial_number",
    "software_version": "software_version",
    "site": "site",
    "room": "room",
    "location": "location",
    "status": "status",
    "credential_name": "credential_name",
    "protocol": "protocol",
    "port": "port",
    "username": "username",
    "password": "password",
    "credential_priority": "credential_priority",
    "notes": "notes",
}

VALID_DEVICE_TYPES = {
    "switch": "交换机",
    "router": "路由器",
    "firewall": "防火墙",
    "server": "服务器",
    "wireless_ap": "无线 AP",
    "access": "接入交换机",
    "other": "其他设备",
}

VALID_STATUSES = {"online", "offline", "unknown", "maintenance"}

VALID_PROTOCOLS = {"ssh", "telnet"}

# 凭据默认端口
DEFAULT_PORTS = {"ssh": 22, "telnet": 23}

MAX_IMPORT_ROWS = 2000


def _normalize_header(raw: str) -> str:
    """把列名归一化：去空白、去 BOM、转小写。"""
    return (raw or "").replace("﻿", "").strip().lower()


def _resolve_key(header: str) -> str | None:
    """把表头映射成内部字段键；中文列名与英文列名都支持。"""
    key = _normalize_header(header)
    if not key:
        return None
    if key in _COLUMN_KEYS:
        return _COLUMN_KEYS[key]
    if key in _ENGLISH_KEYS:
        return _ENGLISH_KEYS[key]
    # 兼容 "设备名称*" / "管理IP地址" 这类带后缀或近义写法
    trimmed = key.rstrip("*：: ")
    if trimmed in _COLUMN_KEYS:
        return _COLUMN_KEYS[trimmed]
    if trimmed in _ENGLISH_KEYS:
        return _ENGLISH_KEYS[trimmed]
    for cn, field_key, _desc, _req in COLUMNS:
        if trimmed == cn.lower():
            return field_key
    return None


def build_template() -> str:
    """生成 CSV 模板（表头 + 一行示例）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([cn for cn, _k, _d, _r in COLUMNS])
    writer.writerow([
        "大连核心交换机", "switch", "ASSET-001", "华为", "S5720-28X",
        "192.168.210.2", "00:11:22:33:44:55", "SN123456", "V200R021",
        "总部机房", "A栋核心机房", "A栋3层", "online",
        "管理员", "ssh", "22", "admin", "示例密码", "100", "示例行，导入前请删除",
    ])
    return buffer.getvalue()


def _decode_upload(raw: bytes) -> str:
    """解码上传内容：优先 UTF-8（含 BOM），失败回退 GBK。"""
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ConflictError("文件编码无法识别，请另存为 UTF-8 或 GBK 编码的 CSV")


def parse_rows(raw: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    """解析 CSV 为行字典列表。

    返回 ``(行列表, 表头错误列表)``。表头缺少必需列时，错误列表非空且行列表为空。
    """
    text = _decode_upload(raw)
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ConflictError("CSV 文件为空，没有表头行")

    mapping: dict[int, str] = {}
    unknown_headers: list[str] = []
    for idx, col in enumerate(header):
        key = _resolve_key(col)
        if key is None:
            if (col or "").strip():
                unknown_headers.append(col.strip())
            continue
        mapping[idx] = key

    header_errors: list[str] = []
    missing = [cn for cn, key, _d, req in COLUMNS if req and key not in mapping.values()]
    if missing:
        header_errors.append(f"缺少必需列：{'、'.join(missing)}")
    if unknown_headers:
        header_errors.append(f"已忽略无法识别的列：{'、'.join(unknown_headers)}")
    if header_errors and missing:
        return [], header_errors

    rows: list[dict[str, Any]] = []
    for line_no, raw_row in enumerate(reader, start=2):
        if not any((cell or "").strip() for cell in raw_row):
            continue  # 跳过空行
        row: dict[str, Any] = {"_line": line_no}
        for idx, cell in enumerate(raw_row):
            key = mapping.get(idx)
            if key is None:
                continue
            value = (cell or "").strip()
            if value:
                row[key] = value
        rows.append(row)
    return rows, header_errors


def _get_site(db: Session, name: str, create_refs: bool) -> Site | None:
    site = db.scalar(select(Site).where(Site.name == name))
    if site is not None:
        return site
    if not create_refs:
        return None
    site = Site(name=name, code=None, description=None)
    db.add(site)
    db.flush()
    return site


def _get_room(db: Session, site_id: int, name: str, create_refs: bool) -> Room | None:
    room = db.scalar(select(Room).where(Room.site_id == site_id, Room.name == name))
    if room is not None:
        return room
    if not create_refs:
        return None
    room = Room(site_id=site_id, name=name, code=None, description=None)
    db.add(room)
    db.flush()
    return room


def _get_model(
    db: Session, vendor: str | None, model: str | None, device_type: str, create_refs: bool
) -> DeviceModel | None:
    if not model:
        return None
    vendor_key = vendor or "未知厂商"
    row = db.scalar(
        select(DeviceModel).where(DeviceModel.vendor == vendor_key, DeviceModel.model == model)
    )
    if row is not None:
        return row
    if not create_refs:
        return None
    row = DeviceModel(
        vendor=vendor_key, model=model, device_type=device_type, cli_type="generic"
    )
    db.add(row)
    db.flush()
    return row


def _normalize_device_type(raw: str | None) -> str | None:
    """归一化设备类型；兼容中文名与常见别名。"""
    if not raw:
        return None
    value = raw.strip().lower()
    if value in VALID_DEVICE_TYPES:
        return value
    aliases = {
        "交换机": "switch", "核心交换机": "switch", "接入交换机": "access",
        "路由器": "router", "防火墙": "firewall", "服务器": "server",
        "无线ap": "wireless_ap", "ap": "wireless_ap", "无线": "wireless_ap",
        "其它": "other", "其他": "other",
    }
    return aliases.get(value, aliases.get(raw.strip(), None))


def validate_row(row: dict[str, Any]) -> list[str]:
    """校验单行的字段合法性，返回错误列表（空列表表示通过）。"""
    errors: list[str] = []
    if not row.get("name"):
        errors.append("设备名称为空")
    device_type = row.get("device_type")
    if not device_type:
        errors.append("设备类型为空")
    elif _normalize_device_type(device_type) is None:
        errors.append(
            f"设备类型「{device_type}」无效，可选：{'、'.join(sorted(VALID_DEVICE_TYPES))}"
        )
    protocol = row.get("protocol")
    if protocol and protocol.lower() not in VALID_PROTOCOLS:
        errors.append(f"协议「{protocol}」无效，只支持 ssh / telnet")
    port = row.get("port")
    if port:
        try:
            port_value = int(port)
        except ValueError:
            errors.append(f"端口「{port}」不是数字")
        else:
            if not (1 <= port_value <= 65535):
                errors.append(f"端口「{port}」超出 1-65535 范围")
    status = row.get("status")
    if status and status.lower() not in VALID_STATUSES:
        errors.append(
            f"设备状态「{status}」无效，可选：{'、'.join(sorted(VALID_STATUSES))}"
        )
    mgmt_ip = row.get("management_ip")
    if mgmt_ip:
        import ipaddress

        try:
            ipaddress.ip_address(mgmt_ip.split("/")[0])
        except ValueError:
            errors.append(f"管理 IP「{mgmt_ip}」不是合法 IP 地址")
    # 凭据完整性：填了用户名或密码其一即视为要建凭据，两者必须齐全
    username = row.get("username")
    password = row.get("password")
    if (username or password) and not (username and password):
        errors.append("凭据的用户名与密码需同时填写")
    return errors


def import_devices(
    db: Session,
    rows: list[dict[str, Any]],
    *,
    update_existing: bool = False,
    create_refs: bool = True,
    import_credentials: bool = True,
) -> dict[str, Any]:
    """执行批量导入，返回逐行结果与汇总。

    结果结构::

        {
          "total": 行数,
          "created": 新建设备数,
          "updated": 更新设备数,
          "skipped": 跳过数,
          "failed": 失败数,
          "credentials_created": 新建凭据数,
          "rows": [{line, name, action, device_id, credential_id, message}],
        }
    """
    if len(rows) > MAX_IMPORT_ROWS:
        raise ConflictError(f"单次最多导入 {MAX_IMPORT_ROWS} 行，当前 {len(rows)} 行")

    results: list[dict[str, Any]] = []
    created = updated = skipped = failed = credentials_created = 0

    for row in rows:
        line = row.get("_line", 0)
        name = row.get("name", "")
        errors = validate_row(row)
        if errors:
            failed += 1
            results.append({
                "line": line, "name": name, "action": "failed",
                "device_id": None, "credential_id": None,
                "message": "；".join(errors),
            })
            continue

        try:
            device_type = _normalize_device_type(row.get("device_type")) or "other"
            asset_no = row.get("asset_no")
            status = (row.get("status") or "unknown").lower()

            # 站点 / 机房 / 型号
            site_id = room_id = model_id = None
            if row.get("site"):
                site = _get_site(db, row["site"], create_refs)
                if site is None:
                    raise ConflictError(f"站点「{row['site']}」不存在，且未开启自动创建")
                site_id = site.id
            if row.get("room"):
                if site_id is None:
                    raise ConflictError("填写机房时必须同时填写站点")
                room = _get_room(db, site_id, row["room"], create_refs)
                if room is None:
                    raise ConflictError(f"机房「{row['room']}」不存在，且未开启自动创建")
                room_id = room.id
            model = _get_model(db, row.get("vendor"), row.get("model"), device_type, create_refs)
            if model is not None:
                model_id = model.id

            # 查重：优先按资产编号，其次按设备名
            existing = None
            if asset_no:
                existing = db.scalar(select(Device).where(Device.asset_no == asset_no))
            if existing is None:
                existing = db.scalar(select(Device).where(Device.name == name))

            if existing is not None and not update_existing:
                skipped += 1
                reason = f"设备已存在（资产编号 {existing.asset_no or '-'}）"
                results.append({
                    "line": line, "name": name, "action": "skipped",
                    "device_id": existing.id, "credential_id": None,
                    "message": reason + "，如需覆盖请勾选「更新已存在设备」",
                })
                continue

            if existing is not None:
                existing.name = name
                existing.device_type = device_type
                existing.management_ip = row.get("management_ip", existing.management_ip)
                existing.mac_address = row.get("mac_address", existing.mac_address)
                existing.serial_number = row.get("serial_number", existing.serial_number)
                existing.software_version = row.get("software_version", existing.software_version)
                existing.vendor = row.get("vendor", existing.vendor)
                existing.location = row.get("location", existing.location)
                existing.notes = row.get("notes", existing.notes)
                existing.status = status
                if asset_no:
                    existing.asset_no = asset_no
                if model_id:
                    existing.model_id = model_id
                if site_id:
                    existing.site_id = site_id
                if room_id:
                    existing.room_id = room_id
                db.flush()
                device = existing
                updated += 1
                action = "updated"
            else:
                device = Device(
                    name=name,
                    asset_no=asset_no,
                    device_type=device_type,
                    vendor=row.get("vendor"),
                    model_id=model_id,
                    management_ip=row.get("management_ip"),
                    mac_address=row.get("mac_address"),
                    serial_number=row.get("serial_number"),
                    software_version=row.get("software_version"),
                    site_id=site_id,
                    room_id=room_id,
                    location=row.get("location"),
                    status=status,
                    notes=row.get("notes"),
                )
                db.add(device)
                db.flush()
                created += 1
                action = "created"

            # 凭据
            credential_id = None
            message_parts: list[str] = []
            if import_credentials and row.get("username") and row.get("password"):
                credential_id = _upsert_credential(db, device, row)
                if credential_id:
                    credentials_created += 1
                    message_parts.append("已创建登录凭据")

            results.append({
                "line": line, "name": name, "action": action,
                "device_id": device.id, "credential_id": credential_id,
                "message": "；".join(message_parts) or (
                    "已创建" if action == "created" else "已更新"
                ),
            })
        except Exception as exc:
            failed += 1
            results.append({
                "line": line, "name": name, "action": "failed",
                "device_id": None, "credential_id": None,
                "message": str(exc),
            })

    return {
        "total": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
        "credentials_created": credentials_created,
        "rows": results,
    }


def _upsert_credential(db: Session, device: Device, row: dict[str, Any]) -> int | None:
    """为设备创建或更新登录凭据；密码经凭据保险库加密后入库。"""
    protocol = (row.get("protocol") or "ssh").lower()
    name = row.get("credential_name") or "默认凭据"
    port_raw = row.get("port")
    port = int(port_raw) if port_raw else DEFAULT_PORTS[protocol]
    priority_raw = row.get("credential_priority")
    priority = int(priority_raw) if priority_raw else 100

    try:
        ciphertext, nonce, key_source = credential_vault.encrypt_secret(row["password"])
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(f"凭据加密失败：{exc}") from exc

    credential = db.scalar(
        select(DeviceCredential).where(
            DeviceCredential.device_id == device.id, DeviceCredential.name == name
        )
    )
    if credential is None:
        credential = DeviceCredential(
            device_id=device.id,
            name=name,
            username=row["username"],
            auth_type="password",
            protocol=protocol,
            port=port,
            priority=priority,
            enabled=True,
            secret_ciphertext=ciphertext,
            secret_nonce=nonce,
            key_source=key_source,
        )
        db.add(credential)
    else:
        credential.username = row["username"]
        credential.protocol = protocol
        credential.port = port
        credential.priority = priority
        credential.enabled = True
        credential.secret_ciphertext = ciphertext
        credential.secret_nonce = nonce
        credential.key_source = key_source
    db.flush()
    return credential.id


def list_device_credential_names(db: Session, device_id: int) -> list[str]:
    """列出某设备已有的凭据名（导入校验用）。"""
    return list(
        db.scalars(
            select(DeviceCredential.name).where(DeviceCredential.device_id == device_id)
        )
    )


__all__ = [
    "COLUMNS",
    "DEFAULT_PORTS",
    "MAX_IMPORT_ROWS",
    "VALID_DEVICE_TYPES",
    "VALID_PROTOCOLS",
    "VALID_STATUSES",
    "build_template",
    "import_devices",
    "list_device_credential_names",
    "parse_rows",
    "validate_row",
]
