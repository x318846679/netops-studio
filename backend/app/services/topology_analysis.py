"""拓扑自动分析引擎：从采集到的配置推断线路关系与 IP 划分。

设计对标（全球专业实践）：
- **配置即事实**：分析只依据已采集的配置备份与接口台账，不臆造连接关系。
- **证据驱动**：每条推断都附带 ``evidence``（来自哪一行配置 / 哪个地址集合），
  人工确认时可据此核对，避免"看起来对"的错误连线。
- **三条独立的线路关系证据链**（越靠前越可靠）：

  1. **LLDP 邻居**：设备直接报告对端设备名与对端接口名，是最硬的证据；
  2. **静态路由下一跳**：``ip route-static ... <下一跳 IP>`` 表明本设备经由
     某个下一跳可达对端，若下一跳正是另一台设备的接口 IP，即可确认两台设备直连；
  3. **同网段互达**：两台设备的接口 IP 落在同一网段，属于同一二层广播域。

- **IP 划分来自三处**：
  - 接口上的 ``ip address``（真实占用）；
  - ``ip address-set`` 中的网段条目（策略引用的地址规划）；
  - ``ip route-static`` 的目的网段（路由规划的地址池）。

- **只出草稿不落库**：分析结果全部带 ``confidence`` 与 ``evidence``，
  由人工勾选确认后才写入拓扑与 IPAM，避免污染线上台账。
"""
from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.assets import Device, DeviceInterface
from app.models.network import DeviceConfigBackup
from app.services import interface_service

# 华为 / 华三 VRP：``ip route-static 192.168.168.0 255.255.255.0 192.168.210.1``
_ROUTE_STATIC_RE = re.compile(
    r"^ip\s+route-static\s+"
    r"(?P<dest>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\s+"
    r"(?P<mask>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"
    r"(?:\s+(?P<nexthop>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}))?"
    r"(?:\s+(?P<iface>\S+))?\s*$",
    re.MULTILINE,
)
# 华为 / 华三 VRP：``ip route-static 0.0.0.0 0.0.0.0 192.168.210.2``
_ROUTE_DEFAULT_RE = re.compile(
    r"^ip\s+route-static\s+0\.0\.0\.0\s+0\.0\.0\.0\s+"
    r"(?P<nexthop>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"
    r"(?:\s+(?P<iface>\S+))?\s*$",
    re.MULTILINE,
)
# 华为 / 华三 VRP：``ip address-set <名称> type object`` / `` address 0 192.168.210.0 mask 24``
_ADDR_SET_START_RE = re.compile(r"^ip\s+address-set\s+(?P<name>.+?)\s+type\s+object\s*$", re.MULTILINE)
_ADDR_SET_ENTRY_RE = re.compile(
    r"^\s*address\s+\d+\s+(?P<ip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\s+mask\s+(?P<mask>\d{1,2})\s*$"
)
# 华为 VRP：``network-scan target-ip 1 192.168.211.0 mask 24``
_SCAN_TARGET_RE = re.compile(
    r"^\s*target-ip\s+\d+\s+(?P<ip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\s+mask\s+(?P<mask>\d{1,2})\s*$"
)
# 华为 VRP：``firewall zone trust`` / `` add interface GigabitEthernet0/0/1``
_ZONE_START_RE = re.compile(r"^firewall\s+zone\s+(?P<name>\S+)\s*$", re.MULTILINE)
_ZONE_IFACE_RE = re.compile(r"^\s*add\s+interface\s+(?P<name>\S+)\s*$")
# 华为 VRP：``ip vpn-instance <名称>``
_VRF_RE = re.compile(r"^ip\s+vpn-instance\s+(?P<name>\S+)\s*$", re.MULTILINE)
# 华为 VRP：``ip binding vpn-instance <名称>``
_VRF_BIND_RE = re.compile(r"^\s*ip\s+binding\s+vpn-instance\s+(?P<name>\S+)\s*$")

# 接口描述中的「对端设备」线索，例如 ``to-access-sw-01`` / ``uplink-to-core``
# 注意：``to`` 后可能紧跟连字符（``to-access-sw-01``），因此分隔符必须消耗在
# ``to`` **之前**，否则 ``to`` 后的连字符会被并入设备名。
_DESC_PEER_RE = re.compile(
    r"(?:^|[\s_])"
    r"(?:to|uplink[-_]?to|connect(?:ed)?[-_]?to|peer[-_]?to)"
    r"[-_]?"
    r"(?P<peer>[A-Za-z0-9][A-Za-z0-9\-_.]*)",
    re.IGNORECASE,
)

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"


@dataclass
class DeviceFacts:
    """单台设备从配置中提取出的事实。"""

    device_id: int
    device_name: str
    management_ip: str | None = None
    site_id: int | None = None
    device_mac: str | None = None
    backup_id: int | None = None
    backup_version: int | None = None
    # 接口名 -> IP 地址
    interface_ips: dict[str, str] = field(default_factory=dict)
    # 接口名 -> MAC 地址
    interface_macs: dict[str, str] = field(default_factory=dict)
    # 接口名 -> 描述
    interface_descriptions: dict[str, str] = field(default_factory=dict)
    # 接口名 -> 安全域
    interface_zones: dict[str, str] = field(default_factory=dict)
    # 静态路由: (目的网段, 下一跳, 出接口)
    static_routes: list[dict[str, str]] = field(default_factory=list)
    # 网段集合名称 -> 网段列表
    address_sets: dict[str, list[str]] = field(default_factory=dict)
    # 全网段列表（含来源标注）
    subnets: list[dict[str, str]] = field(default_factory=list)
    vrfs: list[str] = field(default_factory=list)
    interface_vrfs: dict[str, str] = field(default_factory=dict)
    # LLDP 邻居：本端接口 -> 对端信息
    lldp_neighbors: list[dict[str, Any]] = field(default_factory=list)
    # 路由表条目
    routes: list[dict[str, str]] = field(default_factory=list)


@dataclass
class LinkCandidate:
    """一条待确认的线路关系。"""

    source_device_id: int
    source_device_name: str
    source_interface: str | None
    target_device_id: int | None
    target_device_name: str | None
    target_interface: str | None
    evidence: str
    confidence: str
    link_type: str = "physical"
    bandwidth: str | None = None

    def key(self) -> str:
        return f"{self.source_device_id}:{self.source_interface or '-'}->" \
               f"{self.target_device_id or '-'}:{self.target_interface or '-'}"


@dataclass
class PrefixCandidate:
    """一条待确认的 IP 网段划分。"""

    cidr: str
    source: str
    evidence: str
    confidence: str
    gateway: str | None = None
    site_id: int | None = None
    device_id: int | None = None
    interface_name: str | None = None
    address_set: str | None = None


def _mask_to_prefix(mask: str) -> int | None:
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen
    except ValueError:
        return None


def _to_cidr(ip: str, prefixlen: int) -> str | None:
    try:
        return str(ipaddress.ip_network(f"{ip}/{prefixlen}", strict=False))
    except ValueError:
        return None


def parse_device_facts(
    device: Device, config_text: str, backup: DeviceConfigBackup | None = None
) -> DeviceFacts:
    """从配置文本中提取单台设备的事实。"""
    facts = DeviceFacts(
        device_id=device.id,
        device_name=device.name,
        management_ip=device.management_ip,
        site_id=device.site_id,
        device_mac=device.mac_address,
        backup_id=backup.id if backup else None,
        backup_version=backup.version if backup else None,
    )

    # ---- 接口 IP / 描述 / 域 / VRF ----
    parsed = interface_service.parse_config_interfaces(config_text)
    for item in parsed:
        if item.ip_address and item.ip_address != "dhcp":
            facts.interface_ips[item.name] = item.ip_address
        if item.mac_address:
            facts.interface_macs[item.name] = item.mac_address
        if item.description:
            facts.interface_descriptions[item.name] = item.description

    lines = config_text.splitlines()
    current_zone: str | None = None
    current_vrf: str | None = None
    current_addr_set: str | None = None
    in_addr_set = False

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue

        # 顶格命令重置上下文
        if not line[:1].isspace():
            current_zone = None
            current_vrf = None
            current_addr_set = None
            in_addr_set = False

        zone_match = _ZONE_START_RE.match(stripped)
        if zone_match:
            current_zone = zone_match.group("name")
            continue
        vrf_match = _VRF_RE.match(stripped)
        if vrf_match:
            current_vrf = vrf_match.group("name")
            if current_vrf not in facts.vrfs:
                facts.vrfs.append(current_vrf)
            continue
        bind_match = _VRF_BIND_RE.match(stripped)
        if bind_match:
            current_vrf = bind_match.group("name")
            continue
        addr_set_match = _ADDR_SET_START_RE.match(stripped)
        if addr_set_match:
            current_addr_set = addr_set_match.group("name").strip()
            facts.address_sets.setdefault(current_addr_set, [])
            in_addr_set = True
            continue

        if in_addr_set and current_addr_set:
            entry_match = _ADDR_SET_ENTRY_RE.match(line)
            if entry_match:
                prefixlen = int(entry_match.group("mask"))
                cidr = _to_cidr(entry_match.group("ip"), prefixlen)
                if cidr:
                    facts.address_sets[current_addr_set].append(cidr)
                    facts.subnets.append({
                        "cidr": cidr,
                        "source": "address_set",
                        "detail": current_addr_set,
                    })
                continue
            if not line[:1].isspace():
                in_addr_set = False

        if current_zone:
            zone_iface = _ZONE_IFACE_RE.match(line)
            if zone_iface:
                facts.interface_zones[zone_iface.group("name")] = current_zone
                continue

        scan_match = _SCAN_TARGET_RE.match(line)
        if scan_match:
            prefixlen = int(scan_match.group("mask"))
            cidr = _to_cidr(scan_match.group("ip"), prefixlen)
            if cidr:
                facts.subnets.append({"cidr": cidr, "source": "network_scan", "detail": ""})
            continue

        route_match = _ROUTE_STATIC_RE.match(stripped)
        if route_match:
            mask = route_match.group("mask")
            prefixlen = _mask_to_prefix(mask)
            dest = route_match.group("dest")
            if prefixlen is not None:
                cidr = _to_cidr(dest, prefixlen)
                if cidr:
                    facts.static_routes.append({
                        "destination": cidr,
                        "next_hop": route_match.group("nexthop") or "",
                        "interface": route_match.group("iface") or "",
                    })
                    facts.subnets.append({
                        "cidr": cidr,
                        "source": "route",
                        "detail": f"ip route-static {dest} {mask}",
                    })
            continue
        default_match = _ROUTE_DEFAULT_RE.match(stripped)
        if default_match:
            facts.static_routes.append({
                "destination": "0.0.0.0/0",
                "next_hop": default_match.group("nexthop"),
                "interface": default_match.group("iface") or "",
            })
            # 默认路由不是网段划分，不计入 IP 划分候选
            continue

    # 接口所属 VRF：接口段落内的 ``ip binding vpn-instance``
    for item in parsed:
        pass
    for raw in lines:
        bind = _VRF_BIND_RE.match(raw)
        if bind:
            name = bind.group("name")
            if name not in facts.vrfs:
                facts.vrfs.append(name)

    # 接口 IP 也算作占用的网段
    for name, ip in facts.interface_ips.items():
        if "/" not in ip:
            continue
        try:
            network = ipaddress.ip_interface(ip).network
        except ValueError:
            continue
        facts.subnets.append({
            "cidr": str(network),
            "source": "interface",
            "detail": name,
        })
    return facts


def _ip_host(ip: str) -> str | None:
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None


def _ip_in_network(ip: str, cidr: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False


def _load_discovery_payloads(db: Session, device_ids: list[int]) -> dict[int, dict[str, Any]]:
    """读取每台设备最近一次「拓扑发现」采集结果，提供 LLDP 与路由证据。"""
    from app.models.network import CollectionResult

    payloads: dict[int, dict[str, Any]] = {}
    for device_id in device_ids:
        result = db.scalar(
            select(CollectionResult)
            .where(
                CollectionResult.device_id == device_id,
                CollectionResult.result_type == "discovery",
            )
            .order_by(CollectionResult.id.desc())
        )
        if result is None:
            continue
        try:
            payload = json.loads(result.payload)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            payloads[device_id] = payload
    return payloads


def collect_device_facts(db: Session, device_ids: list[int]) -> list[DeviceFacts]:
    """读取每台设备最新的配置备份并提取事实，并合并已采集的 LLDP / 路由数据。"""
    facts: list[DeviceFacts] = []
    discoveries = _load_discovery_payloads(db, device_ids)
    for device_id in device_ids:
        device = db.get(Device, device_id)
        if device is None:
            continue
        backup = db.scalar(
            select(DeviceConfigBackup)
            .where(DeviceConfigBackup.device_id == device_id)
            .order_by(DeviceConfigBackup.version.desc())
        )
        if backup is None:
            continue
        item = parse_device_facts(device, backup.config_text, backup)
        payload = discoveries.get(device_id)
        if payload:
            item.lldp_neighbors = payload.get("lldp_neighbors") or []
            item.routes = payload.get("routes") or []
        facts.append(item)
    return facts


# ---------- 线路关系推断 ----------

def _match_device_by_ip(facts_list: list[DeviceFacts], ip: str) -> tuple[DeviceFacts, str] | None:
    """找出持有该 IP 的设备与接口。"""
    host = _ip_host(ip)
    if host is None:
        return None
    for facts in facts_list:
        for name, addr in facts.interface_ips.items():
            if "/" not in addr:
                continue
            try:
                if str(ipaddress.ip_interface(addr).ip) == host:
                    return facts, name
            except ValueError:
                continue
    # 再按管理地址匹配
    for facts in facts_list:
        if facts.management_ip and _ip_host(facts.management_ip) == host:
            return facts, ""
    return None


def _normalize_name(value: str) -> str:
    """归一化设备名用于比对：去除空格、连字符、下划线等分隔符，保留字母数字与中文。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", value.lower())


def _match_device_by_name(facts_list: list[DeviceFacts], name: str) -> DeviceFacts | None:
    """按设备名匹配（忽略大小写与常见分隔符差异）。"""
    if not name:
        return None
    target = _normalize_name(name)
    if not target:
        return None
    for facts in facts_list:
        candidates = {
            _normalize_name(facts.device_name),
            _normalize_name(facts.management_ip or ""),
        }
        if target in candidates:
            return facts
    # 去掉常见前缀后再匹配：``access-sw-01`` -> ``sw01``。
    # 只在两边都是较短的 ASCII 标识时生效，避免「sw01」误配到中文名
    # （如「核心交换机-01」）——中文名归一化后仍含中文，不会被短标识命中。
    trimmed = re.sub(
        r"^(?:sw|switch|rt|router|fw|firewall|core|access|agg|edge)", "", target
    )
    if trimmed and trimmed != target and len(trimmed) >= 2:
        for facts in facts_list:
            candidate = _normalize_name(facts.device_name)
            if not candidate or len(candidate) > 24:
                continue
            if trimmed in candidate or candidate in trimmed:
                return facts
    return None


def _match_device_by_mac(facts_list: list[DeviceFacts], mac: str) -> DeviceFacts | None:
    """按 MAC 地址匹配对端设备。

    设备的 ``mac_address`` 与各接口的 MAC 都参与比对——LLDP 报告的 ChassisId
    就是对端设备某个接口的 MAC，这是设备未登记 SysName 时唯一可靠的匹配方式。
    """
    target = re.sub(r"[^0-9a-fA-F]", "", mac).lower()
    if len(target) != 12:
        return None
    for facts in facts_list:
        candidates = list(facts.interface_macs.values())
        if facts.device_mac:
            candidates.append(facts.device_mac)
        for candidate in candidates:
            if re.sub(r"[^0-9a-fA-F]", "", candidate).lower() == target:
                return facts
    return None


def infer_links(facts_list: list[DeviceFacts]) -> list[LinkCandidate]:
    """跨设备推断线路关系。

    三条证据链：LLDP 邻居 → 静态路由下一跳 → 同网段互达。

    **按设备对聚合**：同一对设备之间的多条证据（例如 LLDP 报告的物理接口
    与静态路由的逻辑出接口）描述的其实是同一条线路，若不聚合会在拓扑图上
    画出重复的平行连线。因此最终每对设备只产出一条线路，接口取证据最强
    的那一条，全部依据合并到 ``evidence`` 中供人工核对。
    """
    candidates: dict[str, LinkCandidate] = {}

    def add(candidate: LinkCandidate) -> None:
        if candidate.target_device_id is None:
            return
        if candidate.target_device_id == candidate.source_device_id:
            return
        key = candidate.key()
        existing = candidates.get(key)
        # 已有更高置信度的证据则不覆盖
        if existing and _rank(existing.confidence) >= _rank(candidate.confidence):
            return
        candidates[key] = candidate

    # ---- 证据链 0：LLDP 邻居（设备直接报告，最可靠） ----
    for facts in facts_list:
        for neighbor in facts.lldp_neighbors:
            local_iface = neighbor.get("local_interface") or ""
            remote_device = neighbor.get("remote_device") or ""
            remote_iface = neighbor.get("remote_interface") or ""
            remote_mac = neighbor.get("remote_mac") or ""
            target_facts = None
            if remote_device:
                target_facts = _match_device_by_name(facts_list, remote_device)
            if target_facts is None and remote_mac:
                target_facts = _match_device_by_mac(facts_list, remote_mac)
            if target_facts is None:
                continue
            add(LinkCandidate(
                source_device_id=facts.device_id,
                source_device_name=facts.device_name,
                source_interface=local_iface or None,
                target_device_id=target_facts.device_id,
                target_device_name=target_facts.device_name,
                target_interface=remote_iface or None,
                evidence=(
                    f"LLDP 邻居报告：{facts.device_name} 的 {local_iface} 连接到 "
                    f"{target_facts.device_name} 的 {remote_iface}"
                    + (f"（对端设备名 {remote_device}）" if remote_device else "")
                ),
                confidence=CONFIDENCE_HIGH,
            ))

    # ---- 证据链 1：接口描述里的对端线索 ----
    for facts in facts_list:
        for iface, description in facts.interface_descriptions.items():
            match = _DESC_PEER_RE.search(description)
            if match is None:
                continue
            peer = match.group("peer").strip(" -_")
            target_facts = _match_device_by_name(facts_list, peer)
            if target_facts is None:
                continue
            add(LinkCandidate(
                source_device_id=facts.device_id,
                source_device_name=facts.device_name,
                source_interface=iface,
                target_device_id=target_facts.device_id,
                target_device_name=target_facts.device_name,
                target_interface=None,
                evidence=f"接口「{iface}」描述为「{description}」，指向设备 {target_facts.device_name}",
                confidence=CONFIDENCE_MEDIUM,
            ))

    # ---- 证据链 2：静态路由下一跳 ----
    for facts in facts_list:
        for route in facts.static_routes:
            next_hop = route.get("next_hop") or ""
            if not next_hop or next_hop == "0.0.0.0":
                continue
            matched = _match_device_by_ip(facts_list, next_hop)
            if matched is None:
                continue
            target_facts, target_iface = matched
            add(LinkCandidate(
                source_device_id=facts.device_id,
                source_device_name=facts.device_name,
                source_interface=route.get("interface") or None,
                target_device_id=target_facts.device_id,
                target_device_name=target_facts.device_name,
                target_interface=target_iface or None,
                evidence=(
                    f"静态路由 {route['destination']} 的下一跳为 {next_hop}，"
                    f"该地址是设备 {target_facts.device_name}"
                    + (f" 的接口 {target_iface}" if target_iface else "")
                ),
                confidence=CONFIDENCE_HIGH,
            ))

    # ---- 证据链 3：同网段互达 ----
    for facts in facts_list:
        for iface, addr in facts.interface_ips.items():
            if "/" not in addr:
                continue
            try:
                network = ipaddress.ip_interface(addr).network
            except ValueError:
                continue
            for other in facts_list:
                if other.device_id == facts.device_id:
                    continue
                for other_iface, other_addr in other.interface_ips.items():
                    if "/" not in other_addr:
                        continue
                    try:
                        other_net = ipaddress.ip_interface(other_addr).network
                    except ValueError:
                        continue
                    if other_net != network:
                        continue
                    add(LinkCandidate(
                        source_device_id=facts.device_id,
                        source_device_name=facts.device_name,
                        source_interface=iface,
                        target_device_id=other.device_id,
                        target_device_name=other.device_name,
                        target_interface=other_iface,
                        evidence=(
                            f"接口 {iface}（{addr}）与 {other.device_name} 的接口 "
                            f"{other_iface}（{other_addr}）同属网段 {network}"
                        ),
                        confidence=CONFIDENCE_LOW,
                    ))
    return _merge_by_device_pair(list(candidates.values()))


def _merge_by_device_pair(candidates: list[LinkCandidate]) -> list[LinkCandidate]:
    """把同一对设备之间的多条证据合并为一条线路。

    保留置信度最高的候选作为主记录（其接口信息最可靠），并把其余证据
    追加到 ``evidence`` 中，确保人工确认时能看到全部依据。
    """
    grouped: dict[tuple[int, int], list[LinkCandidate]] = {}
    for candidate in candidates:
        if candidate.target_device_id is None:
            continue
        pair = tuple(sorted((candidate.source_device_id, candidate.target_device_id)))
        grouped.setdefault(pair, []).append(candidate)

    merged: list[LinkCandidate] = []
    for pair, items in grouped.items():
        items.sort(key=lambda c: _rank(c.confidence), reverse=True)
        primary = items[0]
        if len(items) > 1:
            extra = "；".join(
                f"{item.evidence}" for item in items[1:]
                if item.evidence != primary.evidence
            )
            if extra:
                primary.evidence = f"{primary.evidence}；另有依据：{extra}"
        merged.append(primary)
    return merged


def _rank(confidence: str) -> int:
    return {CONFIDENCE_HIGH: 3, CONFIDENCE_MEDIUM: 2, CONFIDENCE_LOW: 1}.get(confidence, 0)


# ---------- IP 划分推断 ----------

def infer_prefixes(facts_list: list[DeviceFacts]) -> list[PrefixCandidate]:
    """从配置推断 IP 网段划分。"""
    candidates: dict[str, PrefixCandidate] = {}

    def add(candidate: PrefixCandidate) -> None:
        existing = candidates.get(candidate.cidr)
        if existing is None or _rank(candidate.confidence) > _rank(existing.confidence):
            candidates[candidate.cidr] = candidate

    for facts in facts_list:
        for iface, addr in facts.interface_ips.items():
            if "/" not in addr:
                continue
            try:
                network = ipaddress.ip_interface(addr)
            except ValueError:
                continue
            add(PrefixCandidate(
                cidr=str(network.network),
                source="interface",
                evidence=f"接口 {iface} 配置了地址 {addr}",
                confidence=CONFIDENCE_HIGH,
                gateway=str(network.ip),
                site_id=facts.site_id,
                device_id=facts.device_id,
                interface_name=iface,
            ))
        for name, cidrs in facts.address_sets.items():
            for cidr in cidrs:
                add(PrefixCandidate(
                    cidr=cidr,
                    source="address_set",
                    evidence=f"地址集合「{name}」中引用了网段 {cidr}",
                    confidence=CONFIDENCE_MEDIUM,
                    site_id=facts.site_id,
                    device_id=facts.device_id,
                    address_set=name,
                ))
        for subnet in facts.subnets:
            if subnet["source"] in {"interface", "address_set"}:
                continue
            # 默认路由不是网段划分
            if subnet["cidr"] == "0.0.0.0/0":
                continue
            add(PrefixCandidate(
                cidr=subnet["cidr"],
                source=subnet["source"],
                evidence=f"配置中的 {subnet['detail']} 指向网段 {subnet['cidr']}",
                confidence=CONFIDENCE_MEDIUM,
                site_id=facts.site_id,
                device_id=facts.device_id,
            ))
    return list(candidates.values())


# ---------- 汇总 ----------

def build_analysis(db: Session, device_ids: list[int]) -> dict[str, Any]:
    """执行完整分析，返回可直接渲染成草稿的字典。"""
    facts_list = collect_device_facts(db, device_ids)
    links = infer_links(facts_list)
    prefixes = infer_prefixes(facts_list)

    # 已有拓扑连线：避免重复建议
    existing_pairs: set[tuple[int, int]] = set()
    from app.models.network import TopologyEdge, TopologyNode
    rows = db.execute(
        select(TopologyEdge.source_node_id, TopologyEdge.target_node_id)
        .join(TopologyNode, TopologyNode.id == TopologyEdge.source_node_id)
    ).all()
    node_device: dict[int, int] = {}
    for node in db.scalars(select(TopologyNode)):
        if node.device_id:
            node_device[node.id] = node.device_id
    for source_id, target_id in rows:
        source_device = node_device.get(source_id)
        target_device = node_device.get(target_id)
        if source_device and target_device:
            existing_pairs.add((source_device, target_device))
            existing_pairs.add((target_device, source_device))

    # 已有 IPAM 网段
    from app.models.network import IpPrefix
    existing_cidrs = {
        str(row) for row in db.scalars(select(IpPrefix.cidr))
    }

    link_items = []
    for candidate in links:
        pair = (candidate.source_device_id, candidate.target_device_id)
        link_items.append({
            "source_device_id": candidate.source_device_id,
            "source_device_name": candidate.source_device_name,
            "source_interface": candidate.source_interface,
            "target_device_id": candidate.target_device_id,
            "target_device_name": candidate.target_device_name,
            "target_interface": candidate.target_interface,
            "evidence": candidate.evidence,
            "confidence": candidate.confidence,
            "link_type": candidate.link_type,
            "bandwidth": candidate.bandwidth,
            "already_exists": pair in existing_pairs,
        })

    prefix_items = []
    for candidate in prefixes:
        prefix_items.append({
            "cidr": candidate.cidr,
            "source": candidate.source,
            "evidence": candidate.evidence,
            "confidence": candidate.confidence,
            "gateway": candidate.gateway,
            "site_id": candidate.site_id,
            "device_id": candidate.device_id,
            "interface_name": candidate.interface_name,
            "address_set": candidate.address_set,
            "already_exists": candidate.cidr in existing_cidrs,
        })

    return {
        "device_ids": device_ids,
        "analyzed_devices": [
            {
                "device_id": f.device_id,
                "device_name": f.device_name,
                "management_ip": f.management_ip,
                "backup_id": f.backup_id,
                "backup_version": f.backup_version,
                "interface_count": len(f.interface_ips),
                "ip_interface_count": len(f.interface_ips),
                "static_route_count": len(f.static_routes),
                "address_set_count": len(f.address_sets),
                "vrf_count": len(f.vrfs),
                "interfaces": [
                    {
                        "name": name,
                        "ip_address": addr,
                        "description": f.interface_descriptions.get(name),
                        "zone": f.interface_zones.get(name),
                    }
                    for name, addr in f.interface_ips.items()
                ],
                "static_routes": f.static_routes,
                "address_sets": {k: v for k, v in f.address_sets.items()},
            }
            for f in facts_list
        ],
        "links": link_items,
        "prefixes": prefix_items,
        "summary": {
            "device_count": len(facts_list),
            "link_count": len(link_items),
            "high_confidence_links": sum(1 for i in link_items if i["confidence"] == CONFIDENCE_HIGH),
            "prefix_count": len(prefix_items),
            "new_prefix_count": sum(1 for i in prefix_items if not i["already_exists"]),
        },
    }
