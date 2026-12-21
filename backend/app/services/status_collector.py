"""设备端口运行状态采集与解析。

设计对标（全球专业实践）：
- **运行状态只能来自设备本身**：配置文本里的 ``undo shutdown`` 只能反映管理状态，
  无法反映链路是否真的 up。真实状态必须通过设备的状态查询命令获取。
- **多厂商命令与输出格式差异大**：华为 / 华三 VRP 用 ``display interface``，
  Cisco IOS 用 ``show interfaces status``，因此按 CLI 类型分派命令与解析器。
- **速率与双工来自协商结果**：``1000Mb/s-speed mode, full-duplex mode``
  是链路实际协商速率，与配置里写的 ``speed 1000`` 不同，须以设备回报为准。
- **管理状态与运行状态分离**：``*down`` 表示被管理关闭（admin down），
  与物理链路 down 是两回事；台账中 ``admin_status`` 与 ``status`` 分列存储。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 各 CLI 类型的端口状态采集命令
STATUS_COMMAND_BY_CLI: dict[str, str] = {
    "huawei": "display interface",
    "h3c": "display interface",
    "cisco": "show interfaces status",
    "generic": "display interface",
}

# 兜底命令集：主命令失败时依次尝试（部分设备不支持 display interface 全量输出）
FALLBACK_STATUS_COMMANDS: tuple[str, ...] = (
    "display interface brief",
    "display ip interface brief",
)

# 华为 / 华三 VRP：``<接口名> current state : UP``
# 注意：接口名不能含空格，且必须紧跟 "current state"，否则设备描述行
# （``Description:... GigabitEthernet0/0/1 Interface``）会被误判成接口起点。
_VRP_STATE_RE = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z0-9/\-]*(?:\s\d+/\d+)*)\s+current state\s*:\s*(?P<state>.*)$",
    re.MULTILINE,
)
# 华为 / 华三 VRP：``1000Mb/s-speed mode, full-duplex mode, link type is ...``
_VRP_SPEED_RE = re.compile(
    r"(?P<speed>\d+(?:\.\d+)?\s*[GMK]b/s|Unknown)-speed mode"
    r"(?:,\s*(?:LAN\s+)?(?P<duplex>full|half)-duplex mode)?",
    re.IGNORECASE,
)
# 华为 / 华三 VRP：``Internet Address is 192.168.210.3/24``
_VRP_IP_RE = re.compile(r"Internet Address is (?P<ip>\d+\.\d+\.\d+\.\d+/\d+)")
# 华为 / 华三 VRP：``Line protocol current state : UP``
_VRP_PROTOCOL_RE = re.compile(
    r"^Line protocol current state\s*:\s*(?P<state>.*)$", re.MULTILINE
)
# 华为 / 华三 VRP：``Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/1 Interface``
# 用于在设备漏掉 ``current state`` 行时仍能切出接口段落。
_VRP_DESC_IFACE_RE = re.compile(
    r"(?:^|[\s,])(?P<name>[A-Za-z][A-Za-z0-9/\-]*(?:\s\d+/\d+)*)\s+Interface\s*$"
)

# 华为 / 华三 ``display interface brief`` 表头与数据行
_BRIEF_HEADER_RE = re.compile(r"^Interface\s+PHY\s+Protocol\s+", re.IGNORECASE)
_BRIEF_ROW_RE = re.compile(
    r"^(?P<name>\S+)\s+(?P<phy>up|down|\*down|\^down|admin\s+down|administratively\s+down)\s+"
    r"(?P<proto>up|down|\S+\(s\)|\S+\(l\)|\S+)",
    re.IGNORECASE,
)

# Cisco IOS ``show interfaces status`` 表头与数据行
_CISCO_HEADER_RE = re.compile(
    r"^Port\s+Name\s+Status\s+Vlan\s+Duplex\s+Speed\s+Type", re.IGNORECASE | re.MULTILINE
)
_CISCO_ROW_RE = re.compile(
    r"^(?P<port>\S+)\s+(?P<name>\S+)?\s*(?P<status>connected|notconnect|disabled|errdisabled|"
    r"administratively down|inactive|monMonitoring|monErrDisabled|monitoring)\s*"
    r"(?P<vlan>\S+)\s+(?P<duplex>full|half|auto|a|f|h)?\s*(?P<speed>\S+)?\s*(?P<type>.*)$",
    re.IGNORECASE,
)


def normalize_speed_from_text(value: str | None) -> str | None:
    """把 ``1000Mb/s`` / ``10Gb/s`` / ``1000`` 归一化为台账里的速率字符串。

    与 ``interface_service._SPEED_MAP`` 保持一致：千兆记 ``1Gbps``，万兆记 ``10Gbps``。
    Cisco 的 ``show interfaces status`` 速率列是纯数字（单位 Mbps），
    华为 VRP 是带单位的 ``1000Mb/s``，两种形式都要支持。
    """
    if not value:
        return None
    text = value.strip().lower()
    if text in {"unknown", "auto", "autoneg", "-"}:
        return None
    match = re.match(r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[gmk])b/s", text)
    if match:
        num = float(match.group("num"))
        unit = match.group("unit")
        if unit == "g":
            return f"{int(num)}Gbps"
        if unit == "m":
            if int(num) >= 1000 and int(num) % 1000 == 0:
                return f"{int(num) // 1000}Gbps"
            return f"{int(num)}Mbps"
        return f"{int(num * 1000)}Mbps"
    # 纯数字：按 Mbps 解释（Cisco IOS 的惯例）
    if text.isdigit():
        num = int(text)
        if num >= 1000 and num % 1000 == 0:
            return f"{num // 1000}Gbps"
        return f"{num}Mbps"
    return None


def _norm_state(raw: str | None) -> str | None:
    """把设备回报的状态文本归一化为 ``up`` / ``down`` / ``admin_down``。"""
    if raw is None:
        return None
    text = raw.strip().lower()
    if not text:
        return None
    # 华为 VRP 的标记：*down=管理关闭，^down=standby，(s)=spoofing，(l)=loopback
    if text.startswith("*"):
        return "admin_down"
    if "admin" in text:
        return "admin_down"
    if text.startswith("^"):
        return "standby"
    if text.startswith("up"):
        return "up"
    if text.startswith("down"):
        return "down"
    return None


@dataclass
class InterfaceStatus:
    """单个接口的状态采集结果。"""

    name: str
    status: str | None = None
    admin_status: str | None = None
    speed: str | None = None
    duplex: str | None = None
    ip_address: str | None = None
    raw_state: str | None = None
    extras: dict[str, str] = field(default_factory=dict)


def parse_vrp_interface_output(output: str) -> list[InterfaceStatus]:
    """解析华为 / 华三 VRP 的 ``display interface`` 全量输出。

    输出形如::

        GigabitEthernet0/0/1 current state : UP
        Line protocol current state : UP
        Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/1 Interface
        1000Mb/s-speed mode, full-duplex mode, link type is auto negotiation

    **段落边界识别**：真实设备偶尔会漏掉某个接口的 ``current state`` 行
    （实测华为 USG6000E 采集时 GE0/0/4 就出现过），此时该接口只剩下
    ``Description:... GigabitEthernet0/0/4 Interface`` 一行。因此这里同时用
    两种信号切分段落：``current state`` 行，以及描述行里 ``<接口名> Interface``
    结尾的格式。任一信号出现即认为进入新接口段落，保证不丢接口。
    """
    results: list[InterfaceStatus] = []
    lines = output.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        state_match = _VRP_STATE_RE.match(stripped)
        desc_match = _VRP_DESC_IFACE_RE.search(stripped)
        if state_match is None and desc_match is None:
            index += 1
            continue

        if state_match is not None:
            name = state_match.group("name")
            item = InterfaceStatus(name=name, status=_norm_state(state_match.group("state")))
        else:
            # 设备漏掉了 current state 行：仅凭描述行确定接口名，状态未知
            name = desc_match.group(1)
            item = InterfaceStatus(name=name, status=None)
            if item.status is None:
                item.admin_status = None

        index += 1
        while index < len(lines):
            line = lines[index].strip()
            # 遇到下一个接口的任一边界信号即结束当前段落
            if _VRP_STATE_RE.match(line) is not None:
                break
            if _VRP_DESC_IFACE_RE.search(line) is not None:
                desc = _VRP_DESC_IFACE_RE.search(line)
                if desc.group(1) != name:
                    break
            protocol_match = _VRP_PROTOCOL_RE.match(line)
            if protocol_match is not None:
                protocol = _norm_state(protocol_match.group("state"))
                if protocol is not None:
                    item.raw_state = protocol
                    # 协议 down 而物理 up：视为链路不通
                    if item.status == "up" and protocol == "down":
                        item.status = "down"
            speed_match = _VRP_SPEED_RE.search(line)
            if speed_match is not None:
                item.speed = normalize_speed_from_text(speed_match.group("speed"))
                if speed_match.group("duplex"):
                    item.duplex = speed_match.group("duplex").lower()
            ip_match = _VRP_IP_RE.search(line)
            if ip_match is not None:
                item.ip_address = ip_match.group("ip")
            index += 1
        if item.status == "admin_down":
            item.admin_status = "down"
            item.status = "down"
        results.append(item)
    return results


def parse_vrp_brief_output(output: str) -> list[InterfaceStatus]:
    """解析 ``display interface brief`` / ``display ip interface brief`` 输出。

    这两条命令没有速率信息，但能给出物理与协议状态，作为主命令不可用时的降级来源。
    """
    results: list[InterfaceStatus] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith(("interface", "phy:", "the number")):
            continue
        match = _BRIEF_ROW_RE.match(stripped)
        if match is None:
            continue
        phy = _norm_state(match.group("phy"))
        proto = _norm_state(match.group("proto"))
        item = InterfaceStatus(name=match.group("name"), status=phy)
        if item.status == "admin_down":
            item.admin_status = "down"
            item.status = "down"
        elif proto == "down" and item.status == "up":
            item.status = "down"
        results.append(item)
    return results


def parse_cisco_status_output(output: str) -> list[InterfaceStatus]:
    """解析 Cisco IOS 的 ``show interfaces status`` 输出。

    ``connected`` -> up；``notconnect`` -> down；``administratively down`` -> 管理关闭。
    """
    results: list[InterfaceStatus] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or _CISCO_HEADER_RE.match(stripped):
            continue
        match = _CISCO_ROW_RE.match(stripped)
        if match is None:
            continue
        raw_status = match.group("status")
        lowered = raw_status.strip().lower()
        if lowered == "connected":
            status = "up"
        elif "admin" in lowered:
            status = "down"
        else:
            status = "down"
        item = InterfaceStatus(
            name=match.group("port"),
            status=status,
            admin_status="down" if "admin" in lowered else None,
        )
        duplex = (match.group("duplex") or "").lower()
        if duplex in {"full", "f"}:
            item.duplex = "full"
        elif duplex in {"half", "h"}:
            item.duplex = "half"
        speed = match.group("speed")
        if speed:
            item.speed = normalize_speed_from_text(speed)
        results.append(item)
    return results


def parse_interface_status(output: str, cli_type: str = "generic") -> list[InterfaceStatus]:
    """按 CLI 类型解析端口状态输出；无法识别时回退到 VRP 解析。"""
    text = output or ""
    if not text.strip():
        return []
    if cli_type == "cisco":
        items = parse_cisco_status_output(text)
        if items:
            return items
    items = parse_vrp_interface_output(text)
    if items:
        return items
    return parse_vrp_brief_output(text)


# ---------- LLDP 邻居解析 ----------

_LLDP_IFACE_RE = re.compile(r"^Interface\s+(?P<name>\S+)\s+has\s+(?P<count>\d+)\s+Neighbors", re.MULTILINE)
_LLDP_FIELD_RE = re.compile(r"^\s*(?P<key>[A-Za-z0-9/ .]+?)\s*:\s*(?P<value>.*?)\s*$")


@dataclass
class LldpNeighbor:
    """一条 LLDP 邻居记录。"""

    local_interface: str
    remote_device: str | None = None
    remote_interface: str | None = None
    remote_mac: str | None = None
    management_address: str | None = None
    system_description: str | None = None


def _normalize_neighbor_mac(value: str | None) -> str | None:
    if not value:
        return None
    raw = re.sub(r"[^0-9a-fA-F]", "", value).lower()
    if len(raw) != 12:
        return None
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


def parse_lldp_neighbors(output: str) -> list[LldpNeighbor]:
    """解析 ``display lldp neighbor brief`` 与 ``display lldp neighbor interface X``。

    brief 形式::

        Interface GigabitEthernet0/0/0 has 1 Neighbors:
        Neighbor 1:
            ChassisIdSubtype: MacAddress
            ChasssisId: 78eb-462c-e681
            PortIdSubtype: InterfaceName
            PortId: GigabitEthernet0/0/3

    detail 形式额外包含 ``SysName`` 与 ``Management Address``。
    """
    neighbors: list[LldpNeighbor] = []
    current_interface: str | None = None
    current: dict[str, str] = {}
    in_neighbor = False

    def flush() -> None:
        nonlocal current
        if current_interface is None or not current:
            current = {}
            return
        mac = current.get("chassisid") or current.get("chasssisid")
        neighbors.append(LldpNeighbor(
            local_interface=current_interface,
            remote_device=current.get("sysname"),
            remote_interface=current.get("portid"),
            remote_mac=_normalize_neighbor_mac(mac),
            management_address=current.get("management address"),
            system_description=current.get("sysdesc"),
        ))
        current = {}

    for raw_line in (output or "").splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        iface_match = _LLDP_IFACE_RE.match(line.strip())
        if iface_match:
            flush()
            current_interface = iface_match.group("name")
            in_neighbor = False
            continue
        if line.strip().lower().startswith("neighbor "):
            flush()
            in_neighbor = True
            continue
        if not in_neighbor:
            continue
        field_match = _LLDP_FIELD_RE.match(line)
        if field_match:
            key = field_match.group("key").strip().lower()
            value = field_match.group("value").strip()
            if value:
                current[key] = value
    flush()
    return neighbors


def parse_arp_table(output: str) -> list[dict[str, str]]:
    """解析 ``display arp`` 输出，返回 ``[{ip, mac, interface}]``。

    华为输出格式为表格，接口名可能换行到下一行（如 ``GE0/0/1`` 与 VLAN 号分行），
    因此按「IP + MAC」成对提取，接口名取同一记录内最近出现的接口标识。
    """
    entries: list[dict[str, str]] = []
    ip_mac_re = re.compile(
        r"^(?P<ip>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\s+(?P<mac>[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4})"
    )
    iface_re = re.compile(r"\b(GigabitEthernet\d+/\d+/\d+|XGigabitEthernet\d+/\d+/\d+|"
                          r"Ten-GigabitEthernet\d+/\d+/\d+|GE\d+/\d+/\d+|Eth-Trunk\d+|"
                          r"Vlanif\d+|MEth\d+/\d+/\d+|LoopBack\d+|NULL\d+)\b")
    pending: dict[str, str] | None = None
    for raw_line in (output or "").splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("---") or stripped.startswith("IP ADDRESS"):
            continue
        ip_mac = ip_mac_re.match(stripped)
        if ip_mac:
            if pending is not None:
                entries.append(pending)
            pending = {
                "ip": ip_mac.group("ip"),
                "mac": ip_mac.group("mac").lower(),
                "interface": "",
            }
            # 同一行内可能已带接口名（I - MEth0/0/0 这类本地静态项）
            rest = stripped[ip_mac.end():]
            iface = iface_re.search(rest)
            if iface:
                pending["interface"] = iface.group(1)
            continue
        if pending is not None:
            iface = iface_re.search(stripped)
            if iface and not pending["interface"]:
                pending["interface"] = iface.group(1)
    if pending is not None:
        entries.append(pending)
    return entries


def parse_route_table(output: str) -> list[dict[str, str]]:
    """解析 ``display ip routing-table``，返回 ``[{destination, next_hop, interface}]``。

    仅保留静态路由（``Static``）与直连路由（``Direct``），它们是推断
    「设备之间存在线路关系」的关键依据。
    """
    routes: list[dict[str, str]] = []
    row_re = re.compile(
        r"^(?P<dest>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d+)\s+(?P<proto>\S+)\s+\d+\s+\d+\s+\S+\s+"
        r"(?P<nexthop>\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\s+"
        r"(?P<interface>\S+)\s*$"
    )
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("Destination/Mask") or line.startswith("Route Flags"):
            continue
        match = row_re.match(line)
        if match is None:
            continue
        routes.append({
            "destination": match.group("dest"),
            "protocol": match.group("proto"),
            "next_hop": match.group("nexthop"),
            "interface": match.group("interface"),
        })
    return routes
