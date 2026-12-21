"""ARP 表 IP 在线探测服务。

**采集通道只读约束**：本模块复用 :mod:`app.services.collector_service` 的
执行入口，命令必须通过 :func:`app.services.safe_command.ensure_read_only_command`
校验——只允许 ``display`` / ``show`` 开头的查询命令，绝不改写设备配置。

工作方式：
1. 按配置范围选取探测设备：``device`` 只用指定设备，``all`` 用全部设备。
2. 每台设备单独解析凭据并登录，执行 ARP 查询命令（默认 ``display arp``）。
3. 解析 ARP 表，得到「IP → MAC」观测结果。
4. 与 IPAM 台账（``ip_addresses``）匹配：
   - 任一设备观测到 → 标记 ``online``；
   - 有同网段设备参与探测但都未观测到 → 标记 ``offline``；
   - 没有设备覆盖该网段 → 保持 ``unknown``；
   - 未登记在台账但被观测到 → 若命中已有 ``ip_prefixes``，按保守口径登记为
     ``used`` 地址（用途标记 ARP 探测发现）；无匹配网段则只保留明细并跳过。
5. 探测结果写入 ``arp_probe_records``（保留来源设备）并更新配置统计。
6. 手动/定时执行默认把观测明细应用到 IPAM；服务层直接调用可关闭该行为，
   便于只做解析/判定测试。

判定「离线」的边界：ARP 表只反映设备本地二层可达的邻居。若某个 IP 所属网段
与所有探测设备都不在同一网段，则这些设备根本不会学到它的 ARP 项，此时把台账
里的其它网段 IP 全部标成离线会产生大量误判。因此**只有被同网段探测设备覆盖、
且所有覆盖设备都未观测到的 IP 才会被判定为 offline**，其余保持 ``unknown``。
全量模式下单台设备失败只记入该设备的错误，不影响其它设备的观测结果。
"""
from __future__ import annotations

import ipaddress
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device, DeviceCredential
from app.models.network import ArpProbeConfig, ArpProbeRecord, IpAddress, IpPrefix
from app.services import collector_service, safe_command

# ARP 表行解析：IP 地址 + MAC 地址。
# MAC 在不同厂商的输出里有多种写法，都需覆盖：
#   - 冒号六段：aa:bb:cc:dd:ee:ff
#   - 短横六段：aa-bb-cc-dd-ee-ff
#   - 点分四段：00e0.fc12.3456（思科）
#   - 短横四段：00e0-fc12-3456（华为 / 华三）
#   - 紧凑十二位：00e0fc123456
# 各厂商的列顺序并不一致（思科在 IP 与 MAC 之间还有「Age」列），
# 因此解析策略是「先在行内定位 IP，再在 IP 之后的文本中查找 MAC 令牌」。
IP_TOKEN_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
MAC_TOKEN_RE = re.compile(
    r"(?<![0-9A-Za-z\-.:])("
    r"(?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}"
    r"|(?:[0-9A-Fa-f]{4}[\.\-]){2}[0-9A-Fa-f]{4}"
    r"|[0-9A-Fa-f]{12}"
    r")(?![0-9A-Za-z\-.:])"
)

MAC_SEP_RE = re.compile(r"[^0-9a-fA-F]")

ONLINE = "online"
OFFLINE = "offline"
UNKNOWN = "unknown"

SCOPE_DEVICE = "device"
SCOPE_ALL = "all"


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_mac(mac: str) -> str:
    return MAC_SEP_RE.sub("", mac).lower()


def _pretty_mac(mac: str) -> str:
    value = _normalize_mac(mac)
    if len(value) != 12:
        return mac.strip().lower()
    return ":".join(value[i:i + 2] for i in range(0, 12, 2))


def parse_arp_entries(output: str) -> list[dict[str, str]]:
    """从 ARP 表输出中解析出 ``[{ip, mac, raw}]``。

    华为 / 华三的 ARP 表形如::

        IP ADDRESS      MAC ADDRESS     EXPIRE(M) TYPE  INTERFACE
        192.168.1.1    00e0-fc12-3456  20         D-0   GE0/0/1

    思科的 ``show ip arp`` 在 IP 与 MAC 之间还有一列 Age，因此不能假定
    「IP 后紧跟 MAC」；改为先定位 IP，再从 IP 之后的文本中取第一个 MAC 令牌。
    """
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for line in output.splitlines():
        ip_match = IP_TOKEN_RE.search(line)
        if not ip_match:
            continue
        try:
            parsed = ipaddress.ip_address(ip_match.group(0))
        except ValueError:
            continue
        mac_match = MAC_TOKEN_RE.search(line[ip_match.end():])
        if not mac_match:
            # 没有 MAC 的行（如表头、仅含 IP 的路由条目）不计入 ARP 观测
            continue
        ip = str(parsed)
        mac = _pretty_mac(mac_match.group(1))
        if ip in seen:
            # 同一 IP 出现多行时保留首次观测，避免重复计数
            continue
        seen.add(ip)
        entries.append({"ip": ip, "mac": mac, "raw": line.strip()})
    return entries


def _device_subnets(db: Session, device: Device) -> list[ipaddress._BaseNetwork]:
    """取探测设备的直连网段（按管理 IP 与已登记接口地址推导）。"""
    networks: list[ipaddress._BaseNetwork] = []
    seen: set[str] = set()

    def _add(addr: str | None) -> None:
        if not addr:
            return
        try:
            ip = ipaddress.ip_address(addr.split("/")[0])
        except ValueError:
            return
        # 用 /24 作为同网段判定口径：ARP 表本身不携带掩码，
        # 过细的掩码会把大量正常邻居判成跨网段而失去参考价值。
        net = ipaddress.ip_network(f"{ip}/24", strict=False)
        if str(net) not in seen:
            seen.add(str(net))
            networks.append(net)

    _add(device.management_ip)
    for iface in device.interfaces:
        _add(iface.ip_address)
    return networks


def _in_same_subnet(ip: str, networks: list[ipaddress._BaseNetwork]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in networks)


def default_arp_command(db: Session, device_id: int) -> str:
    """按设备 CLI 类型取默认 ARP 查询命令。"""
    cli_type = collector_service._cli_type_of(db, device_id)
    return collector_service._ARP_COMMAND_BY_CLI.get(
        cli_type, collector_service._ARP_COMMAND_BY_CLI["generic"]
    )


def _resolve_credential(db: Session, device_id: int, credential_id: int | None) -> DeviceCredential:
    """取探测凭据：优先用指定凭据，否则取该设备优先级最高的启用凭据。"""
    if credential_id:
        credential = db.get(DeviceCredential, credential_id)
        if credential is None:
            raise NotFoundError("探测凭据不存在")
        if credential.device_id != device_id:
            raise ConflictError("探测凭据不属于该设备")
        if not credential.enabled:
            raise ConflictError("探测凭据已禁用")
        return credential

    credential = db.scalar(
        select(DeviceCredential)
        .where(DeviceCredential.device_id == device_id, DeviceCredential.enabled.is_(True))
        .order_by(DeviceCredential.priority, DeviceCredential.id)
    )
    if credential is None:
        raise ConflictError("该设备没有可用的探测凭据")
    return credential


def _target_sites(config: ArpProbeConfig) -> set[int] | None:
    if not config.site_ids:
        return None
    try:
        data = json.loads(config.site_ids)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    return {int(x) for x in data if str(x).lstrip("-").isdigit()}


def scope_of(config: ArpProbeConfig) -> str:
    """读取配置范围；旧数据没有 scope 列时按「指定设备」处理。"""
    value = getattr(config, "scope", None) or SCOPE_DEVICE
    return value if value in (SCOPE_DEVICE, SCOPE_ALL) else SCOPE_DEVICE


def _candidate_devices(db: Session, config: ArpProbeConfig) -> list[Device]:
    if scope_of(config) == SCOPE_ALL:
        return list(db.scalars(select(Device).order_by(Device.id)))
    device = db.get(Device, config.device_id) if config.device_id else None
    if device is None:
        raise NotFoundError(f"探测设备不存在：{config.device_id}")
    return [device]


def _probe_one_device(
    db: Session,
    config: ArpProbeConfig,
    device: Device,
    *,
    timeout: int,
) -> dict[str, Any]:
    """登录单台设备读取 ARP 表，只返回观测数据，不写库。"""
    # 全量模式不能使用配置里的单设备凭据：凭据与设备绑定，必须逐台解析。
    credential_id = config.credential_id if scope_of(config) == SCOPE_DEVICE else None
    credential = _resolve_credential(db, device.id, credential_id)
    command = config.command or default_arp_command(db, device.id)
    command = safe_command.ensure_read_only_command(command, allow_empty=False)
    output = collector_service._ssh_execute(
        db, device.id, credential.id, command, timeout=timeout
    )
    return {
        "device_id": device.id,
        "device_name": device.name,
        "command": command,
        "entries": parse_arp_entries(output),
        "networks": _device_subnets(db, device),
        "error": None,
    }


def _best_prefix(address: str, prefixes: list[IpPrefix]) -> IpPrefix | None:
    """在已有网段里找最精确（掩码最长）的容纳网段；绝不新建网段。"""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    best: IpPrefix | None = None
    best_length = -1
    for prefix in prefixes:
        try:
            network = ipaddress.ip_network(prefix.cidr, strict=False)
        except ValueError:
            continue
        if network.version != ip.version or ip not in network:
            continue
        if network.prefixlen > best_length:
            best, best_length = prefix, network.prefixlen
    return best


def apply_probe_records(db: Session, records: list[ArpProbeRecord]) -> dict[str, int]:
    """把 ARP 明细登记到 IPAM 台账，并回填明细的 ``ip_address_id``。

    同一地址被多台设备观测时只建一条台账记录，取最近一次探测的 MAC
    作为证据。已存在的地址只补充在线状态/MAC/探测时间，不改动用途、设备
    归属等人工维护字段。
    """
    empty = {"total": 0, "linked": 0, "created": 0, "updated": 0, "skipped_no_prefix": 0}
    if not records:
        return empty

    by_address: dict[str, list[ArpProbeRecord]] = defaultdict(list)
    for record in records:
        if record.address:
            by_address[record.address].append(record)
    if not by_address:
        return empty

    prefixes = list(db.scalars(select(IpPrefix)))
    existing = {row.address: row for row in db.scalars(select(IpAddress))}
    created_rows: list[IpAddress] = []
    pending: list[tuple[str, IpAddress]] = []
    created = 0
    updated = 0
    skipped = 0

    for address, rows in by_address.items():
        latest = max(rows, key=lambda item: item.probed_at or "")
        ip_row = existing.get(address)
        if ip_row is None:
            prefix = _best_prefix(address, prefixes)
            if prefix is None:
                skipped += 1
                continue
            ip = ipaddress.ip_address(address)
            source = f"#{latest.device_id}" if latest.device_id else "未记录"
            ip_row = IpAddress(
                prefix_id=prefix.id,
                address=str(ip),
                version=ip.version,
                status="used",
                site_id=prefix.site_id,
                vlan_id=prefix.vlan_id,
                vrf_id=prefix.vrf_id,
                purpose="ARP 探测发现",
                notes=(
                    f"由 ARP 探测自动登记；MAC {latest.mac_address or '-'}；"
                    f"来源设备 {source}；探测时间 {latest.probed_at}"
                ),
                online_status=ONLINE,
                last_probe_at=latest.probed_at,
                last_probe_mac=latest.mac_address,
            )
            db.add(ip_row)
            created_rows.append(ip_row)
            existing[address] = ip_row
            created += 1
        else:
            changed = False
            if ip_row.online_status != ONLINE:
                ip_row.online_status = ONLINE
                changed = True
            if latest.mac_address and ip_row.last_probe_mac != latest.mac_address:
                ip_row.last_probe_mac = latest.mac_address
                changed = True
            if not ip_row.last_probe_at or (latest.probed_at or "") > ip_row.last_probe_at:
                ip_row.last_probe_at = latest.probed_at
                changed = True
            if changed:
                updated += 1
        pending.append((address, ip_row))

    if created_rows:
        db.flush()
    for address, ip_row in pending:
        for record in by_address[address]:
            record.ip_address_id = ip_row.id
    db.flush()
    return {
        "total": len(by_address),
        "linked": len(pending),
        "created": created,
        "updated": updated,
        "skipped_no_prefix": skipped,
    }


def records_for_config(db: Session, config_id: int) -> list[ArpProbeRecord]:
    """取某配置的全量探测明细，供历史结果补登记到 IPAM。"""
    return list(db.scalars(
        select(ArpProbeRecord)
        .where(ArpProbeRecord.config_id == config_id)
        .order_by(ArpProbeRecord.id)
    ))


def run_probe(
    db: Session,
    config: ArpProbeConfig,
    *,
    timeout: int = 30,
    apply_to_ipam: bool = False,
) -> dict[str, Any]:
    """执行一次 ARP 探测，聚合各设备观测后更新台账与明细。

    指定设备模式保持原有语义：任何失败直接抛出，由调用方记为失败。
    全量设备模式逐台探测、失败隔离；只要有一台成功就落库并返回汇总。
    ``apply_to_ipam`` 由 API/调度器打开，把未登记观测自动补入已有网段。
    """
    scope = scope_of(config)
    probed_at = _now_text()
    target_sites = _target_sites(config)

    # 非法命令在连接任何设备之前就被拦下，避免全量模式下半途下发写命令。
    if config.command:
        safe_command.ensure_read_only_command(config.command, allow_empty=False)

    devices = _candidate_devices(db, config)
    if not devices:
        message = "没有可探测的设备"
        config.last_run_at = probed_at
        config.last_status = "failed"
        config.last_message = message
        config.last_online_count = 0
        config.last_total_count = 0
        db.flush()
        raise ConflictError(message)

    device_results: list[dict[str, Any]] = []
    for device in devices:
        try:
            device_results.append(
                _probe_one_device(db, config, device, timeout=timeout)
            )
        except Exception as exc:
            if scope == SCOPE_DEVICE:
                raise
            # 网络/认证失败不应回滚调用方尚未提交的数据；只有数据库会话
            # 真的进入失败状态时才清理，避免一台设备拖垮整批结果。
            if isinstance(exc, SQLAlchemyError):
                db.rollback()
            device_results.append({
                "device_id": device.id,
                "device_name": device.name,
                "command": config.command or "按设备类型自动选择",
                "entries": [],
                "networks": [],
                "error": str(exc),
            })

    successful = [item for item in device_results if item["error"] is None]
    failed = [item for item in device_results if item["error"] is not None]
    if not successful:
        detail = "；".join(
            f"设备 #{item['device_id']}：{item['error']}" for item in failed[:3]
        )
        message = f"全量 ARP 探测失败（{len(failed)} 台均失败）{detail}"[:255]
        config.last_run_at = probed_at
        config.last_status = "failed"
        config.last_message = message
        config.last_online_count = 0
        config.last_total_count = 0
        db.flush()
        raise ConflictError(message)

    # 先聚合观测，再一次性写库：任一设备失败都不会回滚已成功设备的观测。
    # 同一 IP 被多台设备观测时只保留一条记录，来源设备合并到 device_ids。
    observed: dict[str, dict[str, Any]] = {}
    coverage: dict[str, int] = {}
    query = select(IpAddress)
    if target_sites:
        query = query.where(IpAddress.site_id.in_(target_sites))
    ledger = {a.address: a for a in db.scalars(query)}

    for item in successful:
        for entry in item["entries"]:
            current = observed.setdefault(entry["ip"], {
                "ip": entry["ip"],
                "mac": entry["mac"],
                "raw": entry["raw"],
                "device_ids": [],
            })
            if item["device_id"] not in current["device_ids"]:
                current["device_ids"].append(item["device_id"])
        for address in ledger:
            if _in_same_subnet(address, item["networks"]):
                coverage[address] = coverage.get(address, 0) + 1

    online_count = 0
    offline_count = 0
    unknown_count = 0
    updated = 0
    for address, row in ledger.items():
        observation = observed.get(address)
        if observation:
            new_status = ONLINE
            mac = observation["mac"]
            online_count += 1
        elif coverage.get(address, 0) > 0:
            # 有同网段设备参与探测且都没学到 → 可判定离线
            new_status = OFFLINE
            mac = None
            offline_count += 1
        else:
            new_status = UNKNOWN
            mac = None
            unknown_count += 1

        if row.online_status != new_status or row.last_probe_at != probed_at:
            updated += 1
        row.online_status = new_status
        row.last_probe_at = probed_at
        row.last_probe_mac = mac

    existing_rows = list(db.scalars(
        select(ArpProbeRecord).where(ArpProbeRecord.config_id == config.id)
    ))
    existing_records: dict[str, ArpProbeRecord] = {}
    for record in existing_rows:
        if record.address in existing_records:
            # 历史版本按采集设备逐条写入，下一次探测时顺带清理重复行。
            db.delete(record)
        else:
            existing_records[record.address] = record

    records: list[ArpProbeRecord] = []
    entries: list[dict[str, str]] = []
    for item in successful:
        entries.extend(item["entries"])
    for address, observation in observed.items():
        source_ids = sorted({int(value) for value in observation["device_ids"]})
        row = ledger.get(address)
        record = existing_records.get(address)
        if record is None:
            record = ArpProbeRecord(config_id=config.id, address=address)
        record.device_id = source_ids[0] if source_ids else None
        record.source_device_ids = json.dumps(source_ids)
        record.mac_address = observation["mac"]
        record.online_status = ONLINE
        record.ip_address_id = row.id if row else None
        record.probed_at = probed_at
        record.raw_line = observation["raw"][:500]
        records.append(record)
    if records:
        db.add_all(records)
    db.flush()

    unregistered = sum(1 for record in records if record.ip_address_id is None)
    ipam_apply = {
        "total": 0, "linked": 0, "created": 0, "updated": 0, "skipped_no_prefix": 0,
    }
    if apply_to_ipam:
        ipam_apply = apply_probe_records(db, records)
        online_count += ipam_apply["created"]

    message = f"探测到 {len(records)} 个 ARP 地址"
    if len(entries) != len(records):
        message += f"（原始观测 {len(entries)} 条，已合并多采集源）"
    if scope == SCOPE_ALL:
        message = (
            f"全量探测 {len(devices)} 台设备（成功 {len(successful)}，失败 {len(failed)}），"
            f"去重后观测 {len(records)} 个 ARP 地址"
        )
        if len(entries) != len(records):
            message += f"（原始观测 {len(entries)} 条，已合并多采集源）"
        if failed:
            message += "；失败：" + "；".join(
                f"设备 #{item['device_id']} {item['error']}" for item in failed[:3]
            )
    if apply_to_ipam and (ipam_apply["created"] or ipam_apply["skipped_no_prefix"]):
        message += (
            f"；IPAM 新增 {ipam_apply['created']} 个"
            f"（无匹配网段跳过 {ipam_apply['skipped_no_prefix']} 个）"
        )
    config.last_run_at = probed_at
    config.last_status = "success"
    config.last_message = message[:255]
    config.last_online_count = online_count
    config.last_total_count = len(records)
    db.flush()

    return {
        "scope": scope,
        "device_id": config.device_id,
        "command": successful[0]["command"],
        "total": len(records),
        "online": online_count,
        "offline": offline_count,
        "unknown": unknown_count,
        "updated": updated,
        "unregistered": unregistered,
        "ipam_created": ipam_apply["created"],
        "ipam_updated": ipam_apply["updated"],
        "ipam_skipped_no_prefix": ipam_apply["skipped_no_prefix"],
        "devices_total": len(devices),
        "devices_succeeded": len(successful),
        "devices_failed": len(failed),
        "device_results": [
            {
                "device_id": item["device_id"],
                "device_name": item["device_name"],
                "command": item["command"],
                "total": len(item["entries"]),
                "error": item["error"],
            }
            for item in device_results
        ],
        "entries": entries,
    }


def list_configs(db: Session) -> list[ArpProbeConfig]:
    return list(db.scalars(select(ArpProbeConfig).order_by(ArpProbeConfig.id)))


def get_config(db: Session, config_id: int) -> ArpProbeConfig:
    config = db.get(ArpProbeConfig, config_id)
    if config is None:
        raise NotFoundError(f"探测配置不存在：{config_id}")
    return config


def create_config(db: Session, payload) -> ArpProbeConfig:
    scope = getattr(payload, "scope", None) or SCOPE_DEVICE
    if scope not in (SCOPE_DEVICE, SCOPE_ALL):
        raise ConflictError("探测范围只能是 device 或 all")
    data = payload.model_dump()
    data["scope"] = scope
    site_ids = data.pop("site_ids", None)

    if scope == SCOPE_ALL:
        # 凭据与设备绑定，不能把一台设备的凭据套用到全部设备。
        data["device_id"] = None
        data["credential_id"] = None
    else:
        device_id = data.get("device_id")
        if not device_id:
            raise ConflictError("指定设备模式必须选择探测设备")
        if db.get(Device, device_id) is None:
            raise NotFoundError(f"设备不存在：{device_id}")
        if data.get("credential_id"):
            credential = db.get(DeviceCredential, data["credential_id"])
            if credential is None:
                raise NotFoundError("凭据不存在")
            if credential.device_id != device_id:
                raise ConflictError("凭据不属于该设备")

    config = ArpProbeConfig(
        **data,
        site_ids=json.dumps(site_ids) if site_ids else None,
    )
    db.add(config)
    db.flush()
    return config


def update_config(db: Session, config_id: int, payload) -> ArpProbeConfig:
    config = get_config(db, config_id)
    data = payload.model_dump(exclude_unset=True)
    scope = data.get("scope", scope_of(config))
    if scope not in (SCOPE_DEVICE, SCOPE_ALL):
        raise ConflictError("探测范围只能是 device 或 all")

    if scope == SCOPE_ALL:
        config.scope = SCOPE_ALL
        config.device_id = None
        config.credential_id = None
    else:
        device_id = data.get("device_id", config.device_id)
        if not device_id:
            raise ConflictError("指定设备模式必须选择探测设备")
        if device_id != config.device_id:
            if db.get(Device, device_id) is None:
                raise NotFoundError(f"设备不存在：{device_id}")
            config.device_id = device_id
        config.scope = SCOPE_DEVICE
        if "credential_id" in data:
            credential_id = data["credential_id"]
            if credential_id:
                credential = db.get(DeviceCredential, credential_id)
                if credential is None:
                    raise NotFoundError("凭据不存在")
                if credential.device_id != config.device_id:
                    raise ConflictError("凭据不属于该设备")
            config.credential_id = credential_id

    if "site_ids" in data:
        site_ids = data["site_ids"]
        config.site_ids = json.dumps(site_ids) if site_ids else None
    for key in ("name", "command", "interval_minutes", "enabled"):
        if key in data and data[key] is not None:
            setattr(config, key, data[key])
    db.flush()
    return config


def delete_config(db: Session, config_id: int) -> None:
    config = get_config(db, config_id)
    db.delete(config)
    db.flush()


def due_configs(db: Session, now: datetime | None = None) -> list[ArpProbeConfig]:
    """返回到期需要执行的探测配置。

    以「上次执行时间 + 周期」判定；从未执行过的配置视为立即到期。
    """
    now = now or datetime.now(timezone.utc)
    now_text = now.isoformat()
    result: list[ArpProbeConfig] = []
    for config in db.scalars(select(ArpProbeConfig).where(ArpProbeConfig.enabled.is_(True))):
        if not config.last_run_at:
            result.append(config)
            continue
        try:
            last = datetime.fromisoformat(config.last_run_at)
        except ValueError:
            result.append(config)
            continue
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if (now - last).total_seconds() >= config.interval_minutes * 60:
            result.append(config)
    _ = now_text
    return result


def clear_probe_records(db: Session, config_id: int) -> int:
    """清理某配置的历史探测明细（保留 IP 台账上的最新状态）。"""
    config = get_config(db, config_id)
    rows = list(db.scalars(select(ArpProbeRecord).where(ArpProbeRecord.config_id == config.id)))
    for row in rows:
        db.delete(row)
    db.flush()
    return len(rows)


def list_records(
    db: Session, *, config_id: int | None = None, limit: int = 200
) -> list[ArpProbeRecord]:
    query = select(ArpProbeRecord).order_by(ArpProbeRecord.id.desc()).limit(limit)
    if config_id is not None:
        query = query.where(ArpProbeRecord.config_id == config_id)
    return list(db.scalars(query))


def search_records(
    db: Session,
    *,
    config_id: int,
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
) -> tuple[int, list[ArpProbeRecord]]:
    """按配置分页查询 ARP 明细，支持 IP / MAC / 原始行关键字。"""
    filters = [ArpProbeRecord.config_id == config_id]
    text = (keyword or "").strip()
    if text:
        like = f"%{text}%"
        filters.append(or_(
            ArpProbeRecord.address.like(like),
            ArpProbeRecord.mac_address.like(like),
            ArpProbeRecord.raw_line.like(like),
        ))
    total = db.scalar(
        select(func.count()).select_from(ArpProbeRecord).where(*filters)
    ) or 0
    rows = list(db.scalars(
        select(ArpProbeRecord)
        .where(*filters)
        .order_by(ArpProbeRecord.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ))
    return int(total), rows


def record_source_ids(record: ArpProbeRecord) -> list[int]:
    """读取记录的采集源设备 ID；旧数据回退到单设备字段。"""
    ids: list[int] = []
    if record.source_device_ids:
        try:
            raw = json.loads(record.source_device_ids)
        except (TypeError, ValueError):
            raw = None
        if isinstance(raw, list):
            for value in raw:
                try:
                    ids.append(int(value))
                except (TypeError, ValueError):
                    continue
    if not ids and record.device_id is not None:
        ids.append(record.device_id)
    return sorted(set(ids))


def allocation_hints(db: Session, prefix_id: int | None = None) -> dict[str, Any]:
    """给 IP 分配决策用的在线状况摘要。

    返回各状态的地址数量，以及「台账显示空闲但实际在线」这类需要人工确认的
    地址清单——这类地址往往是已被占用但未登记的 IP，自动分配时应避开。
    """
    query = select(IpAddress)
    if prefix_id is not None:
        query = query.where(IpAddress.prefix_id == prefix_id)
    rows = list(db.scalars(query))

    counts = {ONLINE: 0, OFFLINE: 0, UNKNOWN: 0}
    occupied: list[dict[str, Any]] = []
    for row in rows:
        status = row.online_status or UNKNOWN
        if status in counts:
            counts[status] += 1
        if row.status in ("available",) and status == ONLINE:
            occupied.append({
                "id": row.id,
                "address": row.address,
                "prefix_id": row.prefix_id,
                "mac": row.last_probe_mac,
                "last_probe_at": row.last_probe_at,
            })
    return {
        "total": len(rows),
        "counts": counts,
        "occupied_but_available": occupied,
    }


def occupied_addresses(db: Session, prefix_id: int | None = None) -> set[str]:
    """返回「在线但台账为空闲」的地址集合——自动分配时应避开这些地址。"""
    hints = allocation_hints(db, prefix_id)
    return {item["address"] for item in hints["occupied_but_available"]}


__all__ = [
    "IP_TOKEN_RE",
    "MAC_TOKEN_RE",
    "OFFLINE",
    "ONLINE",
    "SCOPE_ALL",
    "SCOPE_DEVICE",
    "UNKNOWN",
    "allocation_hints",
    "apply_probe_records",
    "clear_probe_records",
    "create_config",
    "delete_config",
    "default_arp_command",
    "delete_config",
    "due_configs",
    "get_config",
    "list_configs",
    "list_records",
    "occupied_addresses",
    "parse_arp_entries",
    "record_source_ids",
    "records_for_config",
    "run_probe",
    "search_records",
    "scope_of",
    "update_config",
]
