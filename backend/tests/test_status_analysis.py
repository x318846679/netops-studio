"""端口状态采集与分析引擎测试。

测试样本取自真实设备（华为 USG6000E-S12）的实际输出，
覆盖设备漏行、速率协商、双工等真实场景。
"""
from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.assets import Device, DeviceModel
from app.services import collector_service, status_collector, topology_analysis


# ---------- 解析器测试样本（真实设备输出） ----------

VRP_INTERFACE_OUTPUT = """\
GigabitEthernet0/0/0 current state : UP
Line protocol current state : UP
Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/0 Interface
Switch Port, PVID :    1, TPID : 8100(Hex), The Maximum Transmit Unit is 1500
IP Sending Frames' Format is PKTFMT_ETHNT_2, Hardware address is dca7-82e6-103e
Media type is twisted pair, loopback not set, promiscuous mode not set
1000Mb/s-speed mode, full-duplex mode, link type is auto negotiation
GigabitEthernet0/0/1 current state : UP
Line protocol current state : UP
Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/1 Interface
The Port is COMBO Port, Current Media is Copper
XGigabitEthernet0/0/0 current state : DOWN
Line protocol current state : DOWN
Description:Huawei, USG6000E-S12 Series, XGigabitEthernet0/0/0 Interface
10Gb/s-speed mode, LAN full-duplex mode, link type is force link
Vlanif1 current state : UP
Line protocol current state : UP
Description:Huawei, USG6000E-S12 Series, Vlanif1 Interface
Route Port,The Maximum Transmit Unit is 1500
Internet Address is 192.168.210.3/24
NULL0 current state : UP
Line protocol current state : UP (spoofing)
Description:Huawei, USG6000E-S12 Series, NULL0 Interface
"""

# 设备漏掉 GE0/0/4 的 ``current state`` 行（实测真实存在）
VRP_OUTPUT_WITH_MISSING_LINE = """\
GigabitEthernet0/0/3 current state : DOWN
Line protocol current state : DOWN
Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/3 Interface
Unknown-speed mode, unknown-duplex mode, link type is auto negotiation
Line protocol current state : DOWN
Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/4 Interface
Unknown-speed mode, unknown-duplex mode, link type is auto negotiation
GigabitEthernet0/0/5 current state : DOWN
Line protocol current state : DOWN
Description:Huawei, USG6000E-S12 Series, GigabitEthernet0/0/5 Interface
"""

VRP_BRIEF_OUTPUT = """\
PHY: Physical
*down: administratively down
(l): loopback
(s): spoofing
Interface                   PHY   Protocol  InUti OutUti   inErrors  outErrors
GigabitEthernet0/0/0        up    up        0.69%  0.10%          0          0
GigabitEthernet0/0/1        up    up        0.10%  0.69%          0          0
GigabitEthernet0/0/2        down  down         0%     0%          0          0
NULL0                       up    up(s)        --     --          0          0
"""

CISCO_STATUS_OUTPUT = """\
Port      Name               Status       Vlan       Duplex  Speed Type
Gi1/0/1   uplink             connected    trunk      full   1000 10/100/1000BaseTX
Gi1/0/2                       notconnect   1            auto   auto 10/100/1000BaseTX
Gi1/0/3                       disabled     1            auto   auto 10/100/1000BaseTX
"""

LLDP_BRIEF_OUTPUT = """\
Interface XGigabitEthernet0/0/1 has 0 Neighbors:
Interface GigabitEthernet0/0/1 has 1 Neighbors:
Neighbor 1:
    ChassisIdSubtype: MacAddress
    ChasssisId: 64c3-94ed-7290
    PortIdSubtype: InterfaceName
    PortId: GigabitEthernet0/0/1
Interface GigabitEthernet0/0/0 has 1 Neighbors:
Neighbor 1:
    ChassisIdSubtype: MacAddress
    ChasssisId: 78eb-462c-e681
    PortIdSubtype: InterfaceName
    PortId: GigabitEthernet0/0/3
"""

LLDP_DETAIL_OUTPUT = """\
Interface GigabitEthernet0/0/0 has 1 Neighbors:
Neighbor 1:
    ChassisIdSubtype: MacAddress
    ChasssisId: 78eb-462c-e681
    PortIdSubtype: InterfaceName
    PortId: GigabitEthernet0/0/3
    SysName: DALRT01
    Management Address: IPv4: 59.44.90.34 (ifIndex - 3) (OID: Proprietary MIB)
"""

ARP_OUTPUT = """\
IP ADDRESS      MAC ADDRESS     EXPIRE(M) TYPE INTERFACE
------------------------------------------------------------------------------
192.168.210.3   dca7-82e6-103b            I -  Vlanif1
192.168.210.1   78eb-462c-e683  13        D-0  GE0/0/0
192.168.210.2   64c3-94ed-7291  7         D-0  GE0/0/1
"""

ROUTE_OUTPUT = """\
Route Flags: R - relay, D - download to fib
------------------------------------------------------------------------------
Routing Tables: Public
         Destinations : 9        Routes : 9
Destination/Mask    Proto   Pre  Cost      Flags NextHop         Interface
        0.0.0.0/0   Static  60   0          RD   192.168.210.2   Vlanif1
  192.168.168.0/24  Static  60   0          RD   192.168.210.1   Vlanif1
  192.168.210.0/24  Direct  0    0           D   192.168.210.3   Vlanif1
"""


# ---------- 解析器测试 ----------

def test_parse_vrp_interface_output_extracts_state_speed_duplex():
    items = status_collector.parse_interface_status(VRP_INTERFACE_OUTPUT, "huawei")
    by_name = {i.name: i for i in items}
    assert set(by_name) == {
        "GigabitEthernet0/0/0", "GigabitEthernet0/0/1",
        "XGigabitEthernet0/0/0", "Vlanif1", "NULL0",
    }
    ge0 = by_name["GigabitEthernet0/0/0"]
    assert ge0.status == "up"
    assert ge0.speed == "1Gbps"
    assert ge0.duplex == "full"
    assert by_name["GigabitEthernet0/0/2"] if False else True
    assert by_name["XGigabitEthernet0/0/0"].status == "down"
    assert by_name["XGigabitEthernet0/0/0"].speed == "10Gbps"
    assert by_name["Vlanif1"].ip_address == "192.168.210.3/24"
    assert by_name["Vlanif1"].status == "up"


def test_parse_vrp_tolerates_device_missing_state_line():
    """设备漏掉某个接口的 current state 行时，不能丢接口，也不能臆造状态。"""
    items = status_collector.parse_interface_status(VRP_OUTPUT_WITH_MISSING_LINE, "huawei")
    names = [i.name for i in items]
    assert "GigabitEthernet0/0/4" in names
    assert len(names) == 3
    missing = next(i for i in items if i.name == "GigabitEthernet0/0/4")
    assert missing.status is None


def test_parse_vrp_brief_output():
    items = status_collector.parse_interface_status(VRP_BRIEF_OUTPUT, "huawei")
    by_name = {i.name: i for i in items}
    assert by_name["GigabitEthernet0/0/0"].status == "up"
    assert by_name["GigabitEthernet0/0/2"].status == "down"
    assert by_name["NULL0"].status == "up"


def test_parse_cisco_status_output():
    items = status_collector.parse_interface_status(CISCO_STATUS_OUTPUT, "cisco")
    by_name = {i.name: i for i in items}
    assert by_name["Gi1/0/1"].status == "up"
    assert by_name["Gi1/0/1"].speed == "1Gbps"
    assert by_name["Gi1/0/1"].duplex == "full"
    assert by_name["Gi1/0/2"].status == "down"
    assert by_name["Gi1/0/3"].status == "down"


def test_normalize_speed_matches_ledger_convention():
    """速率归一化必须与台账既有约定一致（1000Mb/s -> 1Gbps）。"""
    assert status_collector.normalize_speed_from_text("1000Mb/s") == "1Gbps"
    assert status_collector.normalize_speed_from_text("10Gb/s") == "10Gbps"
    assert status_collector.normalize_speed_from_text("100Mb/s") == "100Mbps"
    assert status_collector.normalize_speed_from_text("Unknown") is None


def test_parse_lldp_neighbors_brief_and_detail():
    brief = status_collector.parse_lldp_neighbors(LLDP_BRIEF_OUTPUT)
    assert len(brief) == 2
    by_iface = {n.local_interface: n for n in brief}
    assert by_iface["GigabitEthernet0/0/0"].remote_mac == "78:eb:46:2c:e6:81"
    assert by_iface["GigabitEthernet0/0/0"].remote_interface == "GigabitEthernet0/0/3"

    detail = status_collector.parse_lldp_neighbors(LLDP_DETAIL_OUTPUT)
    assert len(detail) == 1
    assert detail[0].remote_device == "DALRT01"
    assert detail[0].management_address.startswith("IPv4: 59.44.90.34")


def test_parse_arp_table():
    entries = status_collector.parse_arp_table(ARP_OUTPUT)
    assert len(entries) == 3
    by_ip = {e["ip"]: e for e in entries}
    assert by_ip["192.168.210.1"]["mac"] == "78eb-462c-e683"
    assert by_ip["192.168.210.3"]["interface"] == "Vlanif1"


def test_parse_route_table():
    routes = status_collector.parse_route_table(ROUTE_OUTPUT)
    assert len(routes) == 3
    default = routes[0]
    assert default["destination"] == "0.0.0.0/0"
    assert default["next_hop"] == "192.168.210.2"
    assert default["interface"] == "Vlanif1"


# ---------- 分析引擎测试 ----------

def _make_facts(device_id, name, ips, mac=None, descriptions=None):
    facts = topology_analysis.DeviceFacts(
        device_id=device_id, device_name=name, device_mac=mac,
    )
    facts.interface_ips = ips
    facts.interface_descriptions = descriptions or {}
    return facts


def test_infer_links_from_lldp_and_route_next_hop():
    """LLDP 与静态路由下一跳都能确认跨设备线路，且按设备对合并为一条。"""
    core = _make_facts(1, "核心交换机-01", {"GigabitEthernet0/0/1": "192.168.210.1/24"},
                       mac="00:11:22:33:44:01")
    sw = _make_facts(2, "sw-01", {"GigabitEthernet0/0/1": "192.168.210.2/24"},
                     mac="64:c3:94:ed:72:90")
    fw = _make_facts(3, "大连防火墙", {"Vlanif1": "192.168.210.3/24"})
    fw.static_routes = [
        {"destination": "0.0.0.0/0", "next_hop": "192.168.210.2", "interface": "Vlanif1"},
    ]
    fw.lldp_neighbors = [
        {"local_interface": "GigabitEthernet0/0/1", "remote_device": None,
         "remote_interface": "GigabitEthernet0/0/1", "remote_mac": "64:c3:94:ed:72:90"},
    ]

    links = topology_analysis.infer_links([core, sw, fw])
    # 防火墙与 sw-01 之间的证据（LLDP + 静态路由 + 同网段）应合并为一条
    fw_sw = [l for l in links if {l.source_device_id, l.target_device_id} == {2, 3}]
    assert len(fw_sw) == 1
    assert fw_sw[0].confidence == "high"
    assert "LLDP" in fw_sw[0].evidence
    assert "静态路由" in fw_sw[0].evidence


def test_infer_links_from_interface_description():
    """接口描述中的对端线索可作为中等置信度证据。"""
    core = _make_facts(
        1, "核心交换机-01", {"GigabitEthernet0/0/1": "192.168.210.1/24"},
        descriptions={"GigabitEthernet0/0/1": "to-access-sw-01"},
    )
    sw = _make_facts(2, "sw-01", {"GigabitEthernet0/0/1": "192.168.210.2/24"})
    links = topology_analysis.infer_links([core, sw])
    assert len(links) == 1
    assert links[0].confidence == "medium"
    assert "描述" in links[0].evidence


def test_infer_prefixes_from_config_facts():
    """接口地址与地址集合都能产出网段候选，默认路由不算网段。"""
    fw = _make_facts(3, "大连防火墙", {"Vlanif1": "192.168.210.3/24"})
    fw.address_sets = {"上网": ["192.168.212.0/24"], "MES": ["192.168.210.210/32"]}
    fw.static_routes = [{"destination": "0.0.0.0/0", "next_hop": "192.168.210.2", "interface": "Vlanif1"}]
    fw.subnets = [{"cidr": "0.0.0.0/0", "source": "route", "detail": "默认路由"}]

    prefixes = topology_analysis.infer_prefixes([fw])
    cidrs = {p.cidr for p in prefixes}
    assert "192.168.210.0/24" in cidrs
    assert "192.168.212.0/24" in cidrs
    assert "192.168.210.210/32" in cidrs
    assert "0.0.0.0/0" not in cidrs

    high = next(p for p in prefixes if p.cidr == "192.168.210.0/24")
    assert high.confidence == "high"
    assert high.gateway == "192.168.210.3"


def test_parse_device_facts_from_real_firewall_config():
    """从真实防火墙配置中提取接口 IP、路由、地址集合与安全域。"""
    device = Device(id=3, name="大连防火墙", management_ip="192.168.210.3")
    config = """\
ip address-set 上网 type object
 address 0 192.168.210.0 mask 24
 address 1 192.168.212.0 mask 24
#
interface Vlanif1
 ip address 192.168.210.3 255.255.255.0
#
interface GigabitEthernet0/0/0
 portswitch
#
firewall zone trust
 set priority 85
 add interface GigabitEthernet0/0/0
 add interface Vlanif1
#
ip route-static 0.0.0.0 0.0.0.0 192.168.210.2
ip route-static 192.168.168.0 255.255.255.0 192.168.210.1
#
"""
    facts = topology_analysis.parse_device_facts(device, config)
    assert facts.interface_ips["Vlanif1"] == "192.168.210.3/24"
    assert facts.interface_zones["Vlanif1"] == "trust"
    assert facts.interface_zones["GigabitEthernet0/0/0"] == "trust"
    assert set(facts.address_sets) == {"上网"}
    assert "192.168.212.0/24" in facts.address_sets["上网"]
    assert len(facts.static_routes) == 2
    route = next(r for r in facts.static_routes if r["destination"] == "192.168.168.0/24")
    assert route["next_hop"] == "192.168.210.1"


# ---------- API 测试 ----------

def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device_with_credential(client: TestClient, headers: dict, name: str, ip: str) -> tuple[int, int]:
    resp = client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch", "management_ip": ip},
    )
    assert resp.status_code == 200, resp.text
    device_id = resp.json()["id"]
    cred = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "采集账号", "username": "admin", "secret": "Collect@123"},
    )
    assert cred.status_code == 200, cred.text
    return device_id, cred.json()["id"]


def test_batch_collection_task_creates_targets_and_partial_status(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """批量采集应为每台设备建立明细；单台失败不阻断其余设备。"""
    headers = _auth(client)
    dev_a, cred_a = _create_device_with_credential(client, headers, "批量设备A", "192.0.2.41")
    dev_b, cred_b = _create_device_with_credential(client, headers, "批量设备B", "192.0.2.42")

    def fake_execute(db, device_id, credential_id, command, timeout=30):
        if device_id == dev_b:
            raise Exception("设备 B 连接超时")
        return "hostname BATCH-A\n"

    monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)

    created = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={
            "name": "批量配置采集", "task_type": "config",
            "device_ids": [dev_a, dev_b], "credential_ids": [cred_a, cred_b],
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["device_ids"] == [dev_a, dev_b]
    assert len(body["targets"]) == 2

    ran = client.post(f"/api/v1/collection/tasks/{body['id']}/run", headers=headers)
    assert ran.status_code == 200, ran.text
    # 单台失败、另一台成功 => 部分完成
    assert ran.json()["status"] == "partial"
    assert "失败" in (ran.json()["error"] or "")

    tasks = client.get("/api/v1/collection/tasks", headers=headers).json()
    task = next(t for t in tasks if t["id"] == body["id"])
    statuses = {t["device_id"]: t["status"] for t in task["targets"]}
    assert statuses[dev_a] == "success"
    assert statuses[dev_b] == "failed"


def test_batch_collection_releases_write_lock_between_devices(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """批量采集期间必须释放 SQLite 写锁，否则登录/审计写入会报 database is locked。"""
    headers = _auth(client)
    dev_a, cred_a = _create_device_with_credential(client, headers, "锁测试A", "192.0.2.61")
    dev_b, cred_b = _create_device_with_credential(client, headers, "锁测试B", "192.0.2.62")
    task_ids: list[int] = []

    def _write_from_another_connection() -> None:
        # 独立连接短超时写入：若采集会话仍持有写事务，这里会立刻失败。
        con = sqlite3.connect(str(settings.database.resolved_path), timeout=2)
        try:
            con.execute(
                "UPDATE collection_tasks SET name = name WHERE id = ?",
                (task_ids[0],),
            )
            con.commit()
        finally:
            con.close()

    def fake_execute(db, device_id, credential_id, command, timeout=30):
        _write_from_another_connection()
        return "hostname LOCK-PROBE\n"

    monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)
    created = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={
            "name": "写锁回归采集", "task_type": "config",
            "device_ids": [dev_a, dev_b], "credential_ids": [cred_a, cred_b],
        },
    )
    assert created.status_code == 200, created.text
    task_ids.append(created.json()["id"])

    ran = client.post(f"/api/v1/collection/tasks/{task_ids[0]}/run", headers=headers)
    assert ran.status_code == 200, ran.text
    assert ran.json()["status"] == "success"


def test_interface_status_collection_writes_real_state(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """端口状态采集应把设备上报的运行状态写入接口台账。"""
    headers = _auth(client)
    device_id, cred_id = _create_device_with_credential(client, headers, "状态采集设备", "192.0.2.51")

    # 预置一条配置备份，接口台账由配置同步建立
    client.post(
        "/api/v1/backups", headers=headers,
        json={
            "device_id": device_id,
            "config_text": "interface GigabitEthernet0/0/1\n undo shutdown\n",
        },
    )

    def fake_many(db, device_id, credential_id, commands, timeout=30):
        outputs = {}
        for cmd in commands:
            if cmd == "display interface":
                outputs[cmd] = (
                    "GigabitEthernet0/0/1 current state : UP\n"
                    "Line protocol current state : UP\n"
                    "Description:test\n"
                    "1000Mb/s-speed mode, full-duplex mode, link type is auto negotiation\n"
                )
            else:
                outputs[cmd] = "interface GigabitEthernet0/0/1\n undo shutdown\n"
        return outputs

    monkeypatch.setattr(collector_service, "_ssh_execute_many", fake_many)

    resp = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/collect-status",
        headers=headers, json={"credential_id": cred_id},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["parsed"] >= 1

    interfaces = client.get(
        f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers
    ).json()
    item = next(i for i in interfaces["items"] if i["name"] == "GigabitEthernet0/0/1")
    assert item["status"] == "up"
    assert item["speed"] == "1Gbps"
    assert item["duplex"] == "full"
    assert interfaces["summary"]["up"] == 1
    assert interfaces["summary"]["unknown"] == 0


def test_topology_analysis_returns_draft_without_writing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """分析接口只返回草稿，不写入拓扑与 IPAM。"""
    headers = _auth(client)
    device_id, cred_id = _create_device_with_credential(client, headers, "分析设备", "192.0.2.61")
    client.post(
        "/api/v1/backups", headers=headers,
        json={
            "device_id": device_id,
            "config_text": (
                "interface Vlanif1\n ip address 10.1.1.1 255.255.255.0\n"
            ),
        },
    )
    topo = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "分析用拓扑", "category": "lan"},
    )
    assert topo.status_code == 200, topo.text
    topo_id = topo.json()["id"]

    resp = client.post(
        f"/api/v1/topology/{topo_id}/analysis", headers=headers,
        json={"device_ids": [device_id]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["summary"]["prefix_count"] >= 1
    # 草稿阶段不应写入网段
    prefixes = client.get("/api/v1/ipam/prefixes", headers=headers).json()
    assert all(p["cidr"] != "10.1.1.0/24" for p in prefixes)


def test_topology_analysis_defaults_to_topology_devices(client: TestClient):
    """不指定设备时，默认分析拓扑内已关联的设备。"""
    headers = _auth(client)
    device_id, _ = _create_device_with_credential(client, headers, "默认分析设备", "192.0.2.62")
    client.post(
        "/api/v1/backups", headers=headers,
        json={
            "device_id": device_id,
            "config_text": "interface Vlanif1\n ip address 10.3.1.1 255.255.255.0\n",
        },
    )
    topo = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "默认分析拓扑", "category": "lan"},
    )
    topo_id = topo.json()["id"]
    # 把设备加入拓扑节点
    node = client.post(
        f"/api/v1/topology/{topo_id}/nodes", headers=headers,
        json={"device_id": device_id},
    )
    assert node.status_code == 200, node.text

    resp = client.post(
        f"/api/v1/topology/{topo_id}/analysis", headers=headers, json={"device_ids": []},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["summary"]["device_count"] == 1
    assert body["summary"]["prefix_count"] >= 1


def test_topology_analysis_apply_creates_link_and_prefix(
    client: TestClient,
):
    """确认后把勾选的草稿写入拓扑连线与 IPAM 网段。"""
    headers = _auth(client)
    dev_a, _ = _create_device_with_credential(client, headers, "落库设备A", "192.0.2.71")
    dev_b, _ = _create_device_with_credential(client, headers, "落库设备B", "192.0.2.72")

    for device_id, ip in ((dev_a, "10.2.1.1"), (dev_b, "10.2.1.2")):
        client.post(
            "/api/v1/backups", headers=headers,
            json={
                "device_id": device_id,
                "config_text": f"interface Vlanif1\n ip address {ip} 255.255.255.0\n",
            },
        )

    topo = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "落库拓扑", "category": "lan"},
    )
    topo_id = topo.json()["id"]

    analysis = client.post(
        f"/api/v1/topology/{topo_id}/analysis", headers=headers,
        json={"device_ids": [dev_a, dev_b]},
    ).json()
    low_links = [l for l in analysis["links"] if l["confidence"] == "low"]
    assert low_links, "同网段的设备应推断出低置信度线路"

    link_key = (
        f"{low_links[0]['source_device_id']}:{low_links[0]['source_interface']}->"
        f"{low_links[0]['target_device_id']}:{low_links[0]['target_interface']}"
    )
    applied = client.post(
        f"/api/v1/topology/{topo_id}/analysis/apply", headers=headers,
        json={
            "link_keys": [link_key],
            "prefix_cidrs": ["10.2.1.0/24"],
            "create_missing_nodes": True,
            "device_ids": [dev_a, dev_b],
        },
    )
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["created_edges"] == 1
    assert result["created_links"] == 1
    assert result["created_prefixes"] == 1

    edges = client.get(f"/api/v1/topology/{topo_id}/edges", headers=headers).json()
    assert len(edges) == 1
    nodes = client.get(f"/api/v1/topology/{topo_id}/nodes", headers=headers).json()
    assert len(nodes) == 2
    prefixes = client.get("/api/v1/ipam/prefixes", headers=headers).json()
    assert any(p["cidr"] == "10.2.1.0/24" for p in prefixes)


def test_topology_analysis_falls_back_to_collected_devices(client: TestClient):
    """拓扑未关联设备节点时，自动回退到已采集配置的设备。

    回归：用户已执行拓扑发现采集（3 台设备都有备份与 discovery 结果），
    但拓扑内没有设备节点，此前分析返回空并误提示"请先执行拓扑发现采集"。
    """
    headers = _auth(client)
    device_id, _ = _create_device_with_credential(client, headers, "回退分析设备", "192.0.2.71")
    client.post(
        "/api/v1/backups", headers=headers,
        json={
            "device_id": device_id,
            "config_text": "interface Vlanif1\n ip address 10.5.1.1 255.255.255.0\n",
        },
    )
    topo = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "无节点分析拓扑", "category": "lan"},
    ).json()
    topo_id = topo["id"]

    # 不建任何节点，也不指定 device_ids
    resp = client.post(
        f"/api/v1/topology/{topo_id}/analysis", headers=headers, json={"device_ids": []},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["summary"]["device_count"] >= 1
    assert any(d["device_id"] == device_id for d in body["analyzed_devices"])
    assert body["summary"]["prefix_count"] >= 1


def test_topology_analysis_with_selected_devices(client: TestClient):
    """显式指定 device_ids 时只分析所选设备，且支持全选。"""
    headers = _auth(client)
    dev_a, _ = _create_device_with_credential(client, headers, "选择分析设备A", "192.0.2.72")
    dev_b, _ = _create_device_with_credential(client, headers, "选择分析设备B", "192.0.2.73")
    client.post(
        "/api/v1/backups", headers=headers,
        json={"device_id": dev_a, "config_text": "interface Vlanif1\n ip address 10.7.1.1 255.255.255.0\n"},
    )
    client.post(
        "/api/v1/backups", headers=headers,
        json={"device_id": dev_b, "config_text": "interface Vlanif1\n ip address 10.8.1.1 255.255.255.0\n"},
    )
    topo = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "选择分析拓扑", "category": "lan"},
    ).json()
    topo_id = topo["id"]

    # 1) 可选设备端点：应包含两台设备，且标记有备份
    opts = client.get(f"/api/v1/topology/{topo_id}/analysis/devices", headers=headers).json()
    opt_ids = [o["device_id"] for o in opts]
    assert dev_a in opt_ids and dev_b in opt_ids
    assert all(o["has_backup"] for o in opts if o["device_id"] in (dev_a, dev_b))

    # 2) 只选设备 A：分析结果应只包含 A 的网段，不含 B 的
    resp = client.post(
        f"/api/v1/topology/{topo_id}/analysis", headers=headers,
        json={"device_ids": [dev_a]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [d["device_id"] for d in body["analyzed_devices"]] == [dev_a]
    cidrs = [p["cidr"] for p in body["prefixes"]]
    assert "10.7.1.0/24" in cidrs
    assert "10.8.1.0/24" not in cidrs

    # 3) 全选（两台）：结果应包含两台设备
    resp_all = client.post(
        f"/api/v1/topology/{topo_id}/analysis", headers=headers,
        json={"device_ids": [dev_a, dev_b]},
    )
    assert resp_all.status_code == 200
    body_all = resp_all.json()
    assert set(d["device_id"] for d in body_all["analyzed_devices"]) == {dev_a, dev_b}
    cidrs_all = [p["cidr"] for p in body_all["prefixes"]]
    assert "10.7.1.0/24" in cidrs_all and "10.8.1.0/24" in cidrs_all
