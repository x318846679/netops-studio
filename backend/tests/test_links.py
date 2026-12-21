"""第五阶段：链路管理测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str) -> int:
    return client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch"},
    ).json()["id"]


def test_link_crud(client: TestClient):
    headers = _auth(client)
    created = client.post(
        "/api/v1/links", headers=headers,
        json={"name": "测试链路CRUD", "link_type": "wan", "bandwidth": "100Mbps", "provider": "测试运营商"},
    )
    assert created.status_code == 200, created.text
    lid = created.json()["id"]

    assert client.get("/api/v1/links", headers=headers).json()["total"] >= 1

    updated = client.put(f"/api/v1/links/{lid}", headers=headers, json={"bandwidth": "1Gbps"})
    assert updated.status_code == 200
    assert updated.json()["bandwidth"] == "1Gbps"

    assert client.delete(f"/api/v1/links/{lid}", headers=headers).status_code == 200


def test_link_with_endpoints(client: TestClient):
    headers = _auth(client)
    d1 = _create_device(client, headers, "链路端点设备A")
    d2 = _create_device(client, headers, "链路端点设备B")
    iface = client.post(
        f"/api/v1/assets/devices/{d1}/interfaces", headers=headers,
        json={"name": "GE0/0/1"},
    ).json()

    created = client.post(
        "/api/v1/links", headers=headers,
        json={
            "name": "测试端点链路", "link_type": "physical",
            "endpoints": [
                {"device_id": d1, "interface_id": iface["id"], "role": "A"},
                {"device_id": d2, "role": "B"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert len(body["endpoints"]) == 2
    assert body["endpoints"][0]["device_name"] == "链路端点设备A"
    assert any(e["interface_name"] == "GE0/0/1" for e in body["endpoints"])
    assert body["port_label"] == "GE0/0/1"
    assert body["endpoint_label"] == "链路端点设备A GE0/0/1至链路端点设备B"

    # 重复角色被拒绝
    dup = client.post(
        "/api/v1/links", headers=headers,
        json={
            "name": "重复角色链路", "link_type": "physical",
            "endpoints": [
                {"device_id": d1, "role": "A"},
                {"device_id": d2, "role": "A"},
            ],
        },
    )
    assert dup.status_code == 422

    # 接口不属于设备被拒绝
    bad = client.post(
        "/api/v1/links", headers=headers,
        json={
            "name": "错误接口链路", "link_type": "physical",
            "endpoints": [{"device_id": d2, "interface_id": iface["id"], "role": "A"}],
        },
    )
    assert bad.status_code == 409


def test_endpoint_management(client: TestClient):
    headers = _auth(client)
    d1 = _create_device(client, headers, "端点管理设备A")
    d2 = _create_device(client, headers, "端点管理设备B")
    lid = client.post(
        "/api/v1/links", headers=headers,
        json={"name": "端点管理链路", "link_type": "fiber"},
    ).json()["id"]

    ep = client.post(
        f"/api/v1/links/{lid}/endpoints", headers=headers,
        json={"device_id": d1, "role": "A"},
    )
    assert ep.status_code == 200
    epid = ep.json()["id"]

    dup = client.post(
        f"/api/v1/links/{lid}/endpoints", headers=headers,
        json={"device_id": d2, "role": "A"},
    )
    assert dup.status_code == 409

    updated = client.put(
        f"/api/v1/links/{lid}/endpoints/{epid}", headers=headers,
        json={"device_id": d2, "notes": "改为 B 设备"},
    )
    assert updated.status_code == 200
    assert updated.json()["device_id"] == d2

    assert client.delete(f"/api/v1/links/{lid}/endpoints/{epid}", headers=headers).status_code == 200


def test_fault_lifecycle(client: TestClient):
    headers = _auth(client)
    lid = client.post(
        "/api/v1/links", headers=headers,
        json={"name": "故障测试链路", "link_type": "wan"},
    ).json()["id"]

    fault = client.post(
        f"/api/v1/links/{lid}/faults", headers=headers,
        json={"severity": "critical", "description": "光纤中断"},
    )
    assert fault.status_code == 200
    fid = fault.json()["id"]

    # 记录故障后链路状态自动变为 down
    link = client.get(f"/api/v1/links/{lid}", headers=headers).json()
    assert link["status"] == "down"
    assert link["active_fault_count"] == 1

    faults = client.get(f"/api/v1/links/{lid}/faults", headers=headers).json()
    assert len(faults) == 1

    resolved = client.post(
        f"/api/v1/links/{lid}/faults/{fid}/resolve", headers=headers,
        json={"link_status": "active"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["resolved_at"] is not None

    link2 = client.get(f"/api/v1/links/{lid}", headers=headers).json()
    assert link2["status"] == "active"
    assert link2["active_fault_count"] == 0


def test_redundant_link(client: TestClient):
    headers = _auth(client)
    main = client.post(
        "/api/v1/links", headers=headers,
        json={"name": "主链路", "link_type": "wan"},
    ).json()
    backup = client.post(
        "/api/v1/links", headers=headers,
        json={"name": "备链路", "link_type": "wan", "redundant_link_id": main["id"]},
    )
    assert backup.status_code == 200
    assert backup.json()["redundant_link_name"] == "主链路"

    # 主链路被引用，删除应被拦截
    check = client.get(f"/api/v1/links/{main['id']}/delete-check", headers=headers).json()
    assert check["can_delete"] is False

    delete = client.delete(f"/api/v1/links/{main['id']}", headers=headers)
    assert delete.status_code == 409


def test_topology_link_integration(client: TestClient):
    headers = _auth(client)
    did = _create_device(client, headers, "链路联动设备")
    lid = client.post(
        "/api/v1/links", headers=headers,
        json={"name": "联动链路", "link_type": "ethernet"},
    ).json()["id"]

    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "链路联动拓扑"},
    ).json()["id"]
    n1 = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": did},
    ).json()["id"]
    n2 = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers,
        json={"is_group": True, "name": "远程区域"},
    ).json()["id"]

    # 拓扑边关联真实链路
    edge = client.post(
        f"/api/v1/topology/{tid}/edges", headers=headers,
        json={"source_node_id": n1, "target_node_id": n2, "link_id": lid},
    )
    assert edge.status_code == 200
    assert edge.json()["link_name"] == "联动链路"
    assert edge.json()["link_type"] == "ethernet"

    # 链路被拓扑引用，删除应被拦截
    check = client.get(f"/api/v1/links/{lid}/delete-check", headers=headers).json()
    assert check["can_delete"] is False


def test_link_port_to_port_labels_and_topology_edge_ports(client: TestClient):
    headers = _auth(client)
    d1 = _create_device(client, headers, "端口设备A")
    d2 = _create_device(client, headers, "端口设备B")
    iface_a = client.post(
        f"/api/v1/assets/devices/{d1}/interfaces", headers=headers,
        json={"name": "GE0/0/1"},
    ).json()
    iface_b = client.post(
        f"/api/v1/assets/devices/{d2}/interfaces", headers=headers,
        json={"name": "GE0/0/2"},
    ).json()
    created = client.post(
        "/api/v1/links", headers=headers,
        json={
            "name": "端口链路", "link_type": "physical",
            "endpoints": [
                {"device_id": d1, "interface_id": iface_a["id"], "role": "A"},
                {"device_id": d2, "interface_id": iface_b["id"], "role": "B"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    link = created.json()
    assert link["port_label"] == "GE0/0/1至GE0/0/2"
    assert link["endpoint_label"] == "端口设备A GE0/0/1至端口设备B GE0/0/2"

    tid = client.post(
        "/api/v1/topology", headers=headers,
        json={"name": "端口拓扑", "category": "lan"},
    ).json()["id"]
    n1 = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": d1},
    ).json()["id"]
    n2 = client.post(
        f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": d2},
    ).json()["id"]

    forward = client.post(
        f"/api/v1/topology/{tid}/edges", headers=headers,
        json={"source_node_id": n1, "target_node_id": n2, "link_id": link["id"]},
    )
    assert forward.status_code == 200, forward.text
    edge_body = forward.json()
    assert edge_body["source_port"] == "GE0/0/1"
    assert edge_body["target_port"] == "GE0/0/2"
    assert edge_body["port_label"] == "GE0/0/1至GE0/0/2"

    reverse = client.post(
        f"/api/v1/topology/{tid}/edges", headers=headers,
        json={"source_node_id": n2, "target_node_id": n1, "link_id": link["id"]},
    )
    assert reverse.status_code == 200, reverse.text
    reverse_body = reverse.json()
    assert reverse_body["source_port"] == "GE0/0/2"
    assert reverse_body["target_port"] == "GE0/0/1"
    assert reverse_body["port_label"] == "GE0/0/2至GE0/0/1"

    edges = client.get(f"/api/v1/topology/{tid}/edges", headers=headers).json()
    labels = {e["id"]: e["port_label"] for e in edges}
    assert labels[edge_body["id"]] == "GE0/0/1至GE0/0/2"
    assert labels[reverse_body["id"]] == "GE0/0/2至GE0/0/1"
