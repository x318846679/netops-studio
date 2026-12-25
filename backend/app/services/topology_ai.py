"""AI 拓扑绘制：把自然语言描述的网络结构转成演示拓扑并落库。

优先级：
1. 平台大模型（OpenAI 兼容接口）按严格 JSON 返回节点与连线；
2. 未启用模型、调用失败或输出不可解析时，退化为内置规则解析
   （设备关键词 + 数量 + 出现顺序连接），仍能画出一张可用的演示拓扑。

生成的节点都是**示意设备**（``node_type=device`` 且 ``device_id`` 为空），
不会创建或修改真实设备资产。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.assets import IconRegistry
from app.models.auth import User
from app.models.network import TopologyNode
from app.schemas.topology import (
    EdgeCreate,
    NodeCreate,
    TopologyGenerateOut,
)
from app.services import ai_service, topology_service

logger = logging.getLogger(__name__)

MAX_NODES = 40
MAX_EDGES = 80
MAX_PER_GROUP = 8
NODE_SPACING_X = 210
LAYER_SPACING_Y = 170
ORIGIN_X = 180
ORIGIN_Y = 90

# 设备类型目录（顺序即正则优先级：具体角色必须排在通用词前面）
# device_type 取值与图标库 icon_registry.device_type 对齐
DEVICE_CATALOG: list[dict[str, Any]] = [
    {"device_type": "router", "layer": 1, "prefix": "路由器",
     "pattern": r"出口路由器|核心路由器|路由器|路由设备"},
    {"device_type": "network_cloud", "layer": 0, "prefix": "互联网出口",
     "pattern": r"互联网|外网|公网|(?<![A-Za-z])ISP(?![A-Za-z])|运营商|电信|联通|移动|专线|网络出口"},
    {"device_type": "firewall", "layer": 2, "prefix": "防火墙",
     "pattern": r"防火墙|(?<![A-Za-z])WAF(?![A-Za-z])|安全网关|(?<![A-Za-z])IPS(?![A-Za-z])|(?<![A-Za-z])IDS(?![A-Za-z])"},
    {"device_type": "switch", "layer": 3, "prefix": "核心交换机",
     "pattern": r"核心(?:层)?(?:交换机|交换)?"},
    {"device_type": "switch", "layer": 4, "prefix": "汇聚交换机",
     "pattern": r"汇聚(?:层)?(?:交换机|交换)?"},
    {"device_type": "switch", "layer": 5, "prefix": "接入交换机",
     "pattern": r"接入(?:层)?(?:交换机|交换)?"},
    {"device_type": "security", "layer": 5, "prefix": "负载均衡",
     "pattern": r"负载均衡器?|(?<![A-Za-z])LB(?![A-Za-z])|(?<![A-Za-z])ADC(?![A-Za-z])"},
    {"device_type": "server", "layer": 6, "prefix": "服务器",
     "pattern": r"服务器|数据库|存储|虚拟机|宿主机"},
    {"device_type": "wireless_ap", "layer": 7, "prefix": "无线AP",
     "pattern": r"无线\s*AP|无线接入点|WLAN|(?<![A-Za-z])AP(?![A-Za-z])|无线控制器"},
    {"device_type": "printer", "layer": 7, "prefix": "打印机",
     "pattern": r"打印机"},
    {"device_type": "terminal", "layer": 7, "prefix": "终端PC",
     "pattern": r"终端(?:PC)?|台式机|笔记本|电脑|(?<![A-Za-z])PC(?![A-Za-z])|工作站"},
    {"device_type": "switch", "layer": 5, "prefix": "交换机",
     "pattern": r"交换机|交换设备"},
]

_KNOWN_TYPES = (
    "network_cloud", "router", "firewall", "switch", "security", "server",
    "wireless_ap", "access_device", "printer", "terminal",
)
_TYPE_LAYER = {
    "network_cloud": 0, "router": 1, "firewall": 2, "security": 2, "switch": 3,
    "access_device": 5, "server": 6, "wireless_ap": 7, "terminal": 7, "printer": 7,
}
_TYPE_PREFIX = {
    "network_cloud": "互联网出口", "router": "路由器", "firewall": "防火墙",
    "switch": "交换机", "security": "安全设备", "server": "服务器",
    "wireless_ap": "无线AP", "access_device": "接入设备", "printer": "打印机",
    "terminal": "终端",
}
# 设备类型 → 图标库分类（图标管理中转移分类后 device_type 可能为空，按分类兜底匹配）
_DEVICE_TYPE_ICON_CATEGORY = {
    "router": "router", "switch": "switch", "firewall": "firewall",
    "server": "server", "terminal": "terminal", "wireless_ap": "wireless",
    "security": "security", "access_device": "access", "network_cloud": "infrastructure",
}
_TYPE_ALIASES = {
    "network_cloud": "network_cloud", "internet": "network_cloud", "cloud": "network_cloud",
    "互联网": "network_cloud", "互联网出口": "network_cloud", "外网": "network_cloud",
    "router": "router", "路由器": "router", "路由": "router", "出口路由器": "router",
    "firewall": "firewall", "防火墙": "firewall", "安全网关": "firewall",
    "switch": "switch", "交换机": "switch", "核心交换机": "switch", "汇聚交换机": "switch",
    "接入交换机": "switch", "switch_core": "switch", "switch_access": "switch",
    "security": "security", "安全设备": "security", "负载均衡": "security", "waf": "security",
    "server": "server", "服务器": "server", "数据库": "server", "存储": "server",
    "wireless_ap": "wireless_ap", "无线ap": "wireless_ap", "ap": "wireless_ap",
    "access_device": "access_device", "接入设备": "access_device",
    "printer": "printer", "打印机": "printer",
    "terminal": "terminal", "终端": "terminal", "pc": "terminal", "电脑": "terminal",
    "终端pc": "terminal",
}

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_COUNT_RE = re.compile(
    r"(?P<num>\d+|[一二两三四五六七八九十]+)\s*(?:台|个|套|部|组|块)?\s*(?:的)?\s*$"
)
_IPV4_RE = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$")

_MENTION_RE = re.compile(
    "|".join(
        f"(?P<k{index}>{entry['pattern']})"
        for index, entry in enumerate(DEVICE_CATALOG)
    ),
    re.IGNORECASE,
)

# ---------------- 大模型提示词 ----------------

_SYSTEM_PROMPT = """你是 NetOps Studio 的网络拓扑绘制助手。
用户会用自然语言描述一个网络结构，你需要把它转成可直接绘制的拓扑 JSON。

【首要原则】严格按用户描述中的设备、数量、连接关系与场景生成，不要套用固定三层模板，
描述未提及的设备、层级与链路不要凭空添加。若用户指定特定场景（如单臂路由、双核心冗余、
总部+分支、DMZ 服务器区等），必须准确体现该场景的关键结构：
- 单臂路由：路由器通过一条 Trunk 链路下联交换机，路由器上用子接口（dot1q termination）
  对应各 VLAN 网关，交换机接不同 VLAN 的终端/服务器；
- 双核心冗余：两台核心交换机互联并双上联汇聚/防火墙，关键链路标注主备；
- 总部+分支：明确总部侧与分支侧设备，经出口/专线互联。

只输出一个 JSON 对象，不要 Markdown 代码块，不要任何解释文字：
{"name":"演示拓扑","principle":"拓扑原理说明","scenarios":["应用场景1","应用场景2"],"key_points":["设计要点1","设计要点2"],"nodes":[{"key":"n1","name":"核心交换机-01","device_type":"switch","role":"core","device_ip":"10.0.0.1","layer":3,"zone":"核心区","config":"配置管理 VLAN 与 Loopback0；VLANIF 作为业务网关；与汇聚做 Eth-Trunk；运行 OSPF Area 0；配置 ACL/QoS。"}],"edges":[{"source":"n1","target":"n2","label":"10GE","line_style":"straight","link_role":"physical"}]}

规则：
1. device_type 只能取：network_cloud、router、firewall、switch、security、server、wireless_ap、access_device、printer、terminal。
2. 节点 key 必须唯一且只含字母数字下划线；edges 的 source/target 必须是已存在的 key，不要自环。
3. layer 表示纵向层级（0 在最上层）：0 互联网出口，1 路由器，2 防火墙，3 核心交换机，4 汇聚交换机，5 接入交换机/负载均衡，6 服务器，7 终端/无线AP。
4. 节点总数不超过 40，连线不超过 80；描述未给出数量时每类默认 1 台。
5. 名称使用简体中文并写清角色与序号（如：核心交换机-01、汇聚交换机-A）。
6. 只有描述中明确给出 IP 时才填 device_ip，不要编造地址。
7. 连线按网络层级自上而下连接（上游 → 下游）；label 写带宽或端口（如 10GE、GE0/0/1）；link_role 取值 physical（设备间物理链路）、logical（逻辑流向/路由/隧道）、backup（冗余备份链路，如主备/双机热备的备线），默认 physical。
8. 【重点】每个节点必须填写 config（设备应做的网络配置，40~90 字，写清 VLAN/网关/路由协议/安全策略/地址分配等具体配置要点，按设备角色区分，不要空洞套话）。
9. 【重点】顶层必须填写专业介绍：principle（拓扑原理，100~180 字，说明分层结构、各层职责与转发/隔离机制）、scenarios（2~4 条应用场景）、key_points（3~6 条设计与部署要点，如冗余、分区隔离、最小权限、监控备份）。
"""


# ---------------- 规则解析（降级方案） ----------------

def _cn_to_int(text: str) -> int | None:
    text = (text or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        head, _, tail = text.partition("十")
        tens = _CN_DIGITS.get(head, 1) if head else 1
        ones = _CN_DIGITS.get(tail, 0) if tail else 0
        return tens * 10 + ones
    if len(text) == 1 and text in _CN_DIGITS:
        return _CN_DIGITS[text]
    return None


def _extract_count(text: str, start: int) -> tuple[int, bool]:
    """从关键词前面的片段提取数量，如「两台」「3 台」「2个」。"""
    prefix = text[max(0, start - 12):start]
    match = _COUNT_RE.search(prefix)
    if match is None:
        return 1, False
    value = _cn_to_int(match.group("num"))
    if value is None or value < 1:
        return 1, False
    return min(value, MAX_PER_GROUP), True


def _connect_pairs(prev: list[str], cur: list[str]) -> list[tuple[str, str]]:
    """按上下游关系把相邻两组节点连起来（单点全连，多点一对一）。"""
    if len(prev) == 1:
        return [(prev[0], target) for target in cur]
    if len(cur) == 1:
        return [(source, cur[0]) for source in prev]
    return [(prev[index % len(prev)], cur[index]) for index in range(len(cur))]


_CONFIG_TEMPLATES: dict[str, str] = {
    "network_cloud": "向运营商申请专线与公网地址；出口配置默认路由指向运营商网关，并启用 NAT 地址转换。",
    "router": "WAN 口配置公网/拨号地址与默认路由；内网口启用 OSPF，与核心交换机建立邻居；开启 NAT 与出口 ACL。",
    "firewall": "划分 trust/untrust/dmz 安全域；按最小权限配置安全策略；开启 NAT、会话日志与入侵防护。",
    "server": "配置业务 IP/掩码/网关/DNS；接入交换机端口划入服务器 VLAN；防火墙仅放行业务端口并留日志审计。",
    "wireless_ap": "AP 管理 VLAN 与业务 VLAN 分离；AC 上配置 CAPWAP 上线；SSID 绑定业务 VLAN 与 WPA2/802.1X 认证。",
    "security": "配置 VIP 与后端实服务池；设置健康检查与会话保持；防火墙放行 VRRP 与管理地址。",
    "access_device": "配置管理 IP；按业务划分 VLAN；上联 Trunk 仅放行必要 VLAN；开启端口安全。",
    "printer": "配置固定 IP 或 DHCP 保留；划入办公/打印 VLAN；ACL 仅允许办公网访问打印端口。",
    "terminal": "终端通过 DHCP 自动获取地址；接入交换机划入办公 VLAN；必要时启用 802.1X 准入认证。",
}


def default_config_note(
    device_type: str | None, name: str = "", layer: int | None = None
) -> str:
    """按设备类型/层级给出应做的网络配置模板（AI 未给出或规则生成时使用）。"""
    kind = (device_type or "").strip()
    if kind == "switch":
        if "核心" in name or layer == 3:
            return "配置管理 VLAN 与 Loopback0；与汇聚做 Eth-Trunk 互联；VLANIF 作为业务网关；运行 OSPF Area 0；配置 ACL 与 QoS。"
        if "汇聚" in name or layer == 4:
            return "双上联核心配置 Trunk/Eth-Trunk；VLAN 透传并启用 VLANIF 网关或中继；开启 STP/堆叠；端口隔离与 PoE（供 AP 使用）。"
        if "接入" in name or layer == 5:
            return "按部门划分接入 VLAN；上联端口配置 Trunk 只放行必要 VLAN；开启端口安全/802.1X、STP 边缘端口与广播抑制。"
        return "配置管理 IP；按业务划分 VLAN；上联端口配置 Trunk；开启 STP 与端口安全。"
    return _CONFIG_TEMPLATES.get(kind, "配置管理 IP 与上联端口；按业务划分 VLAN 并配置必要的路由与访问控制。")


def rule_intro(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """按设备组成生成专业介绍：拓扑原理、应用场景、设计要点。"""
    joined_names = " ".join(str(node.get("name") or "") for node in nodes)
    if "单臂路由" in joined_names:
        return {
            "principle": (
                "单臂路由（Router-on-a-Stick）在一台路由器与交换机之间仅用一条物理 Trunk 链路，"
                "通过 802.1Q 子接口为每个 VLAN 提供三层网关，实现不同 VLAN 间的受控互通；"
                "交换机下联端口按 VLAN 划分二层广播域，跨 VLAN 流量经路由器子接口转发并由 ACL 控制。"
            ),
            "scenarios": ["小型企业/分支多 VLAN 互通", "教学演示与 VLAN 间路由实验", "端口资源有限的单出口组网"],
            "key_points": [
                "路由器子接口配置 dot1q termination vid 与对应 VLAN 网关地址，并在子接口间启用 ACL 隔离",
                "Trunk 链路仅放行必要 VLAN，交换机 Access 端口绑定部门 VLAN 并开启端口安全",
                "单臂链路承载全部跨 VLAN 流量，需关注带宽瓶颈，业务量较大时建议改为三层交换机",
                "各 VLAN 通过 DHCP 地址池或中继分配地址，网关统一指向对应子接口",
            ],
        }
    types = {str(node.get("device_type") or "") for node in nodes}
    layers = {int(node.get("layer") or 0) for node in nodes}
    parts: list[str] = []
    if "network_cloud" in types or "router" in types:
        parts.append("出口层负责与运营商/互联网互联，通过默认路由与 NAT 实现内外网互通")
    if "firewall" in types or "security" in types:
        parts.append("安全层通过安全域划分与访问控制策略，隔离非信任流量并保护业务区")
    if "switch" in types:
        if 3 in layers:
            parts.append("核心层承担高速转发与三层路由，是全网流量汇聚与冗余的核心")
        if 4 in layers:
            parts.append("汇聚层做 VLAN 终结/透传与策略收敛，承上启下连接核心与接入")
        if 5 in layers:
            parts.append("接入层为终端提供端口接入、VLAN 隔离与准入认证")
        if 3 not in layers and 4 not in layers and 5 not in layers:
            parts.append("交换层负责二层 VLAN 隔离与三层转发")
    if "server" in types:
        parts.append("服务器区集中部署业务系统，经防火墙与核心交换机受控访问")
    if "terminal" in types or "wireless_ap" in types:
        parts.append("接入侧为办公终端与无线 AP 提供 DHCP 地址、无线覆盖与统一认证")
    principle = "；".join(parts) + "。" if parts else "该拓扑按接入、汇聚、核心的层次化思路组织，实现分区隔离与高可用转发。"
    principle += "整体遵循高可用、分区隔离、最小权限与可扩展的设计原则。"

    scenarios: list[str] = []
    if "switch" in types and "router" in types:
        scenarios.append("企业园区网 / 总部办公网")
    if "firewall" in types:
        scenarios.append("等保合规要求下的安全分区与互联网出口")
    if "server" in types:
        scenarios.append("服务器区 / 业务系统接入区")
    if "wireless_ap" in types:
        scenarios.append("无线办公与访客网络覆盖")
    if len(nodes) <= 6:
        scenarios.append("小型办公网 / 分支机构组网")
    if not scenarios:
        scenarios.append("网络拓扑规划与教学演示")

    key_points: list[str] = []
    core_switches = [n for n in nodes if n.get("device_type") == "switch" and int(n.get("layer") or 0) == 3]
    if len(core_switches) >= 2:
        key_points.append("核心交换机双机部署，配置堆叠/VRRP 网关冗余，汇聚双上联避免单点故障")
    else:
        key_points.append("关键链路与核心设备建议冗余部署，避免单点故障")
    if "switch" in types:
        key_points.append("VLAN 按部门/业务划分，Trunk 仅放行必要 VLAN，接入端口启用端口安全")
    if "router" in types or "network_cloud" in types:
        key_points.append("出口设备配置默认路由、NAT 与边界 ACL，公网地址仅映射必要服务")
    if "firewall" in types:
        key_points.append("防火墙按最小权限开放端口，业务区与办公区之间跨区访问必须经策略控制")
    key_points.append("统一规划管理地址（Loopback/管理 VLAN），开启日志审计与配置定期备份")
    return {
        "principle": principle,
        "scenarios": scenarios[:6],
        "key_points": key_points[:8],
    }


def _default_demo() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """描述里识别不到具体设备时，给出一张标准三层演示拓扑。"""
    spec = [
        ("internet", "互联网出口", "network_cloud", 0),
        ("router", "出口路由器", "router", 1),
        ("fw", "防火墙", "firewall", 2),
        ("core1", "核心交换机-01", "switch", 3),
        ("core2", "核心交换机-02", "switch", 3),
        ("agg1", "汇聚交换机-A", "switch", 4),
        ("agg2", "汇聚交换机-B", "switch", 4),
        ("acc1", "接入交换机-01", "switch", 5),
        ("acc2", "接入交换机-02", "switch", 5),
        ("acc3", "接入交换机-03", "switch", 5),
        ("srv", "服务器区", "server", 6),
        ("pc", "办公终端", "terminal", 7),
    ]
    nodes = [
        {
            "key": key, "name": name, "device_type": device_type, "layer": layer,
            "config_note": default_config_note(device_type, name, layer),
        }
        for key, name, device_type, layer in spec
    ]
    pairs = [
        ("internet", "router"), ("router", "fw"),
        ("fw", "core1"), ("fw", "core2"),
        ("core1", "agg1"), ("core2", "agg2"), ("core1", "agg2"),
        ("agg1", "acc1"), ("agg1", "acc2"), ("agg2", "acc3"),
        ("acc1", "pc"), ("agg2", "srv"),
    ]
    edges = [{"source": s, "target": t} for s, t in pairs]
    return nodes, edges


def _scenario_draft(text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """识别常见专业场景，生成体现该场景关键结构的规则草稿。

    解决以往「描述里没有精确匹配关键词就一律回退固定三层演示图」的问题。
    """
    lowered = (text or "").lower()

    # 单臂路由：单条 Trunk 上联 + 路由器子接口承担多 VLAN 网关
    if re.search(r"单臂路由|router[\s-]*on[\s-]*a[\s-]*stick|单臂", lowered):
        spec = [
            ("r1", "单臂路由器", "router", 1,
             "单物理接口下联交换机并配置 802.1Q 子接口（如 GE0/0/0.10、GE0/0/0.20），"
             "dot1q termination vid 对应各业务 VLAN；子接口地址作为 VLAN 网关；"
             "开启子接口间 ACL 控制与 DHCP 中继。"),
            ("sw1", "VLAN 接入交换机", "switch", 5,
             "上联路由器端口配置 Trunk 仅放行 VLAN 10/20；下联端口按部门划入 Access VLAN；"
             "开启端口安全、STP 边缘端口与广播抑制。"),
            ("pc1", "办公终端-VLAN10", "terminal", 7,
             "通过 DHCP 获取 VLAN10 地址段，默认网关指向路由器 GE0/0/0.10 子接口。"),
            ("pc2", "业务终端-VLAN20", "terminal", 7,
             "通过 DHCP 或静态地址接入 VLAN20，网关指向 GE0/0/0.20；跨 VLAN 访问受 ACL 控制。"),
        ]
        nodes = [
            {"key": key, "name": name, "device_type": dtype, "layer": layer, "config_note": config}
            for key, name, dtype, layer, config in spec
        ]
        pairs = [
            ("r1", "sw1", "Trunk VLAN10/20", "physical"),
            ("sw1", "pc1", "Access VLAN10", "physical"),
            ("sw1", "pc2", "Access VLAN20", "physical"),
        ]
        edges = [
            {"source": s, "target": t, "label": label, "link_role": role}
            for s, t, label, role in pairs
        ]
        return nodes, edges

    # 总部 + 分支：经专线/隧道互联的两站点结构
    if re.search(r"总部.{0,12}分支|分支.{0,12}总部|总部分支|广域网|\bwan\b|专线互联", lowered):
        spec = [
            ("internet", "互联网出口", "network_cloud", 0,
             "向运营商申请公网地址与专线；出口配置默认路由指向运营商网关并启用 NAT。"),
            ("hq_r", "总部出口路由器", "router", 1,
             "配置公网地址、默认路由与 NAT；下联防火墙并配置到分支网段的专线/IPSec 路由。"),
            ("br_r", "分支路由器", "router", 1,
             "配置专线/隧道对接总部；内网口启用 DHCP 中继与到总部业务网的路由。"),
            ("hq_fw", "总部防火墙", "firewall", 2,
             "划分 trust/untrust/dmz 安全域；按最小权限放行总部与分支互访策略并留存会话日志。"),
            ("hq_core", "总部核心交换机", "switch", 3,
             "配置管理 VLAN 与 Loopback0；VLANIF 作总部网关；运行 OSPF 并配置 ACL/QoS。"),
            ("br_sw", "分支接入交换机", "switch", 5,
             "按部门划分 VLAN；上联 Trunk 只放行必要 VLAN；开启端口安全与广播抑制。"),
            ("hq_pc", "总部办公终端", "terminal", 7,
             "DHCP 获取总部办公网段地址，经核心与防火墙访问分支与互联网。"),
            ("br_pc", "分支办公终端", "terminal", 7,
             "DHCP 获取分支网段地址，经分支路由器与专线访问总部业务系统。"),
        ]
        nodes = [
            {"key": key, "name": name, "device_type": dtype, "layer": layer, "config_note": config}
            for key, name, dtype, layer, config in spec
        ]
        pairs = [
            ("internet", "hq_r", "10GE", "physical"),
            ("hq_r", "hq_fw", "10GE", "physical"),
            ("hq_r", "br_r", "专线/IPSec", "logical"),
            ("hq_fw", "hq_core", "10GE", "physical"),
            ("hq_core", "hq_pc", "GE", "physical"),
            ("br_r", "br_sw", "GE", "physical"),
            ("br_sw", "br_pc", "GE", "physical"),
        ]
        edges = [
            {"source": s, "target": t, "label": label, "link_role": role}
            for s, t, label, role in pairs
        ]
        return nodes, edges

    # 双核心 / 高可用冗余
    if re.search(r"双核心|核心冗余|高可用|\bvrrp\b|堆叠|核心双机", lowered):
        spec = [
            ("internet", "互联网出口", "network_cloud", 0),
            ("r1", "出口路由器", "router", 1),
            ("fw", "边界防火墙", "firewall", 2),
            ("core1", "核心交换机-01", "switch", 3),
            ("core2", "核心交换机-02", "switch", 3),
            ("agg1", "汇聚交换机-A", "switch", 4),
            ("agg2", "汇聚交换机-B", "switch", 4),
            ("acc1", "接入交换机-01", "switch", 5),
            ("srv", "服务器区", "server", 6),
            ("pc", "办公终端", "terminal", 7),
        ]
        nodes = [
            {"key": key, "name": name, "device_type": dtype, "layer": layer,
             "config_note": default_config_note(dtype, name, layer)}
            for key, name, dtype, layer in spec
        ]
        pairs = [
            ("internet", "r1", "10GE", "physical"),
            ("r1", "fw", "10GE", "physical"),
            ("fw", "core1", "10GE", "physical"),
            ("fw", "core2", "10GE", "physical"),
            ("core1", "core2", "堆叠/VRRP", "backup"),
            ("core1", "agg1", "10GE", "physical"),
            ("core2", "agg2", "10GE", "physical"),
            ("agg1", "agg2", "冗余备份", "backup"),
            ("agg1", "acc1", "GE", "physical"),
            ("agg2", "srv", "10GE", "physical"),
            ("acc1", "pc", "GE", "physical"),
        ]
        edges = [
            {"source": s, "target": t, "label": label, "link_role": role}
            for s, t, label, role in pairs
        ]
        return nodes, edges

    return None


def rule_draft(description: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """规则解析：先识别专业场景，再按设备关键词、数量与出现顺序连接相邻层级。"""
    text = description or ""
    scenario = _scenario_draft(text)
    if scenario is not None:
        return scenario
    nodes: list[dict[str, Any]] = []
    seq: list[list[str]] = []
    first_group: dict[int, list[str]] = {}
    counter: dict[str, int] = {}

    for match in _MENTION_RE.finditer(text):
        group_name = match.lastgroup or ""
        if not group_name.startswith("k"):
            continue
        try:
            kind_index = int(group_name[1:])
        except ValueError:
            continue
        entry = DEVICE_CATALOG[kind_index]
        count, explicit = _extract_count(text, match.start())
        # 同一角色再次出现且未给数量：视为同一批设备（如「A 连接 B，B 连接 C」）
        if not explicit and kind_index in first_group:
            seq.append(first_group[kind_index])
            continue

        keys: list[str] = []
        prefix = entry["prefix"]
        for _ in range(count):
            if len(nodes) >= MAX_NODES:
                break
            counter[prefix] = counter.get(prefix, 0) + 1
            key = f"n{len(nodes) + 1}"
            name = f"{prefix}-{counter[prefix]:02d}"
            nodes.append({
                "key": key,
                "name": name,
                "device_type": entry["device_type"],
                "layer": entry["layer"],
                "config_note": default_config_note(entry["device_type"], name, entry["layer"]),
            })
            keys.append(key)
        if not keys:
            break
        first_group.setdefault(kind_index, keys)
        seq.append(keys)

    if not nodes:
        return _default_demo()

    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index in range(1, len(seq)):
        for source, target in _connect_pairs(seq[index - 1], seq[index]):
            if source == target or (source, target) in seen:
                continue
            seen.add((source, target))
            edges.append({"source": source, "target": target})
            if len(edges) >= MAX_EDGES:
                break
        if len(edges) >= MAX_EDGES:
            break
    return nodes, edges


# ---------------- 结构化结果规范化 ----------------

def _normalize_type(raw: Any, name: str) -> str:
    value = str(raw or "").strip()
    if value:
        hit = _TYPE_ALIASES.get(value) or _TYPE_ALIASES.get(value.lower())
        if hit:
            return hit
        if value in _KNOWN_TYPES:
            return value
    # 兜底：按名称关键词猜类型
    lowered = f"{value} {name}".lower()
    if any(word in lowered for word in ("路由", "router")):
        return "router"
    if any(word in lowered for word in ("防火", "firewall")):
        return "firewall"
    if any(word in lowered for word in ("互联网", "外网", "出口", "internet", "cloud")):
        return "network_cloud"
    if any(word in lowered for word in ("交换", "switch")):
        return "switch"
    if any(word in lowered for word in ("服务器", "server", "数据库", "存储")):
        return "server"
    if any(word in lowered for word in ("ap", "无线")):
        return "wireless_ap"
    if any(word in lowered for word in ("终端", "电脑", "pc", "terminal")):
        return "terminal"
    if any(word in lowered for word in ("打印", "printer")):
        return "printer"
    return "access_device"


def _normalize_layer(raw: Any, device_type: str, name: str) -> int:
    try:
        layer = int(raw)
        if 0 <= layer <= 9:
            return layer
    except (TypeError, ValueError):
        pass
    if device_type == "switch":
        if "汇聚" in name:
            return 4
        if "接入" in name:
            return 5
    return _TYPE_LAYER.get(device_type, 3)


def _layout(nodes: list[dict[str, Any]]) -> None:
    """按 layer 分层、同层居中排布，避免节点重叠。"""
    layers: dict[int, list[dict[str, Any]]] = {}
    for node in nodes:
        layers.setdefault(int(node.get("layer") or 0), []).append(node)
    max_cols = max((len(items) for items in layers.values()), default=1)
    for layer, items in layers.items():
        items.sort(key=lambda item: item["key"])
        row_width = (len(items) - 1) * NODE_SPACING_X
        full_width = (max_cols - 1) * NODE_SPACING_X
        start_x = ORIGIN_X + max(0.0, (full_width - row_width) / 2)
        for index, item in enumerate(items):
            item["pos_x"] = round(start_x + index * NODE_SPACING_X, 1)
            item["pos_y"] = round(ORIGIN_Y + layer * LAYER_SPACING_Y, 1)


def normalize_draft(
    raw: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把模型（或规则）输出整理成受控的节点/连线列表；非法时返回空。"""
    if not isinstance(raw, dict):
        return [], []
    raw_nodes = raw.get("nodes")
    raw_edges = raw.get("edges")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        return [], []

    nodes: list[dict[str, Any]] = []
    key_map: dict[str, str] = {}
    name_index: dict[str, int] = {}
    used_names: set[str] = set()

    for index, item in enumerate(raw_nodes[:MAX_NODES]):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        raw_key = item.get("key") or item.get("node_key") or item.get("id") or f"n{index + 1}"
        key = re.sub(r"[^A-Za-z0-9_]", "_", str(raw_key).strip()) or f"n{index + 1}"
        while key in key_map:
            key = f"{key}_{index + 1}"

        name = str(item.get("name") or item.get("label") or "").strip()[:128]
        device_type = _normalize_type(item.get("device_type") or item.get("type"), name)
        if not name:
            name_index[device_type] = name_index.get(device_type, 0) + 1
            name = f"{_TYPE_PREFIX.get(device_type, '设备')}-{name_index[device_type]:02d}"
        if name in used_names:
            suffix = 2
            base = name
            while f"{base}-{suffix}" in used_names:
                suffix += 1
            name = f"{base}-{suffix}"[:128]
        used_names.add(name)

        device_ip = str(item.get("device_ip") or item.get("ip") or "").strip()[:64]
        if device_ip and not _IPV4_RE.match(device_ip):
            device_ip = ""
        zone = str(item.get("zone") or "").strip()[:128] or None
        layer = _normalize_layer(item.get("layer"), device_type, name)
        config_raw = (
            item.get("config") or item.get("config_note") or item.get("configuration")
            or item.get("config_advice") or ""
        )
        config_note = str(config_raw).strip()[:240] or default_config_note(device_type, name, layer)

        nodes.append({
            "key": key,
            "name": name,
            "device_type": device_type,
            "device_ip": device_ip or None,
            "layer": layer,
            "zone": zone,
            "status": None,
            "config_note": config_note,
        })
        key_map[key] = key

    if not nodes:
        return [], []

    # 边：允许 from/to、src/dst 等写法，按 key 或名称解析端点
    name_to_key = {node["name"]: node["key"] for node in nodes}
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    if isinstance(raw_edges, list):
        for item in raw_edges[:MAX_EDGES * 2]:
            if not isinstance(item, dict):
                continue
            source_raw = item.get("source") or item.get("from") or item.get("src")
            target_raw = item.get("target") or item.get("to") or item.get("dst")
            source = _resolve_endpoint(source_raw, key_map, name_to_key)
            target = _resolve_endpoint(target_raw, key_map, name_to_key)
            if not source or not target or source == target or (source, target) in seen:
                continue
            seen.add((source, target))
            line_style = str(item.get("line_style") or "straight")
            if line_style not in ("straight", "orthogonal"):
                line_style = "straight"
            link_role = str(item.get("link_role") or item.get("role") or "physical").strip().lower()
            if link_role not in ("physical", "logical", "backup"):
                link_role = "physical"
            label = str(item.get("label") or item.get("notes") or "").strip()[:24] or None
            edges.append({
                "source": source,
                "target": target,
                "label": label,
                "line_style": line_style,
                "link_role": link_role,
            })
            if len(edges) >= MAX_EDGES:
                break

    _layout(nodes)
    return nodes, edges


def _as_text_list(value: Any, *, limit: int, max_len: int = 80) -> list[str]:
    if isinstance(value, str):
        items = re.split(r"[\n；;]+", value)
    elif isinstance(value, list):
        items = value
    else:
        return []
    result: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text:
            result.append(text[:max_len])
        if len(result) >= limit:
            break
    return result


def normalize_intro(
    raw: dict[str, Any] | None, nodes: list[dict[str, Any]]
) -> dict[str, Any]:
    """整理模型输出的专业介绍；缺失/为空时按节点组成用规则补齐。"""
    fallback = rule_intro(nodes)
    if not isinstance(raw, dict):
        return fallback
    source = raw.get("intro") if isinstance(raw.get("intro"), dict) else raw
    principle = str(
        source.get("principle") or source.get("原理") or source.get("description") or ""
    ).strip()[:800]
    scenarios = _as_text_list(source.get("scenarios") or source.get("场景"), limit=6)
    key_points = _as_text_list(
        source.get("key_points") or source.get("keyPoints") or source.get("要点"),
        limit=8, max_len=120,
    )
    if not principle and not scenarios and not key_points:
        return fallback
    return {
        "principle": principle or fallback["principle"],
        "scenarios": scenarios or fallback["scenarios"],
        "key_points": key_points or fallback["key_points"],
    }


def _resolve_endpoint(
    value: Any, key_map: dict[str, str], name_to_key: dict[str, str]
) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text in key_map:
        return text
    sanitized = re.sub(r"[^A-Za-z0-9_]", "_", text)
    if sanitized in key_map:
        return sanitized
    return name_to_key.get(text)


# ---------------- 落库 ----------------

def _icon_lookup(db: Session) -> dict[str, int]:
    rows = db.scalars(
        select(IconRegistry).where(IconRegistry.enabled.is_(True)).order_by(IconRegistry.id)
    ).all()
    result: dict[str, int] = {}
    # 第一轮：device_type 精确匹配优先
    for icon in rows:
        device_type = (icon.device_type or "").strip()
        if device_type and device_type not in result:
            result[device_type] = icon.id
    # 第二轮：图标管理中把图标转移到对应分类后，device_type 可能为空，按分类兜底补齐
    for icon in rows:
        category = (icon.category or "").strip()
        for device_type, expect_category in _DEVICE_TYPE_ICON_CATEGORY.items():
            if category == expect_category and device_type not in result:
                result[device_type] = icon.id
    return result


def apply_draft(
    db: Session,
    topo_id: int,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    replace: bool = True,
    intro: dict[str, Any] | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """把草稿节点/连线写入拓扑（全部为示意设备，不关联真实资产）。

    覆盖模式在清空前自动保存一份版本快照，避免误覆盖丢失人工布局。
    """
    topo = topology_service._get_topology(db, topo_id)
    auto_snapshot_version: int | None = None
    if replace:
        existing = db.scalar(
            select(func.count()).select_from(TopologyNode).where(TopologyNode.topology_id == topo_id)
        ) or 0
        if existing:
            auto_snapshot_version = topology_service.save_version(
                db, topo_id, "AI 覆盖前自动快照", user_id,
            )
            topo = topology_service._get_topology(db, topo_id)
        for node in list(db.scalars(
            select(TopologyNode).where(TopologyNode.topology_id == topo_id)
        )):
            db.delete(node)
        db.flush()
    if intro is not None:
        topo.design_intro = json.dumps(intro, ensure_ascii=False)

    icons = _icon_lookup(db)
    key_to_id: dict[str, int] = {}
    for item in nodes[:MAX_NODES]:
        node = topology_service.create_node(db, topo_id, NodeCreate(
            node_type="device",
            name=item["name"],
            device_type=item.get("device_type"),
            device_ip=item.get("device_ip"),
            status=item.get("status"),
            icon_id=icons.get(str(item.get("device_type") or "")),
            layer=int(item.get("layer") or 0),
            zone=item.get("zone"),
            pos_x=float(item.get("pos_x") or 0.0),
            pos_y=float(item.get("pos_y") or 0.0),
            config_note=item.get("config_note"),
        ))
        key_to_id[item["key"]] = node.id

    created_edges = 0
    for item in edges[:MAX_EDGES]:
        source = key_to_id.get(item.get("source"))
        target = key_to_id.get(item.get("target"))
        if not source or not target or source == target:
            continue
        topology_service.create_edge(db, topo_id, EdgeCreate(
            source_node_id=source,
            target_node_id=target,
            is_decorative=True,
            line_style=item.get("line_style") or "straight",
            link_role=item.get("link_role") or "physical",
            notes=item.get("label"),
        ))
        created_edges += 1
    db.flush()
    return {
        "created_nodes": len(key_to_id),
        "created_edges": created_edges,
        "auto_snapshot_version": auto_snapshot_version,
        "revision": int(topo.revision or 1),
    }


def generate_topology(
    db: Session,
    user: User,
    topo_id: int,
    description: str,
    *,
    apply: bool = True,
    replace: bool = True,
    expected_revision: int | None = None,
) -> TopologyGenerateOut:
    """按描述生成演示拓扑（AI 优先，失败/未配置时用规则解析）。

    apply=False 时为只读生成，expected_revision 过期不阻断；
    apply=True 真正写入拓扑时才要求 revision 一致。
    """
    if apply:
        topology_service.check_revision(db, topo_id, expected_revision)
    else:
        topology_service._get_topology(db, topo_id)
    text = (description or "").strip()

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    intro: dict[str, Any] | None = None
    source = "rule"
    model_name: str | None = None
    fallback_reason: str | None = None

    config: dict[str, Any] = {}
    api_key: str | None = None
    try:
        config = ai_service.get_effective_config()
        if config.get("enabled"):
            api_key = ai_service.get_api_key(config)
    except Exception as exc:  # 配置读取异常不应阻断绘制
        logger.warning("读取 AI 配置失败，改用规则解析：%s", exc)
        fallback_reason = f"读取 AI 配置失败：{exc}"
    if not config.get("enabled") or not api_key:
        fallback_reason = fallback_reason or "未启用大模型或未配置 API Key"

    if config.get("enabled") and api_key:
        try:
            # 结构化拓扑含每节点配置与专业介绍，推理型模型还需先输出思维链，
            # 因此给足输出额度（不低于 4096），并在推理耗尽时自动升额重试。
            call_config = dict(config)
            call_config["max_tokens"] = max(int(config.get("max_tokens") or 1200), 4096)
            context = {
                "用户描述": text,
                "层级约定": "0 互联网出口，1 路由器，2 防火墙，3 核心交换机，4 汇聚交换机，5 接入交换机/负载均衡，6 服务器，7 终端/无线AP",
                "可用device_type": list(_KNOWN_TYPES),
                "输出要求": "严格按用户描述生成设备与连线，不添加未提及的设备；每个节点给出 config；顶层给出 principle/scenarios/key_points 专业介绍",
            }
            messages = [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ]
            answer, _ = ai_service.call_model_with_retry(call_config, api_key, messages)
            parsed = ai_service._parse_json_object(answer)
            ai_nodes, ai_edges = normalize_draft(parsed)
            if ai_nodes:
                nodes, edges = ai_nodes, ai_edges
                intro = normalize_intro(parsed, nodes)
                source = "ai"
                model_name = str(config.get("model") or "") or None
            else:
                fallback_reason = "大模型输出未包含可解析的拓扑 JSON"
        except Exception as exc:
            logger.warning("AI 生成拓扑失败，改用规则解析：%s", exc)
            fallback_reason = str(exc)

    if not nodes:
        rule_nodes, rule_edges = rule_draft(text)
        nodes, edges = normalize_draft({"nodes": rule_nodes, "edges": rule_edges})
    if intro is None:
        intro = normalize_intro(None, nodes)

    created_nodes = created_edges = 0
    revision = int(topology_service._get_topology(db, topo_id).revision or 1)
    auto_snapshot_version: int | None = None
    if apply and nodes:
        applied = apply_draft(
            db, topo_id, nodes, edges, replace=replace, intro=intro, user_id=user.id,
        )
        created_nodes = applied["created_nodes"]
        created_edges = applied["created_edges"]
        auto_snapshot_version = applied["auto_snapshot_version"]
        revision = applied["revision"]

    if source == "ai":
        summary = (
            f"已由大模型 {model_name or ''} 生成演示拓扑：{len(nodes)} 个示意设备、"
            f"{len(edges)} 条连接" + (f"，已写入 {created_nodes} 个节点" if apply else "")
        )
    else:
        summary = (
            f"已按内置规则生成拓扑：{len(nodes)} 个示意设备、{len(edges)} 条连接"
            + (f"，已写入 {created_nodes} 个节点" if apply else "")
            + (f"（降级原因：{fallback_reason}）" if fallback_reason else "")
        )

    return TopologyGenerateOut(
        source=source,
        model=model_name,
        summary=summary,
        nodes=nodes,
        edges=edges,
        intro=intro,
        applied=bool(apply and created_nodes > 0),
        created_nodes=created_nodes,
        created_edges=created_edges,
        revision=revision,
        auto_snapshot_version=auto_snapshot_version,
        fallback_reason=fallback_reason,
    )
