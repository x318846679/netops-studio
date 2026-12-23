"""第三阶段：网络拓扑测试。"""
from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str) -> int:
    return client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": name, "device_type": "switch"},
    ).json()["id"]


def test_topology_crud(client: TestClient):
    headers = _auth(client)
    created = client.post(
        "/api/v1/topology",
        headers=headers,
        json={"name": "测试拓扑CRUD", "category": "lan", "description": "单测"},
    )
    assert created.status_code == 200, created.text
    tid = created.json()["id"]

    listed = client.get("/api/v1/topology", headers=headers)
    assert listed.status_code == 200
    assert any(t["id"] == tid for t in listed.json())

    updated = client.put(f"/api/v1/topology/{tid}", headers=headers, json={"description": "已更新"})
    assert updated.status_code == 200
    assert updated.json()["description"] == "已更新"

    deleted = client.delete(f"/api/v1/topology/{tid}", headers=headers)
    assert deleted.status_code == 200


def test_node_device_association(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "拓扑关联设备")
    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "测试节点关联", "category": "enterprise"},
    ).json()["id"]

    # 设备节点要么关联真实设备，要么填写名称作为示意设备；两者都没有时拒绝
    bad = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"pos_x": 1, "pos_y": 2})
    assert bad.status_code == 422

    node = client.post(
        f"/api/v1/topology/{tid}/nodes",
        headers=headers,
        json={"device_id": did, "pos_x": 100, "pos_y": 200, "layer": 1},
    )
    assert node.status_code == 200, node.text
    body = node.json()
    assert body["device_id"] == did
    assert body["device_name"] == "拓扑关联设备"
    assert body["pos_x"] == 100

    # 同一设备不能重复添加
    dup = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": did})
    assert dup.status_code == 409


def test_group_node(client: TestClient):
    headers = _auth(client)
    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "测试分组节点", "category": "lan"},
    ).json()["id"]

    group = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"is_group": True, "name": "DMZ 区域", "pos_x": 50, "pos_y": 50},
    )
    assert group.status_code == 200
    assert group.json()["is_group"] is True
    assert group.json()["device_id"] is None

    # 分组节点不允许关联设备
    bad = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"is_group": True, "device_id": 1, "name": "错误分组"},
    )
    assert bad.status_code == 422


def test_point_node(client: TestClient):
    """终端点位：无需真实设备资产即可放入室内布局，且能随快照保存/恢复。"""
    headers = _auth(client)
    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "测试终端点位", "category": "lan"},
    ).json()["id"]

    point = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"node_type": "point", "name": "前台 PC-01", "pos_x": 120, "pos_y": 80},
    )
    assert point.status_code == 200, point.text
    body = point.json()
    assert body["node_type"] == "point"
    assert body["is_group"] is False
    assert body["device_id"] is None
    assert body["name"] == "前台 PC-01"

    # 点位不允许关联真实设备；设备节点既无名称也未关联设备时拒绝
    bad = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"node_type": "point", "name": "非法点位", "device_id": 1},
    )
    assert bad.status_code == 422
    bad_device = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"node_type": "device"},
    )
    assert bad_device.status_code == 422

    # 未命名点位使用默认名称
    unnamed = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers, json={"node_type": "point"},
    )
    assert unnamed.status_code == 200, unnamed.text
    assert unnamed.json()["name"] == "终端点位"

    # 快照/版本恢复保留点位类型
    snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
    assert any(n["node_type"] == "point" for n in snapshot["nodes"])
    saved = client.post(f"/api/v1/topology/{tid}/save", headers=headers)
    assert saved.status_code == 200
    version = saved.json()["version"]
    restored = client.post(
        f"/api/v1/topology/{tid}/restore", headers=headers, json={"version": version},
    )
    assert restored.status_code == 200, restored.text
    nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json()
    assert len(nodes) == 2
    assert all(n["node_type"] == "point" for n in nodes)


def test_node_position_update_and_delete(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "位置测试设备")
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试位置保存"},
    ).json()["id"]
    node = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"device_id": did, "pos_x": 10, "pos_y": 20},
    ).json()

    moved = client.put(
        f"/api/v1/topology/{tid}/nodes/{node['id']}", headers=headers,
        json={"pos_x": 333.5, "pos_y": 444.5},
    )
    assert moved.status_code == 200
    assert moved.json()["pos_x"] == 333.5

    deleted = client.delete(f"/api/v1/topology/{tid}/nodes/{node['id']}", headers=headers)
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json() == []


def test_version_save_restore(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "版本测试设备")
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试版本恢复"},
    ).json()["id"]

    node = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"device_id": did, "pos_x": 100, "pos_y": 100},
    ).json()

    # 保存版本 1
    saved = client.post(f"/api/v1/topology/{tid}/save", headers=headers, params={"description": "v1"})
    assert saved.status_code == 200
    v1 = saved.json()["version"]

    # 删除节点后恢复
    client.delete(f"/api/v1/topology/{tid}/nodes/{node['id']}", headers=headers)
    assert client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json() == []

    restored = client.post(f"/api/v1/topology/{tid}/restore", headers=headers, json={"version": v1})
    assert restored.status_code == 200
    nodes_after = client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json()
    assert len(nodes_after) == 1
    assert nodes_after[0]["device_id"] == did

    versions = client.get(f"/api/v1/topology/{tid}/versions", headers=headers).json()
    assert len(versions) >= 1


def test_snapshot_export_import(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "快照测试设备")
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试快照导出"},
    ).json()["id"]
    client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"device_id": did, "pos_x": 200, "pos_y": 300},
    )

    snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
    assert snapshot["name"] == "测试快照导出"
    assert len(snapshot["nodes"]) == 1
    assert snapshot["nodes"][0]["pos_x"] == 200

    # 导入到另一个拓扑
    tid2 = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试快照导入"},
    ).json()["id"]
    imported = client.put(f"/api/v1/topology/{tid2}/import", headers=headers, json=snapshot)
    assert imported.status_code == 200
    nodes2 = client.get(f"/api/v1/topology/{tid2}/nodes", headers=headers).json()
    assert len(nodes2) == 1
    assert nodes2[0]["device_id"] == did


def test_decorative_edge(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "连线测试设备")
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试连线"},
    ).json()["id"]
    n1 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": did}).json()["id"]
    n2 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"is_group": True, "name": "区域A"}).json()["id"]

    # 非装饰边必须关联链路
    bad = client.post(
        f"/api/v1/topology/{tid}/edges", headers=headers,
        json={"source_node_id": n1, "target_node_id": n2},
    )
    assert bad.status_code == 422

    edge = client.post(
        f"/api/v1/topology/{tid}/edges", headers=headers,
        json={"source_node_id": n1, "target_node_id": n2, "is_decorative": True},
    )
    assert edge.status_code == 200
    assert edge.json()["is_decorative"] is True

    # 删除带连线的节点：节点与其关联边一并移除，另一端节点保留
    deleted = client.delete(f"/api/v1/topology/{tid}/nodes/{n1}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/api/v1/topology/{tid}/edges", headers=headers).json() == []
    remaining_nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json()
    assert [n["id"] for n in remaining_nodes] == [n2]


def test_group_node_rename_and_resize(client: TestClient):
    headers = _auth(client)
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试区域拉伸"},
    ).json()["id"]

    group = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"is_group": True, "name": "办公区", "pos_x": 100, "pos_y": 100},
    )
    assert group.status_code == 200, group.text
    group_body = group.json()
    assert group_body["width"] == 140.0
    assert group_body["height"] == 60.0
    node_id = group_body["id"]

    updated = client.put(
        f"/api/v1/topology/{tid}/nodes/{node_id}", headers=headers,
        json={"name": "研发区域", "width": 320, "height": 180, "pos_x": 260, "pos_y": 190},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "研发区域"
    assert body["width"] == 320
    assert body["height"] == 180
    assert body["pos_x"] == 260
    assert body["pos_y"] == 190

    bad = client.put(
        f"/api/v1/topology/{tid}/nodes/{node_id}", headers=headers, json={"width": 10},
    )
    assert bad.status_code == 422

    did = _create_device(client, headers, "区域尺寸设备")
    device_node = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"device_id": did, "pos_x": 10, "pos_y": 10},
    ).json()
    assert device_node["width"] is None
    dev_updated = client.put(
        f"/api/v1/topology/{tid}/nodes/{device_node['id']}", headers=headers,
        json={"width": 300, "height": 300},
    )
    assert dev_updated.status_code == 200
    assert dev_updated.json()["width"] is None
    assert dev_updated.json()["height"] is None

    snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
    snap_group = next(n for n in snapshot["nodes"] if n["id"] == node_id)
    assert snap_group["width"] == 320
    assert snap_group["height"] == 180


def test_edge_line_style_defaults_straight_and_is_selectable(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "连线样式设备")
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试连线样式"},
    ).json()["id"]
    n1 = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": did},
    ).json()["id"]
    n2 = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"is_group": True, "name": "样式区域"},
    ).json()["id"]

    edge = client.post(
        f"/api/v1/topology/{tid}/edges", headers=headers,
        json={"source_node_id": n1, "target_node_id": n2, "is_decorative": True},
    )
    assert edge.status_code == 200, edge.text
    assert edge.json()["line_style"] == "straight"
    edge_id = edge.json()["id"]

    updated = client.put(
        f"/api/v1/topology/{tid}/edges/{edge_id}", headers=headers,
        json={"line_style": "orthogonal"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["line_style"] == "orthogonal"

    bad = client.put(
        f"/api/v1/topology/{tid}/edges/{edge_id}", headers=headers,
        json={"line_style": "curved"},
    )
    assert bad.status_code == 422

    snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
    assert snapshot["edges"][0]["line_style"] == "orthogonal"

    restored = client.put(
        f"/api/v1/topology/{tid}", headers=headers, json={"description": "保留样式"},
    )
    assert restored.status_code == 200


def _create_printer(client: TestClient, headers: dict[str, str], name: str, ip: str) -> int:
    resp = client.post(
        "/api/v1/printers", headers=headers,
        json={
            "code": f"TOPO-{uuid4().hex[:10]}", "name": name,
            "brand": "HP", "model": "LaserJet", "ip": ip,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_printer_node_association_and_snapshot(client: TestClient):
    headers = _auth(client)
    pid1 = _create_printer(client, headers, "拓扑打印机一号", "192.0.2.61")
    pid2 = _create_printer(client, headers, "拓扑打印机二号", "192.0.2.62")
    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": f"测试打印机关联-{uuid4().hex[:6]}", "category": "lan"},
    ).json()["id"]
    try:
        missing = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "printer", "name": "无打印机"},
        )
        assert missing.status_code == 422
        both = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "printer", "printer_id": pid1, "device_id": 1},
        )
        assert both.status_code == 422
        bad_point = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "point", "printer_id": pid1},
        )
        assert bad_point.status_code == 422
        unknown = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "printer", "printer_id": 99999999},
        )
        assert unknown.status_code == 404

        created = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "printer", "printer_id": pid1, "pos_x": 120, "pos_y": 80},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["node_type"] == "printer"
        assert body["printer_id"] == pid1
        assert body["printer_name"] == "拓扑打印机一号"
        assert body["printer_ip"] == "192.0.2.61"
        assert body["device_ip"] == "192.0.2.61"
        assert body["device_id"] is None
        assert body["device_name"] is None

        duplicate = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "printer", "printer_id": pid1},
        )
        assert duplicate.status_code == 409

        rebound = client.put(
            f"/api/v1/topology/{tid}/nodes/{body['id']}", headers=headers,
            json={"printer_id": pid2},
        )
        assert rebound.status_code == 200, rebound.text
        assert rebound.json()["printer_id"] == pid2
        assert rebound.json()["printer_name"] == "拓扑打印机二号"
        assert rebound.json()["device_ip"] == "192.0.2.62"

        manual = client.put(
            f"/api/v1/topology/{tid}/nodes/{body['id']}", headers=headers,
            json={"printer_id": pid2, "status": "maintenance"},
        )
        assert manual.status_code == 200, manual.text
        assert manual.json()["status"] == "maintenance"

        cleared = client.put(
            f"/api/v1/topology/{tid}/nodes/{body['id']}", headers=headers,
            json={"printer_id": None},
        )
        assert cleared.status_code == 409

        snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
        assert snapshot["nodes"][0]["printer_id"] == pid2
        saved = client.post(f"/api/v1/topology/{tid}/save", headers=headers)
        assert saved.status_code == 200
        restored = client.post(
            f"/api/v1/topology/{tid}/restore", headers=headers,
            json={"version": saved.json()["version"]},
        )
        assert restored.status_code == 200, restored.text
        nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json()
        assert len(nodes) == 1
        assert nodes[0]["node_type"] == "printer"
        assert nodes[0]["printer_id"] == pid2
        assert nodes[0]["printer_name"] == "拓扑打印机二号"
        assert nodes[0]["status"] == "maintenance"
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=headers)
        client.delete(f"/api/v1/printers/{pid1}", headers=headers)
        client.delete(f"/api/v1/printers/{pid2}", headers=headers)


def test_free_device_node_for_pure_drawing(client: TestClient):
    """示意设备：不关联真实资产即可新增、连线、改属性与删除。"""
    headers = _auth(client)
    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "纯绘图拓扑", "category": "lan"},
    ).json()["id"]
    try:
        node = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={
                "node_type": "device", "name": "核心交换机-01", "device_type": "switch",
                "device_ip": "10.0.0.1", "pos_x": 120, "pos_y": 80,
            },
        )
        assert node.status_code == 200, node.text
        body = node.json()
        assert body["device_id"] is None
        assert body["device_name"] is None
        assert body["node_type"] == "device"
        assert body["name"] == "核心交换机-01"
        assert body["device_ip"] == "10.0.0.1"

        second = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "device", "name": "汇聚交换机-A", "device_type": "switch"},
        )
        assert second.status_code == 200, second.text

        # 示意设备之间可创建装饰连线（不关联真实链路），备注可作连线标签
        edge = client.post(
            f"/api/v1/topology/{tid}/edges", headers=headers,
            json={
                "source_node_id": body["id"], "target_node_id": second.json()["id"],
                "is_decorative": True, "notes": "10GE",
            },
        )
        assert edge.status_code == 200, edge.text
        assert edge.json()["is_decorative"] is True
        assert edge.json()["notes"] == "10GE"

        # 属性可改设备类型/IP
        updated = client.put(
            f"/api/v1/topology/{tid}/nodes/{body['id']}", headers=headers,
            json={"device_type": "router", "device_ip": "10.0.0.254"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["device_type"] == "router"
        assert updated.json()["device_ip"] == "10.0.0.254"

        # 示意设备没有设备接口
        iface = client.get(
            f"/api/v1/topology/{tid}/nodes/{body['id']}/interfaces", headers=headers,
        )
        assert iface.status_code == 409

        # 快照导出/导入保留示意设备与连线
        snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
        assert len(snapshot["nodes"]) == 2
        assert all(n["device_id"] is None for n in snapshot["nodes"])
        imported = client.put(f"/api/v1/topology/{tid}/import", headers=headers, json=snapshot)
        assert imported.status_code == 200, imported.text
        nodes_after = client.get(f"/api/v1/topology/{tid}/nodes", headers=headers).json()
        assert len(nodes_after) == 2
        edges_after = client.get(f"/api/v1/topology/{tid}/edges", headers=headers).json()
        assert len(edges_after) == 1
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=headers)


def test_edge_link_role_create_update_and_snapshot(client: TestClient):
    """连线角色（物理/逻辑/冗余）可创建、可编辑、非法值拒绝，并随快照保存。"""
    headers = _auth(client)
    tid = client.post(
        "/api/v1/topology", headers=headers, json={"name": "测试连线角色"},
    ).json()["id"]
    try:
        n1 = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "device", "name": "防火墙", "device_type": "firewall"},
        ).json()["id"]
        n2 = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=headers,
            json={"node_type": "device", "name": "核心交换机", "device_type": "switch"},
        ).json()["id"]
        created = client.post(
            f"/api/v1/topology/{tid}/edges", headers=headers,
            json={
                "source_node_id": n1, "target_node_id": n2,
                "is_decorative": True, "link_role": "backup", "notes": "10GE",
            },
        )
        assert created.status_code == 200, created.text
        assert created.json()["link_role"] == "backup"

        # 默认角色为 auto
        default_edge = client.post(
            f"/api/v1/topology/{tid}/edges", headers=headers,
            json={"source_node_id": n1, "target_node_id": n2, "is_decorative": True},
        )
        assert default_edge.status_code == 200, default_edge.text
        assert default_edge.json()["link_role"] == "auto"

        updated = client.put(
            f"/api/v1/topology/{tid}/edges/{created.json()['id']}", headers=headers,
            json={"link_role": "logical"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["link_role"] == "logical"

        bad = client.put(
            f"/api/v1/topology/{tid}/edges/{created.json()['id']}", headers=headers,
            json={"link_role": "invalid"},
        )
        assert bad.status_code == 422

        snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=headers).json()
        roles = sorted(edge["link_role"] for edge in snapshot["edges"])
        assert roles == ["auto", "logical"]
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=headers)
