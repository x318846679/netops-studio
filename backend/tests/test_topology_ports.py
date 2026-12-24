"""拓扑端口级连接 MVP：接口绑定、端点台账、归属与占用校验。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _device(client: TestClient, headers: dict[str, str], name: str) -> int:
    return client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch"},
    ).json()["id"]


def _iface(client: TestClient, headers: dict[str, str], device_id: int, name: str) -> int:
    resp = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers,
        json={"name": name, "interface_type": "gigabitethernet", "status": "up"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_bind_edge_ports_creates_link_endpoints_and_blocks_occupancy(client: TestClient):
    headers = _auth(client)
    d1, d2, d3 = (_device(client, headers, f"端口绑定设备{i}") for i in (1, 2, 3))
    p1 = _iface(client, headers, d1, "GE0/0/1")
    p2 = _iface(client, headers, d2, "GE0/0/2")
    p3 = _iface(client, headers, d2, "GE0/0/3")
    p4 = _iface(client, headers, d3, "GE0/0/4")

    tid = client.post("/api/v1/topology", headers=headers, json={"name": "端口绑定拓扑"}).json()["id"]
    try:
        n1 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": d1}).json()["id"]
        n2 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": d2}).json()["id"]
        n3 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers, json={"device_id": d3}).json()["id"]
        e1 = client.post(f"/api/v1/topology/{tid}/edges", headers=headers, json={
            "source_node_id": n1, "target_node_id": n2, "is_decorative": True,
        }).json()["id"]
        e2 = client.post(f"/api/v1/topology/{tid}/edges", headers=headers, json={
            "source_node_id": n2, "target_node_id": n3, "is_decorative": True,
        }).json()["id"]

        # 接口归属错误被拒绝
        bad = client.put(f"/api/v1/topology/{tid}/edges/{e1}/ports", headers=headers,
                         json={"source_interface_id": p2, "target_interface_id": p2})
        assert bad.status_code == 409
        assert "不属于" in bad.json()["message"]

        # 正确绑定：创建链路台账 + 两端端点，并返回端口标签
        bound = client.put(f"/api/v1/topology/{tid}/edges/{e1}/ports", headers=headers,
                           json={"source_interface_id": p1, "target_interface_id": p2})
        assert bound.status_code == 200, bound.text
        assert bound.json()["link_id"] is not None
        assert bound.json()["is_decorative"] is False
        assert bound.json()["source_port"] == "GE0/0/1"
        assert bound.json()["target_port"] == "GE0/0/2"
        assert bound.json()["port_label"] == "GE0/0/1至GE0/0/2"

        # 同一端口再被另一条连线占用时拒绝
        occupied = client.put(f"/api/v1/topology/{tid}/edges/{e2}/ports", headers=headers,
                              json={"source_interface_id": p2, "target_interface_id": p4})
        assert occupied.status_code == 409
        assert "已被其他链路占用" in occupied.json()["message"]

        # 改用空闲端口成功，且原链路端口仍保留
        ok2 = client.put(f"/api/v1/topology/{tid}/edges/{e2}/ports", headers=headers,
                         json={"source_interface_id": p3, "target_interface_id": p4})
        assert ok2.status_code == 200, ok2.text
        edges = client.get(f"/api/v1/topology/{tid}/edges", headers=headers).json()
        assert {e["id"]: e["port_label"] for e in edges} == {
            e1: "GE0/0/1至GE0/0/2", e2: "GE0/0/3至GE0/0/4",
        }

        # 解除端口绑定
        cleared = client.put(f"/api/v1/topology/{tid}/edges/{e1}/ports", headers=headers,
                             json={"source_interface_id": None, "target_interface_id": None})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["port_label"] is None
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=headers)


def test_bind_edge_ports_rejects_virtual_devices(client: TestClient):
    headers = _auth(client)
    tid = client.post("/api/v1/topology", headers=headers, json={"name": "示意设备端口拒绝"}).json()["id"]
    try:
        n1 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers,
                         json={"node_type": "device", "name": "示意交换机A"}).json()["id"]
        n2 = client.post(f"/api/v1/topology/{tid}/nodes", headers=headers,
                         json={"node_type": "device", "name": "示意交换机B"}).json()["id"]
        eid = client.post(f"/api/v1/topology/{tid}/edges", headers=headers, json={
            "source_node_id": n1, "target_node_id": n2, "is_decorative": True,
        }).json()["id"]
        resp = client.put(f"/api/v1/topology/{tid}/edges/{eid}/ports", headers=headers,
                          json={"source_interface_id": 1, "target_interface_id": 2})
        assert resp.status_code == 409
        assert "真实设备" in resp.json()["message"]
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=headers)
