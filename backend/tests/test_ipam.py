"""第四阶段：IPAM 测试。"""
from __future__ import annotations

import csv
import io
from uuid import uuid4

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_vlan_vrf_crud(client: TestClient):
    headers = _auth(client)
    vlan = client.post("/api/v1/ipam/vlans", headers=headers, json={"vlan_id": 200, "name": "测试VLAN"})
    assert vlan.status_code == 200
    assert vlan.json()["vlan_id"] == 200

    dup = client.post("/api/v1/ipam/vlans", headers=headers, json={"vlan_id": 200, "name": "重复"})
    assert dup.status_code == 409

    vrf = client.post("/api/v1/ipam/vrfs", headers=headers, json={"name": "test-vrf", "rd": "65000:200"})
    assert vrf.status_code == 200

    assert len(client.get("/api/v1/ipam/vlans", headers=headers).json()) >= 1
    assert len(client.get("/api/v1/ipam/vrfs", headers=headers).json()) >= 1


def test_prefix_create_and_detail(client: TestClient):
    headers = _auth(client)
    created = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={"cidr": "10.20.30.0/24", "gateway": "10.20.30.1", "description": "测试网段"},
    )
    assert created.status_code == 200, created.text
    pid = created.json()["id"]

    detail = client.get(f"/api/v1/ipam/prefixes/{pid}", headers=headers).json()
    assert detail["network"] == "10.20.30.0"
    assert detail["netmask"] == "255.255.255.0"
    assert detail["first_usable"] == "10.20.30.1"
    assert detail["last_usable"] == "10.20.30.254"
    assert detail["usable_addresses"] == 254


def test_invalid_cidr_and_gateway(client: TestClient):
    headers = _auth(client)
    bad = client.post("/api/v1/ipam/prefixes", headers=headers, json={"cidr": "not-a-cidr"})
    assert bad.status_code == 422

    bad_gw = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={"cidr": "10.30.0.0/24", "gateway": "192.168.1.1"},
    )
    assert bad_gw.status_code == 409


def test_prefix_overlap_detection(client: TestClient):
    headers = _auth(client)
    client.post("/api/v1/ipam/prefixes", headers=headers, json={"cidr": "10.40.0.0/24"})

    check = client.post(
        "/api/v1/ipam/prefixes/check-overlap", headers=headers,
        json={"cidr": "10.40.0.128/25"},
    )
    assert check.status_code == 200
    assert check.json()["overlaps"] is True

    check2 = client.post(
        "/api/v1/ipam/prefixes/check-overlap", headers=headers,
        json={"cidr": "10.41.0.0/24"},
    )
    assert check2.json()["overlaps"] is False

    # 创建重叠网段被拦截
    dup = client.post("/api/v1/ipam/prefixes", headers=headers, json={"cidr": "10.40.0.0/25"})
    assert dup.status_code == 409


def test_auto_allocate_and_conflict(client: TestClient):
    headers = _auth(client)
    prefix = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={"cidr": "10.50.0.0/29", "gateway": "10.50.0.1"},
    ).json()
    pid = prefix["id"]

    result = client.post(
        "/api/v1/ipam/addresses/auto-allocate", headers=headers,
        json={"prefix_id": pid, "count": 2, "purpose": "测试分配"},
    )
    assert result.status_code == 200
    data = result.json()
    assert data["allocated"] == 2
    # 网关 .1 应被跳过
    assert all(a["address"] != "10.50.0.1" for a in data["addresses"])

    first = data["addresses"][0]["address"]
    dup = client.post(
        "/api/v1/ipam/addresses", headers=headers,
        json={"prefix_id": pid, "address": first, "status": "allocated"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "CONFLICT"


def test_address_outside_prefix(client: TestClient):
    headers = _auth(client)
    prefix = client.post("/api/v1/ipam/prefixes", headers=headers, json={"cidr": "10.60.0.0/24"}).json()
    bad = client.post(
        "/api/v1/ipam/addresses", headers=headers,
        json={"prefix_id": prefix["id"], "address": "172.16.0.1", "status": "allocated"},
    )
    assert bad.status_code == 409


def test_release_address(client: TestClient):
    headers = _auth(client)
    prefix = client.post("/api/v1/ipam/prefixes", headers=headers, json={"cidr": "10.70.0.0/30"}).json()
    result = client.post(
        "/api/v1/ipam/addresses/auto-allocate", headers=headers,
        json={"prefix_id": prefix["id"], "count": 1},
    ).json()
    aid = result["addresses"][0]["id"]

    released = client.post(f"/api/v1/ipam/addresses/{aid}/release", headers=headers)
    assert released.status_code == 200
    assert released.json()["status"] == "available"

    # 释放后可重新分配同一 IP
    ip = released.json()["address"]
    again = client.post(
        "/api/v1/ipam/addresses", headers=headers,
        json={"prefix_id": prefix["id"], "address": ip, "status": "allocated"},
    )
    assert again.status_code == 200


def test_stats_and_conflicts(client: TestClient):
    headers = _auth(client)
    stats = client.get("/api/v1/ipam/stats", headers=headers)
    assert stats.status_code == 200
    body = stats.json()
    assert body["prefixes_total"] >= 1
    assert isinstance(body["addresses_by_status"], dict)

    conflicts = client.get("/api/v1/ipam/conflicts", headers=headers)
    assert conflicts.status_code == 200
    assert conflicts.json()["total"] >= 0


def test_ipv6_support(client: TestClient):
    headers = _auth(client)
    created = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={"cidr": "2001:db8:abcd::/48"},
    )
    assert created.status_code == 200, created.text
    assert created.json()["version"] == 6

    result = client.post(
        "/api/v1/ipam/addresses/auto-allocate", headers=headers,
        json={"prefix_id": created.json()["id"], "count": 2},
    )
    assert result.status_code == 200
    assert all(":" in a["address"] for a in result.json()["addresses"])


def _create_device_with_interface(
    client: TestClient, headers: dict[str, str], name: str, iface_name: str
) -> tuple[int, int]:
    device = client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch"},
    )
    assert device.status_code == 200, device.text
    device_id = device.json()["id"]
    iface = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces", headers=headers,
        json={"name": iface_name},
    )
    assert iface.status_code == 200, iface.text
    return device_id, iface.json()["id"]


def test_update_address_ownership_and_validation(client: TestClient):
    headers = _auth(client)
    uid = uuid4().hex[:8]
    site_name = f"IP归属站点-{uid}"
    site = client.post("/api/v1/assets/sites", headers=headers, json={"name": site_name})
    assert site.status_code == 200, site.text
    site_id = site.json()["id"]

    vlan_number = 3000 + int(uid[:2], 16) % 1000
    vlan = client.post(
        "/api/v1/ipam/vlans", headers=headers,
        json={"vlan_id": vlan_number, "name": f"VLAN-{uid}", "site_id": site_id},
    )
    assert vlan.status_code == 200, vlan.text
    vlan_id = vlan.json()["id"]
    vrf = client.post(
        "/api/v1/ipam/vrfs", headers=headers,
        json={"name": f"vrf-{uid}", "site_id": site_id},
    )
    assert vrf.status_code == 200, vrf.text
    vrf_id = vrf.json()["id"]

    prefix = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={
            "cidr": "10.251.0.0/24", "site_id": site_id,
            "vlan_id": vlan_id, "vrf_id": vrf_id,
        },
    )
    assert prefix.status_code == 200, prefix.text
    prefix_id = prefix.json()["id"]

    device_a_name = f"归属设备A-{uid}"
    device_b_name = f"归属设备B-{uid}"
    dev_a_id, iface_a_id = _create_device_with_interface(client, headers, device_a_name, "GE0/0/1")
    dev_b_id, iface_b_id = _create_device_with_interface(client, headers, device_b_name, "GE0/0/2")

    created = client.post(
        "/api/v1/ipam/addresses", headers=headers,
        json={"prefix_id": prefix_id, "address": "10.251.0.10", "status": "allocated", "purpose": "旧用途"},
    )
    assert created.status_code == 200, created.text
    aid = created.json()["id"]

    updated = client.put(
        f"/api/v1/ipam/addresses/{aid}", headers=headers,
        json={
            "address": "10.251.0.20", "status": "used", "site_id": site_id,
            "device_id": dev_a_id, "interface_id": iface_a_id,
            "vlan_id": vlan_id, "vrf_id": vrf_id,
            "purpose": "ERP 服务器", "notes": "归属调整",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["address"] == "10.251.0.20"
    assert body["status"] == "used"
    assert body["site_id"] == site_id
    assert body["device_id"] == dev_a_id
    assert body["device_name"] == device_a_name
    assert body["interface_id"] == iface_a_id
    assert body["vlan_id"] == vlan_id
    assert body["vrf_id"] == vrf_id
    assert body["purpose"] == "ERP 服务器"
    assert body["notes"] == "归属调整"
    assert body["prefix_cidr"] == "10.251.0.0/24"

    bad_interface = client.put(
        f"/api/v1/ipam/addresses/{aid}", headers=headers,
        json={"interface_id": iface_b_id},
    )
    assert bad_interface.status_code == 409
    bad_status = client.put(
        f"/api/v1/ipam/addresses/{aid}", headers=headers, json={"status": "bogus"},
    )
    assert bad_status.status_code == 409
    bad_address = client.put(
        f"/api/v1/ipam/addresses/{aid}", headers=headers, json={"address": "172.16.0.1"},
    )
    assert bad_address.status_code == 409

    second = client.post(
        "/api/v1/ipam/addresses", headers=headers,
        json={"prefix_id": prefix_id, "address": "10.251.0.30", "status": "allocated"},
    )
    assert second.status_code == 200, second.text
    duplicate = client.put(
        f"/api/v1/ipam/addresses/{aid}", headers=headers, json={"address": "10.251.0.30"},
    )
    assert duplicate.status_code == 409

    cleared = client.put(
        f"/api/v1/ipam/addresses/{aid}", headers=headers,
        json={"device_id": None, "interface_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["device_id"] is None
    assert cleared.json()["interface_id"] is None


def test_address_import_export_csv(client: TestClient):
    headers = _auth(client)
    uid = uuid4().hex[:8]
    site_name = f"导入站点-{uid}"
    site = client.post("/api/v1/assets/sites", headers=headers, json={"name": site_name})
    assert site.status_code == 200, site.text
    site_id = site.json()["id"]

    vlan_number = 3000 + int(uid[:2], 16) % 1000
    vlan = client.post(
        "/api/v1/ipam/vlans", headers=headers,
        json={"vlan_id": vlan_number, "name": f"导入VLAN-{uid}", "site_id": site_id},
    )
    assert vlan.status_code == 200, vlan.text
    vlan_id = vlan.json()["id"]
    vrf_name = f"导入VRF-{uid}"
    vrf = client.post(
        "/api/v1/ipam/vrfs", headers=headers,
        json={"name": vrf_name, "site_id": site_id},
    )
    assert vrf.status_code == 200, vrf.text
    vrf_id = vrf.json()["id"]
    prefix = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={
            "cidr": "10.252.0.0/24", "site_id": site_id,
            "vlan_id": vlan_id, "vrf_id": vrf_id,
        },
    )
    assert prefix.status_code == 200, prefix.text
    prefix_id = prefix.json()["id"]

    device_a_name = f"导入设备A-{uid}"
    device_b_name = f"导入设备B-{uid}"
    dev_a_id, iface_a_id = _create_device_with_interface(client, headers, device_a_name, "GE0/0/1")
    dev_b_id, iface_b_id = _create_device_with_interface(client, headers, device_b_name, "GE0/0/2")

    created = client.post(
        "/api/v1/ipam/addresses", headers=headers,
        json={
            "prefix_id": prefix_id, "address": "10.252.0.10", "status": "allocated",
            "site_id": site_id, "device_id": dev_a_id, "interface_id": iface_a_id,
            "vlan_id": vlan_id, "vrf_id": vrf_id,
            "purpose": "旧用途", "notes": "旧备注",
        },
    )
    assert created.status_code == 200, created.text

    exported = client.get(
        "/api/v1/ipam/addresses/export", headers=headers, params={"prefix_id": prefix_id},
    )
    assert exported.status_code == 200, exported.text
    assert exported.content.startswith(b"\xef\xbb\xbf")
    export_rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert export_rows[0][0] == "IP地址"
    assert any(
        row[0] == "10.252.0.10" and row[2] == "已分配"
        and row[4] == device_a_name and row[5] == "GE0/0/1"
        and row[6] == str(vlan_number) and row[7] == vrf_name
        and row[8] == "旧用途"
        for row in export_rows[1:]
    )

    template = client.get("/api/v1/ipam/addresses/import/template", headers=headers)
    assert template.status_code == 200
    assert template.content.startswith(b"\xef\xbb\xbf")
    template_header = template.content.decode("utf-8-sig").splitlines()[0]
    assert "IP地址" in template_header and "关联设备" in template_header

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["IP地址", "所属网段", "状态", "站点", "关联设备", "关联接口", "VLAN ID", "VRF", "用途", "备注"])
    writer.writerow([
        "10.252.0.10", "10.252.0.0/24", "已使用", site_name,
        device_b_name, "GE0/0/2", str(vlan_number), vrf_name, "新用途", "批量更新",
    ])
    writer.writerow([
        "10.252.0.20", "10.252.0.0/24", "已分配", site_name,
        "", "", "", "", "新增地址", "",
    ])
    writer.writerow([
        "10.252.0.30", "10.252.0.0/24", "已分配", site_name,
        "不存在的设备", "", "", "", "错误行", "",
    ])
    csv_bytes = buffer.getvalue().encode("utf-8-sig")

    preview = client.post(
        "/api/v1/ipam/addresses/import/preview", headers=headers,
        files={"file": ("ipam.csv", csv_bytes, "text/csv")},
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["total"] == 3
    assert preview_body["valid_count"] == 2
    assert preview_body["invalid_count"] == 1
    assert preview_body["rows"][0]["exists"] is True
    assert preview_body["rows"][1]["exists"] is False
    assert preview_body["rows"][2]["valid"] is False
    assert "关联设备不存在" in "；".join(preview_body["rows"][2]["errors"])

    imported = client.post(
        "/api/v1/ipam/addresses/import", headers=headers,
        files={"file": ("ipam.csv", csv_bytes, "text/csv")},
        data={"update_existing": "true"},
    )
    assert imported.status_code == 200, imported.text
    result = imported.json()
    assert result["total"] == 3
    assert result["created"] == 1
    assert result["updated"] == 1
    assert result["failed"] == 1
    assert result["skipped"] == 0

    listed = client.get(
        "/api/v1/ipam/addresses", headers=headers,
        params={"prefix_id": prefix_id, "page_size": 100},
    ).json()
    by_address = {item["address"]: item for item in listed["items"]}
    updated_addr = by_address["10.252.0.10"]
    assert updated_addr["status"] == "used"
    assert updated_addr["device_id"] == dev_b_id
    assert updated_addr["device_name"] == device_b_name
    assert updated_addr["interface_id"] == iface_b_id
    assert updated_addr["purpose"] == "新用途"
    assert updated_addr["notes"] == "批量更新"
    assert by_address["10.252.0.20"]["status"] == "allocated"
    assert by_address["10.252.0.20"]["prefix_cidr"] == "10.252.0.0/24"

    skipped = client.post(
        "/api/v1/ipam/addresses/import", headers=headers,
        files={"file": ("ipam.csv", csv_bytes, "text/csv")},
        data={"update_existing": "false"},
    )
    assert skipped.status_code == 200, skipped.text
    skip_body = skipped.json()
    assert skip_body["created"] == 0
    assert skip_body["updated"] == 0
    assert skip_body["skipped"] == 2
    assert skip_body["failed"] == 1

    bad_header = client.post(
        "/api/v1/ipam/addresses/import/preview", headers=headers,
        files={"file": ("bad.csv", b"status\nallocated\n", "text/csv")},
    )
    assert bad_header.status_code == 409


def test_auto_allocate_skips_gateway_candidates(client: TestClient):
    headers = _auth(client)
    prefix = client.post(
        "/api/v1/ipam/prefixes", headers=headers, json={"cidr": "10.253.0.0/27"},
    ).json()
    result = client.post(
        "/api/v1/ipam/addresses/auto-allocate", headers=headers,
        json={"prefix_id": prefix["id"], "count": 28, "skip_occupied": False},
    )
    assert result.status_code == 200, result.text
    addresses = {a["address"] for a in result.json()["addresses"]}
    assert len(addresses) == 28
    # .1 为首个可用地址（常用网关），.30 为末个可用地址，.31 为广播地址
    assert "10.253.0.1" not in addresses
    assert "10.253.0.30" not in addresses
    assert "10.253.0.31" not in addresses
    assert "10.253.0.2" in addresses and "10.253.0.29" in addresses

    exhausted = client.post(
        "/api/v1/ipam/addresses/auto-allocate", headers=headers,
        json={"prefix_id": prefix["id"], "count": 1, "skip_occupied": False},
    )
    assert exhausted.status_code == 409

    custom_prefix = client.post(
        "/api/v1/ipam/prefixes", headers=headers,
        json={"cidr": "10.254.0.0/29", "gateway": "10.254.0.4"},
    ).json()
    custom = client.post(
        "/api/v1/ipam/addresses/auto-allocate", headers=headers,
        json={"prefix_id": custom_prefix["id"], "count": 3, "skip_occupied": False},
    )
    assert custom.status_code == 200, custom.text
    custom_addresses = {a["address"] for a in custom.json()["addresses"]}
    assert custom_addresses == {"10.254.0.2", "10.254.0.3", "10.254.0.5"}


def test_address_keyword_search(client: TestClient):
    headers = _auth(client)
    prefix = client.post(
        "/api/v1/ipam/prefixes", headers=headers, json={"cidr": "10.255.0.0/24"},
    ).json()
    purpose_marker = f"ERP-{uuid4().hex[:8]}"
    office_marker = f"办公区-{uuid4().hex[:8]}"
    for address, purpose in (
        ("10.255.0.10", f"{purpose_marker} 打印服务"),
        ("10.255.0.20", f"{office_marker} AP"),
    ):
        resp = client.post(
            "/api/v1/ipam/addresses", headers=headers,
            json={"prefix_id": prefix["id"], "address": address, "status": "allocated", "purpose": purpose},
        )
        assert resp.status_code == 200, resp.text

    by_ip = client.get(
        "/api/v1/ipam/addresses", headers=headers, params={"keyword": "10.255.0.20"},
    ).json()
    assert by_ip["total"] == 1
    assert by_ip["items"][0]["address"] == "10.255.0.20"

    by_purpose = client.get(
        "/api/v1/ipam/addresses", headers=headers, params={"keyword": f"  {purpose_marker}  "},
    ).json()
    assert by_purpose["total"] == 1
    assert by_purpose["items"][0]["address"] == "10.255.0.10"

    by_office = client.get(
        "/api/v1/ipam/addresses", headers=headers, params={"keyword": office_marker},
    ).json()
    assert by_office["total"] == 1
    assert by_office["items"][0]["address"] == "10.255.0.20"

    no_match = client.get(
        "/api/v1/ipam/addresses", headers=headers, params={"keyword": f"不存在-{uuid4().hex}"},
    ).json()
    assert no_match["total"] == 0
    assert no_match["items"] == []
