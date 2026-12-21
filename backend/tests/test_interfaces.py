"""设备接口图形化展示：配置解析、差异同步、人工设置与拓扑统计。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.services.interface_service import (
    normalize_interface_type,
    parse_config_interfaces,
)

HUAWEI_CONFIG = """
sysname Core-Switch
#
interface GigabitEthernet0/0/1
 description to-access-switch
 port link-mode bridge
 speed 1000
 duplex full
 mac-address 0023-8977-1a01
#
interface GigabitEthernet0/0/2
 shutdown
#
interface Ten-GigabitEthernet1/0/1
 description uplink
#
interface Vlanif10
 ip address 192.168.10.1 255.255.255.0
#
interface LoopBack0
 ip address 1.1.1.1 32
#
"""

CISCO_CONFIG = """
!
interface GigabitEthernet0/1
 description wan-uplink
 ip address 10.1.1.2 255.255.255.252
 duplex auto
 speed 1000
!
interface GigabitEthernet0/2
 shutdown
!
interface Loopback0
 ip address 2.2.2.2 255.255.255.255
!
"""


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _make_device(client: TestClient, headers: dict[str, str], name: str, interfaces=None) -> int:
    resp = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={
            "name": name,
            "device_type": "switch",
            "management_ip": "10.10.0.1",
            "interfaces": interfaces or [],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


# ---------- 解析器 ----------

def test_parse_huawei_config():
    parsed = parse_config_interfaces(HUAWEI_CONFIG)
    names = [p.name for p in parsed]
    assert names == [
        "GigabitEthernet0/0/1",
        "GigabitEthernet0/0/2",
        "Ten-GigabitEthernet1/0/1",
        "Vlanif10",
        "LoopBack0",
    ]
    first = parsed[0]
    assert first.description == "to-access-switch"
    assert first.speed == "1Gbps"
    assert first.duplex == "full"
    assert first.mac_address == "00:23:89:77:1a:01"
    assert first.interface_type == "gigabitethernet"
    assert first.if_index == 1

    # shutdown 段落 -> 管理状态 down
    assert parsed[1].admin_status == "down"

    # 逻辑口：类型与 VLAN 推断
    vlanif = parsed[3]
    assert vlanif.interface_type == "vlan"
    assert vlanif.vlan_id == 10
    assert vlanif.ip_address == "192.168.10.1/24"
    assert parsed[4].interface_type == "loopback"
    assert parsed[4].ip_address == "1.1.1.1/32"
    assert parsed[2].interface_type == "tengigabitethernet"


def test_parse_cisco_config():
    parsed = parse_config_interfaces(CISCO_CONFIG)
    names = [p.name for p in parsed]
    assert names == ["GigabitEthernet0/1", "GigabitEthernet0/2", "Loopback0"]
    assert parsed[0].description == "wan-uplink"
    assert parsed[0].ip_address == "10.1.1.2/30"
    assert parsed[0].duplex == "auto"
    assert parsed[0].speed == "1Gbps"
    assert parsed[1].admin_status == "down"
    assert parsed[2].interface_type == "loopback"


def test_normalize_interface_type():
    assert normalize_interface_type("GigabitEthernet0/0/1") == "gigabitethernet"
    assert normalize_interface_type("GE0/0/1") == "gigabitethernet"
    assert normalize_interface_type("Ten-GigabitEthernet1/0/1") == "tengigabitethernet"
    assert normalize_interface_type("Eth-Trunk1") == "trunk"
    assert normalize_interface_type("Vlanif100") == "vlan"
    assert normalize_interface_type("LoopBack0") == "loopback"
    assert normalize_interface_type("SomethingElse") == "other"


# ---------- 接口台账与统计 ----------

def test_interface_list_summary(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "接口统计交换机", interfaces=[
        {"name": "GE0/0/1", "status": "up", "admin_status": "up"},
        {"name": "GE0/0/2", "status": "down", "admin_status": "up"},
        {"name": "GE0/0/3", "status": "up", "admin_status": "down"},
        {"name": "GE0/0/4", "status": None},
    ])

    resp = client.get(f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["items"]) == 4
    summary = body["summary"]
    assert summary["total"] == 4
    assert summary["up"] == 2
    assert summary["down"] == 1
    assert summary["unknown"] == 1
    assert summary["admin_down"] == 1
    assert summary["manual_count"] == 4


def test_manual_interface_crud_marks_locked_fields(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "人工接口交换机")

    created = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces",
        headers=headers,
        json={"name": "GE0/0/9", "interface_type": "gigabitethernet", "status": "up",
              "description": "人工登记"},
    )
    assert created.status_code == 200, created.text
    iface_id = created.json()["id"]
    assert created.json()["source"] == "manual"

    updated = client.put(
        f"/api/v1/assets/devices/{device_id}/interfaces/{iface_id}",
        headers=headers,
        json={"description": "现场改过"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["description"] == "现场改过"
    assert "description" in updated.json()["manual_fields"]

    deleted = client.delete(
        f"/api/v1/assets/devices/{device_id}/interfaces/{iface_id}", headers=headers
    )
    assert deleted.status_code == 200


# ---------- 配置分析与同步 ----------

def test_analyze_and_sync_from_collected_config(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "配置分析交换机")

    backup = client.post(
        "/api/v1/backups",
        headers=headers,
        json={"device_id": device_id, "config_text": HUAWEI_CONFIG, "notes": "采集测试"},
    )
    assert backup.status_code == 200, backup.text

    analysis = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/analyze",
        headers=headers,
        json={},
    )
    assert analysis.status_code == 200, analysis.text
    body = analysis.json()
    assert body["parsed_count"] == 5
    assert len(body["added"]) == 5
    assert body["changed"] == []
    assert body["removed"] == []

    sync = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/sync",
        headers=headers,
        json={},
    )
    assert sync.status_code == 200, sync.text
    result = sync.json()
    assert result["created"] == 5
    assert result["removed"] == 0
    assert len(result["items"]) == 5
    assert all(i["source"] == "config" for i in result["items"])

    # 再分析一次应全部无变化
    again = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/analyze",
        headers=headers,
        json={},
    ).json()
    assert len(again["added"]) == 0
    assert again["changed"] == []
    assert len(again["unchanged"]) == 5


def test_sync_updates_fields_and_skips_manual_lock(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "同步字段交换机")

    client.post(
        "/api/v1/backups",
        headers=headers,
        json={"device_id": device_id, "config_text": HUAWEI_CONFIG},
    )
    client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/sync",
        headers=headers,
        json={},
    )

    # 人工修改描述 -> 该字段被锁定
    items = client.get(
        f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers
    ).json()["items"]
    target = next(i for i in items if i["name"] == "GigabitEthernet0/0/1")
    updated = client.put(
        f"/api/v1/assets/devices/{device_id}/interfaces/{target['id']}",
        headers=headers,
        json={"description": "人工标注的上联口"},
    )
    assert updated.status_code == 200, updated.text

    # 配置变化：描述被改、速率被改，并新增一个接口
    changed_config = HUAWEI_CONFIG.replace(
        " description to-access-switch", " description to-core-sw"
    ).replace(" speed 1000", " speed 100").replace(
        "interface Ten-GigabitEthernet1/0/1", "interface GigabitEthernet0/0/3\n description new-port\n#\ninterface Ten-GigabitEthernet1/0/1"
    )
    client.post(
        "/api/v1/backups",
        headers=headers,
        json={"device_id": device_id, "config_text": changed_config},
    )

    analysis = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/analyze",
        headers=headers,
        json={},
    ).json()
    changed_fields = {(d["name"], d["field"]) for d in analysis["changed"]}
    assert ("GigabitEthernet0/0/1", "description") in changed_fields
    assert ("GigabitEthernet0/0/1", "speed") in changed_fields
    assert any(a["name"] == "GigabitEthernet0/0/3" for a in analysis["added"])

    sync = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/sync",
        headers=headers,
        json={},
    ).json()
    assert sync["created"] == 1
    assert sync["skipped_locked"] == 1

    final = {i["name"]: i for i in client.get(
        f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers
    ).json()["items"]}
    # 人工锁定的描述保持不变
    assert final["GigabitEthernet0/0/1"]["description"] == "人工标注的上联口"
    # 未锁定的速率被配置覆盖
    assert final["GigabitEthernet0/0/1"]["speed"] == "100Mbps"
    assert "GigabitEthernet0/0/3" in final


def test_sync_prune_removes_only_config_sourced(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "清理接口交换机")

    client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces",
        headers=headers,
        json={"name": "GE9/9/9", "status": "up"},
    )
    client.post(
        "/api/v1/backups",
        headers=headers,
        json={"device_id": device_id, "config_text": HUAWEI_CONFIG},
    )
    client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/sync",
        headers=headers,
        json={},
    )

    # 配置里去掉 GigabitEthernet0/0/2
    reduced = "\n".join(
        line for line in HUAWEI_CONFIG.splitlines()
        if "GigabitEthernet0/0/2" not in line and "shutdown" not in line
    )
    client.post(
        "/api/v1/backups",
        headers=headers,
        json={"device_id": device_id, "config_text": reduced},
    )

    analysis = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/analyze",
        headers=headers,
        json={},
    ).json()
    assert "GigabitEthernet0/0/2" in analysis["removed"]
    # 人工登记的接口不出现在「消失」列表里
    assert "GE9/9/9" not in analysis["removed"]

    sync = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/sync",
        headers=headers,
        json={"prune": True},
    ).json()
    assert sync["removed"] == 1

    names = [i["name"] for i in client.get(
        f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers
    ).json()["items"]]
    assert "GigabitEthernet0/0/2" not in names
    assert "GE9/9/9" in names


def test_analyze_without_backup_returns_conflict(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "无备份交换机")
    resp = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces/analyze",
        headers=headers,
        json={},
    )
    assert resp.status_code == 409, resp.text


# ---------- 拓扑联动 ----------

def test_topology_node_interface_counts_and_list(client: TestClient):
    headers = _auth(client)
    device_id = _make_device(client, headers, "拓扑接口交换机", interfaces=[
        {"name": "GE0/0/1", "status": "up"},
        {"name": "GE0/0/2", "status": "down"},
        {"name": "GE0/0/3", "status": "up"},
    ])

    topo = client.post("/api/v1/topology", headers=headers, json={"name": "接口拓扑", "category": "lan"})
    assert topo.status_code == 200, topo.text
    topo_id = topo.json()["id"]

    node = client.post(
        f"/api/v1/topology/{topo_id}/nodes",
        headers=headers,
        json={"device_id": device_id, "pos_x": 100, "pos_y": 100},
    )
    assert node.status_code == 200, node.text
    node_id = node.json()["id"]
    assert node.json()["interface_count"] == 3
    assert node.json()["interface_up_count"] == 2
    assert node.json()["interface_down_count"] == 1

    nodes = client.get(f"/api/v1/topology/{topo_id}/nodes", headers=headers).json()
    assert nodes[0]["interface_count"] == 3
    assert nodes[0]["interface_up_count"] == 2

    resp = client.get(f"/api/v1/topology/{topo_id}/nodes/{node_id}/interfaces", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["items"]) == 3
    assert body["summary"]["total"] == 3
    assert body["summary"]["up"] == 2
    assert body["summary"]["down"] == 1


def test_topology_group_node_has_no_interfaces(client: TestClient):
    headers = _auth(client)
    topo = client.post("/api/v1/topology", headers=headers, json={"name": "分组拓扑", "category": "lan"})
    topo_id = topo.json()["id"]
    group = client.post(
        f"/api/v1/topology/{topo_id}/nodes",
        headers=headers,
        json={"is_group": True, "name": "核心区"},
    )
    node_id = group.json()["id"]
    resp = client.get(f"/api/v1/topology/{topo_id}/nodes/{node_id}/interfaces", headers=headers)
    assert resp.status_code == 409, resp.text
