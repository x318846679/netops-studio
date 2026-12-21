"""第六阶段：机房机柜测试。"""
from __future__ import annotations

from itertools import count

from fastapi.testclient import TestClient


_name_seq = count(1)


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str) -> int:
    return client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch"},
    ).json()["id"]


def _setup_room_rack(client: TestClient, headers: dict[str, str], site_id: int = 1, total_u: int = 42):
    suffix = f"{total_u}-{next(_name_seq)}"
    room = client.post(
        "/api/v1/racks/rooms", headers=headers,
        json={"site_id": site_id, "name": f"测试机房{suffix}"},
    ).json()
    rack = client.post(
        "/api/v1/racks", headers=headers,
        json={"room_id": room["id"], "name": f"测试机柜{suffix}", "total_u": total_u},
    ).json()
    return room, rack


def test_hierarchy_sites_rooms(client: TestClient):
    headers = _auth(client)
    sites = client.get("/api/v1/racks/sites", headers=headers)
    assert sites.status_code == 200
    assert any(s["name"] == "总部机房" for s in sites.json())

    room = client.post(
        "/api/v1/racks/rooms", headers=headers,
        json={"site_id": 1, "name": "层级测试机房"},
    )
    assert room.status_code == 200
    rooms = client.get("/api/v1/racks/rooms", headers=headers, params={"site_id": 1}).json()
    assert any(r["name"] == "层级测试机房" for r in rooms)

    dup = client.post(
        "/api/v1/racks/rooms", headers=headers,
        json={"site_id": 1, "name": "层级测试机房"},
    )
    assert dup.status_code == 409


def test_rack_crud_and_view(client: TestClient):
    headers = _auth(client)
    room, rack = _setup_room_rack(client, headers, total_u=20)
    assert rack["total_u"] == 20

    view = client.get(f"/api/v1/racks/{rack['id']}", headers=headers).json()
    assert len(view["units"]) == 20
    assert all(u["position"] == i + 1 for i, u in enumerate(view["units"]))

    updated = client.put(
        f"/api/v1/racks/{rack['id']}", headers=headers, json={"name": "改名机柜"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "改名机柜"

    assert len(client.get("/api/v1/racks", headers=headers).json()) >= 1


def test_install_u_allocation(client: TestClient):
    headers = _auth(client)
    _, rack = _setup_room_rack(client, headers)
    d1 = _create_device(client, headers, "上架设备A")
    d2 = _create_device(client, headers, "上架设备B")

    # 正常上架 U5-U6
    inst1 = client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": d1, "rack_id": rack["id"], "start_u": 5, "height_u": 2, "face": "front"},
    )
    assert inst1.status_code == 200, inst1.text
    assert inst1.json()["device_name"] == "上架设备A"

    # U6 冲突
    conflict = client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": d2, "rack_id": rack["id"], "start_u": 6, "height_u": 2},
    )
    assert conflict.status_code == 409

    # 越界
    out_of_range = client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": d2, "rack_id": rack["id"], "start_u": 42, "height_u": 2},
    )
    assert out_of_range.status_code == 409

    # 同一设备重复上架
    dup_device = client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": d1, "rack_id": rack["id"], "start_u": 20, "height_u": 1},
    )
    assert dup_device.status_code == 409

    view = client.get(f"/api/v1/racks/{rack['id']}", headers=headers).json()
    assert view["rack"]["installed_u"] == 2
    assert view["rack"]["utilization"] == round(2 / 42 * 100, 2)
    occupied = [u["position"] for u in view["units"] if u["device_id"]]
    assert occupied == [5, 6]


def test_uninstall_and_device_cleanup(client: TestClient):
    headers = _auth(client)
    _, rack = _setup_room_rack(client, headers)
    did = _create_device(client, headers, "下架测试设备")
    inst = client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": did, "rack_id": rack["id"], "start_u": 1, "height_u": 1},
    ).json()

    # 上架后设备关联的 rack_id 应被设置
    device = client.get(f"/api/v1/assets/devices/{did}", headers=headers).json()
    assert device["rack_id"] == rack["id"]

    deleted = client.delete(f"/api/v1/racks/{rack['id']}/installations/{inst['id']}", headers=headers)
    assert deleted.status_code == 200

    device2 = client.get(f"/api/v1/assets/devices/{did}", headers=headers).json()
    assert device2["rack_id"] is None


def test_rack_delete_protection(client: TestClient):
    headers = _auth(client)
    _, rack = _setup_room_rack(client, headers)
    did = _create_device(client, headers, "保护测试设备")

    check_before = client.get(f"/api/v1/racks/{rack['id']}/delete-check", headers=headers).json()
    assert check_before["can_delete"] is True

    client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": did, "rack_id": rack["id"], "start_u": 1, "height_u": 1},
    )
    check_after = client.get(f"/api/v1/racks/{rack['id']}/delete-check", headers=headers).json()
    assert check_after["can_delete"] is False
    assert len(check_after["reasons"]) >= 1

    delete = client.delete(f"/api/v1/racks/{rack['id']}", headers=headers)
    assert delete.status_code == 409


def test_power_units_and_connections(client: TestClient):
    headers = _auth(client)
    _, rack = _setup_room_rack(client, headers)
    did = _create_device(client, headers, "PDU测试设备")

    pdu = client.post(
        f"/api/v1/racks/{rack['id']}/power-units", headers=headers,
        json={"rack_id": rack["id"], "name": "PDU-A", "feed": "A", "rated_watts": 2200},
    )
    assert pdu.status_code == 200
    pdu_id = pdu.json()["id"]

    conn = client.post(
        f"/api/v1/racks/{rack['id']}/power-connections", headers=headers,
        json={"power_unit_id": pdu_id, "device_id": did, "port_no": "PORT-05", "feed": "A"},
    )
    assert conn.status_code == 200

    pdus = client.get(f"/api/v1/racks/{rack['id']}/power-units", headers=headers).json()
    assert len(pdus) == 1
    assert len(pdus[0]["connections"]) == 1
    assert pdus[0]["connections"][0]["device_name"] == "PDU测试设备"

    # 重复连接
    dup = client.post(
        f"/api/v1/racks/{rack['id']}/power-connections", headers=headers,
        json={"power_unit_id": pdu_id, "device_id": did},
    )
    assert dup.status_code == 409


def test_capacity_shrink_protection(client: TestClient):
    headers = _auth(client)
    _, rack = _setup_room_rack(client, headers, total_u=10)
    did = _create_device(client, headers, "容量测试设备")
    client.post(
        f"/api/v1/racks/{rack['id']}/installations", headers=headers,
        json={"device_id": did, "rack_id": rack["id"], "start_u": 8, "height_u": 2},
    )

    shrink = client.put(
        f"/api/v1/racks/{rack['id']}", headers=headers, json={"total_u": 5},
    )
    assert shrink.status_code == 409
