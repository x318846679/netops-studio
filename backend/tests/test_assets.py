"""第二阶段：图标注册表与设备资产测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_import_icons(client: TestClient):
    headers = _auth(client)
    resp = client.post("/api/v1/assets/icons/import", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] >= 100
    assert body["created"] + body["updated"] == body["total"]


def test_list_icons_with_categories(client: TestClient):
    headers = _auth(client)
    resp = client.get("/api/v1/assets/icons", headers=headers)
    assert resp.status_code == 200
    icons = resp.json()
    assert len(icons) >= 100
    categories = {i["category"] for i in icons}
    assert {"switch", "router", "firewall", "server", "wireless", "terminal"} <= categories
    assert all(i["file_path"].endswith((".svg", ".png", ".jpg", ".jpeg")) for i in icons)
    terminals = [i for i in icons if i["category"] == "terminal"]
    assert terminals, "注册表应包含终端图标"
    assert all(t["device_type"] == "terminal" for t in terminals)


def test_device_web_and_rdp_management_fields(client: TestClient):
    headers = _auth(client)
    created = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={
            "name": "终端管理测试",
            "device_type": "terminal",
            "management_ip": "192.168.8.8",
            "management_url": "https://192.168.8.8/admin",
            "rdp_port": 3390,
            "rdp_username": "admin",
        },
    )
    assert created.status_code == 200, created.text
    device = created.json()
    assert device["management_url"] == "https://192.168.8.8/admin"
    assert device["rdp_port"] == 3390
    assert device["rdp_username"] == "admin"

    updated = client.put(
        f"/api/v1/assets/devices/{device['id']}",
        headers=headers,
        json={"rdp_port": 3389, "management_url": None},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["rdp_port"] == 3389
    assert updated.json()["management_url"] is None

    invalid_port = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "非法端口", "device_type": "terminal", "rdp_port": 0},
    )
    assert invalid_port.status_code == 422


def test_site_and_device_crud(client: TestClient):
    headers = _auth(client)

    site = client.post(
        "/api/v1/assets/sites",
        headers=headers,
        json={"name": "测试站点", "code": "TEST"},
    )
    assert site.status_code == 200
    site_id = site.json()["id"]

    icon_id = client.get("/api/v1/assets/icons", headers=headers).json()[0]["id"]
    created = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={
            "name": "测试交换机",
            "asset_no": "TEST-SW-001",
            "device_type": "switch",
            "vendor": "Huawei",
            "management_ip": "10.0.0.1",
            "site_id": site_id,
            "icon_id": icon_id,
            "status": "online",
            "interfaces": [
                {"name": "GE0/0/1", "interface_type": "ethernet", "speed": "1Gbps", "status": "up"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    device = created.json()
    assert device["icon"] is not None
    assert device["icon"]["id"] == icon_id
    assert len(device["interfaces"]) == 1
    device_id = device["id"]

    detail = client.get(f"/api/v1/assets/devices/{device_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["name"] == "测试交换机"

    updated = client.put(
        f"/api/v1/assets/devices/{device_id}",
        headers=headers,
        json={"name": "测试交换机-改名", "status": "offline"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "测试交换机-改名"
    assert updated.json()["status"] == "offline"

    listed = client.get("/api/v1/assets/devices", headers=headers, params={"keyword": "改名"})
    assert listed.status_code == 200
    assert listed.json()["total"] == 1


def test_duplicate_asset_number_conflict(client: TestClient):
    headers = _auth(client)
    payload = {"name": "重复资产设备", "asset_no": "DUP-001", "device_type": "switch"}
    first = client.post("/api/v1/assets/devices", headers=headers, json=payload)
    assert first.status_code == 200
    second = client.post("/api/v1/assets/devices", headers=headers, json=payload)
    assert second.status_code == 409
    assert second.json()["code"] == "CONFLICT"


def test_interface_crud(client: TestClient):
    headers = _auth(client)
    device = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "接口测试设备", "device_type": "router"},
    ).json()
    device_id = device["id"]

    created = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces",
        headers=headers,
        json={"name": "GE0/0/1", "ip_address": "192.168.10.1/24", "status": "up"},
    )
    assert created.status_code == 200
    iface = created.json()
    assert iface["ip_address"] == "192.168.10.1/24"

    duplicate = client.post(
        f"/api/v1/assets/devices/{device_id}/interfaces",
        headers=headers,
        json={"name": "GE0/0/1"},
    )
    assert duplicate.status_code == 409

    updated = client.put(
        f"/api/v1/assets/devices/{device_id}/interfaces/{iface['id']}",
        headers=headers,
        json={"speed": "10Gbps"},
    )
    assert updated.status_code == 200
    assert updated.json()["speed"] == "10Gbps"

    deleted = client.delete(
        f"/api/v1/assets/devices/{device_id}/interfaces/{iface['id']}",
        headers=headers,
    )
    assert deleted.status_code == 200


def test_delete_check(client: TestClient):
    headers = _auth(client)
    device = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "删除检查设备", "device_type": "firewall"},
    ).json()
    check = client.get(
        f"/api/v1/assets/devices/{device['id']}/delete-check",
        headers=headers,
    )
    assert check.status_code == 200
    assert check.json()["can_delete"] is True

    deleted = client.delete(f"/api/v1/assets/devices/{device['id']}", headers=headers)
    assert deleted.status_code == 200


def test_site_management_crud(client: TestClient):
    """站点管理：新建、详情统计、更新、重复校验与删除。"""
    headers = _auth(client)

    created = client.post(
        "/api/v1/assets/sites",
        headers=headers,
        json={"name": "站点管理测试站点", "code": "SM01", "description": "用于站点管理测试"},
    )
    assert created.status_code == 200, created.text
    site = created.json()
    site_id = site["id"]
    assert site["name"] == "站点管理测试站点"
    assert site["code"] == "SM01"

    # 名称重复应被拒绝
    dup = client.post(
        "/api/v1/assets/sites",
        headers=headers,
        json={"name": "站点管理测试站点"},
    )
    assert dup.status_code == 409

    # 编码重复应被拒绝
    dup_code = client.post(
        "/api/v1/assets/sites",
        headers=headers,
        json={"name": "站点管理测试站点2", "code": "SM01"},
    )
    assert dup_code.status_code == 409

    # 详情应带关联统计
    detail = client.get(f"/api/v1/assets/sites/{site_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    stats = detail.json()["stats"]
    for key in (
        "device_count", "room_count", "rack_count",
        "ip_prefix_count", "link_count", "topology_count",
    ):
        assert key in stats

    # 更新
    updated = client.put(
        f"/api/v1/assets/sites/{site_id}",
        headers=headers,
        json={"name": "站点管理测试站点-改名", "description": "已更新描述"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "站点管理测试站点-改名"
    assert updated.json()["description"] == "已更新描述"

    # 删除：空站点可直接删
    check = client.get(f"/api/v1/assets/sites/{site_id}/delete-check", headers=headers)
    assert check.status_code == 200
    assert check.json()["can_delete"] is True

    deleted = client.delete(f"/api/v1/assets/sites/{site_id}", headers=headers)
    assert deleted.status_code == 200

    # 已删除的站点再查应 404
    missing = client.get(f"/api/v1/assets/sites/{site_id}", headers=headers)
    assert missing.status_code == 404


def test_site_delete_blocked_by_device(client: TestClient):
    """站点下存在设备时应禁止删除，并给出原因。"""
    headers = _auth(client)

    site = client.post(
        "/api/v1/assets/sites",
        headers=headers,
        json={"name": "站点删除保护测试", "code": "SM02"},
    ).json()
    site_id = site["id"]

    device = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "站点占用设备", "device_type": "switch", "site_id": site_id},
    ).json()

    check = client.get(f"/api/v1/assets/sites/{site_id}/delete-check", headers=headers)
    assert check.status_code == 200
    body = check.json()
    assert body["can_delete"] is False
    assert any("设备" in reason for reason in body["reasons"])

    blocked = client.delete(f"/api/v1/assets/sites/{site_id}", headers=headers)
    assert blocked.status_code == 409

    client.delete(f"/api/v1/assets/devices/{device['id']}", headers=headers)
    client.delete(f"/api/v1/assets/sites/{site_id}", headers=headers)

def test_launch_rdp_endpoint(client: TestClient, monkeypatch):
    """RDP 直连：无管理 IP 返回 409；有 IP 时在本机拉起 mstsc。"""
    from app.services import asset_service

    headers = _auth(client)
    no_ip = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "无IP终端", "device_type": "terminal"},
    )
    assert no_ip.status_code == 200, no_ip.text

    resp = client.post(f"/api/v1/assets/devices/{no_ip.json()['id']}/launch-rdp", headers=headers)
    assert resp.status_code == 409, resp.text
    assert "管理 IP" in resp.json()["message"]

    created = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={
            "name": "RDP直连测试", "device_type": "terminal",
            "management_ip": "192.168.8.8", "rdp_port": 3390,
        },
    )
    assert created.status_code == 200, created.text

    calls: list[list[str]] = []

    def fake_popen(args, **kwargs):
        calls.append(list(args))
        return object()

    monkeypatch.setattr(asset_service.subprocess, "Popen", fake_popen)
    ok = client.post(
        f"/api/v1/assets/devices/{created.json()['id']}/launch-rdp", headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["target"] == "192.168.8.8:3390"
    assert calls and calls[0][0] == "mstsc" and calls[0][1] == "/v:192.168.8.8:3390"


def test_h5_rdp_session_token(client: TestClient, monkeypatch, tmp_path):
    """H5 RDP：后端签发加密票据，密文可被网关同款 AES 解密，且含过期时间。"""
    import base64
    import json
    import time

    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    from app.services import rdp_gateway_service

    monkeypatch.setattr(rdp_gateway_service, "KEY_FILE", tmp_path / "rdp_gateway.key")
    headers = _auth(client)
    created = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={
            "name": "H5远程桌面测试", "device_type": "terminal",
            "management_ip": "192.168.8.9", "rdp_port": 3391,
            "rdp_username": "Administrator",
        },
    )
    assert created.status_code == 200, created.text
    device_id = created.json()["id"]

    payload = {
        "username": "  Administrator  ",
        "password": "P@ss123",
        "width": 1366,
        "height": 768,
        "dpi": 120,
    }
    anonymous = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session", json=payload,
    )
    assert anonymous.status_code == 401

    resp = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session",
        headers=headers, json=payload,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["target"] == "192.168.8.9:3391"
    assert body["ws_url"].startswith("ws://")
    token = body["token"]
    assert "P@ss123" not in base64.b64decode(token).decode("ascii")

    envelope = json.loads(base64.b64decode(token))
    key = base64.b64decode((tmp_path / "rdp_gateway.key").read_text(encoding="ascii"))
    iv = base64.b64decode(envelope["iv"])
    encrypted = base64.b64decode(envelope["value"])
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(encrypted) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    settings = json.loads((unpadder.update(padded) + unpadder.finalize()).decode("ascii"))

    connection = settings["connection"]
    assert connection["type"] == "rdp"
    assert connection["settings"]["hostname"] == "192.168.8.9"
    assert connection["settings"]["port"] == "3391"
    assert connection["settings"]["username"] == "Administrator"
    assert connection["settings"]["password"] == "P@ss123"
    assert connection["settings"]["ignore-cert"] == "true"
    assert connection["settings"]["width"] == "1366"
    assert connection["settings"]["height"] == "768"
    assert settings["expires"] > int(time.time() * 1000)

    # username 现在允许省略（可按 credential_id 发起图形会话），缺用户名时应由业务层给出 409
    invalid = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session",
        headers=headers, json={"username": "", "password": "x"},
    )
    assert invalid.status_code == 409
    assert "用户名" in invalid.json()["message"]

    no_ip = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "H5无IP终端", "device_type": "terminal"},
    ).json()
    blocked = client.post(
        f"/api/v1/assets/devices/{no_ip['id']}/rdp-session",
        headers=headers, json={"username": "admin", "password": "x"},
    )
    assert blocked.status_code == 409
    assert "管理 IP" in blocked.json()["message"]


def test_h5_rdp_saved_credentials(client: TestClient, monkeypatch, tmp_path):
    """H5 RDP：账号密码加密永久保存，后续可免输密码连接；不返回密码明文。"""
    import base64
    import json

    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    from app.core.database import SessionLocal
    from app.models.assets import DeviceCredential
    from app.services import rdp_gateway_service

    monkeypatch.setattr(rdp_gateway_service, "KEY_FILE", tmp_path / "rdp_gateway.key")
    headers = _auth(client)
    created = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={
            "name": "H5凭据保存测试", "device_type": "terminal",
            "management_ip": "192.168.8.10", "rdp_port": 3392,
            "rdp_username": "administrator",
        },
    )
    assert created.status_code == 200, created.text
    device_id = created.json()["id"]

    def decrypt_token(token: str) -> dict:
        envelope = json.loads(base64.b64decode(token))
        key = base64.b64decode((tmp_path / "rdp_gateway.key").read_text(encoding="ascii"))
        decryptor = Cipher(algorithms.AES(key), modes.CBC(base64.b64decode(envelope["iv"]))).decryptor()
        padded = decryptor.update(base64.b64decode(envelope["value"])) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return json.loads((unpadder.update(padded) + unpadder.finalize()).decode("ascii"))

    before = client.get(f"/api/v1/assets/devices/{device_id}/rdp-credential", headers=headers)
    assert before.status_code == 200, before.text
    assert before.json()["has_password"] is False
    assert before.json()["username"] == "administrator"

    # 首次带密码连接：默认永久保存
    first = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session",
        headers=headers,
        json={"username": "admin2", "password": "SavedPass!"},
    )
    assert first.status_code == 200, first.text
    assert decrypt_token(first.json()["token"])["connection"]["settings"]["password"] == "SavedPass!"

    info = client.get(f"/api/v1/assets/devices/{device_id}/rdp-credential", headers=headers)
    assert info.status_code == 200
    body = info.json()
    assert body["has_password"] is True
    assert body["username"] == "admin2"
    assert body["credential_id"] is not None
    assert "password" not in body and "secret" not in body and "SavedPass!" not in info.text
    device = client.get(f"/api/v1/assets/devices/{device_id}", headers=headers).json()
    assert device["rdp_username"] == "admin2"

    # 不传密码：读取已保存的加密密码
    reused = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session",
        headers=headers,
        json={"username": "admin2"},
    )
    assert reused.status_code == 200, reused.text
    saved_settings = decrypt_token(reused.json()["token"])["connection"]["settings"]
    assert saved_settings["username"] == "admin2"
    assert saved_settings["password"] == "SavedPass!"

    # 本次不保存：不影响已保存凭据
    ephemeral = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session",
        headers=headers,
        json={"username": "ephemeral", "password": "TempPass!", "save_credentials": False},
    )
    assert ephemeral.status_code == 200, ephemeral.text
    assert decrypt_token(ephemeral.json()["token"])["connection"]["settings"]["password"] == "TempPass!"
    still = client.get(f"/api/v1/assets/devices/{device_id}/rdp-credential", headers=headers).json()
    assert still["username"] == "admin2"

    db = SessionLocal()
    try:
        credential = db.query(DeviceCredential).filter_by(device_id=device_id, protocol="rdp").one()
        assert credential.secret_ciphertext != "SavedPass!"
        assert "SavedPass!" not in credential.secret_ciphertext
        assert credential.secret_nonce
    finally:
        db.close()

    # 未保存过密码的新设备：不传密码应被拒绝
    plain = client.post(
        "/api/v1/assets/devices",
        headers=headers,
        json={"name": "H5无保存凭据", "device_type": "terminal", "management_ip": "192.168.8.11"},
    ).json()
    missing = client.post(
        f"/api/v1/assets/devices/{plain['id']}/rdp-session",
        headers=headers,
        json={"username": "admin"},
    )
    assert missing.status_code == 409
    assert "密码" in missing.json()["message"]


def test_spa_fallback_missing_dist_is_actionable(monkeypatch, tmp_path):
    """发行版回归：dist 未构建时根路径应给出可操作提示，而非裸 {"detail":"Not Found"}。"""
    from fastapi.responses import HTMLResponse

    from app import main

    monkeypatch.setattr(main, "DIST_DIR", tmp_path / "missing-dist")
    resp = main.spa_fallback("")
    assert isinstance(resp, HTMLResponse)
    assert resp.status_code == 503
    assert "npm run build" in resp.body.decode("utf-8")
    assert b'"detail"' not in resp.body

    # dist 存在时正常返回 index.html
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    monkeypatch.setattr(main, "DIST_DIR", dist)
    resp2 = main.spa_fallback("")
    assert resp2.status_code == 200
    assert resp2.path == dist / "index.html"


def test_delete_icon_single_and_batch_detaches_references(client: TestClient):
    """图标删除：解除设备/拓扑节点引用、清理上传文件、支持批量删除。"""
    from app.core.config import PROJECT_ROOT

    headers = _auth(client)
    created_ids: list[int] = []
    device_id: int | None = None
    topo_id: int | None = None
    try:
        uploaded = client.post(
            "/api/v1/assets/icons/upload", headers=headers,
            files={"file": ("del_test_icon.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")},
            data={"category": "other", "name_zh": "待删除图标"},
        )
        assert uploaded.status_code == 200, uploaded.text
        icon = uploaded.json()
        created_ids.append(icon["id"])
        icon_file = PROJECT_ROOT / "resources" / "icons" / icon["file_path"]
        assert icon_file.is_file()

        device = client.post(
            "/api/v1/assets/devices", headers=headers,
            json={"name": "引用待删图标的设备", "device_type": "switch", "icon_id": icon["id"]},
        )
        assert device.status_code == 200, device.text
        device_id = device.json()["id"]
        assert device.json()["icon"] and device.json()["icon"]["id"] == icon["id"]

        topo_id = client.post(
            "/api/v1/topology", headers=headers, json={"name": "图标删除测试拓扑"},
        ).json()["id"]
        node = client.post(
            f"/api/v1/topology/{topo_id}/nodes", headers=headers,
            json={"node_type": "device", "name": "示意节点", "icon_id": icon["id"]},
        )
        assert node.status_code == 200, node.text

        deleted = client.delete(f"/api/v1/assets/icons/{icon['id']}", headers=headers)
        assert deleted.status_code == 200, deleted.text
        body = deleted.json()
        assert body["deleted"] == 1
        assert body["detached_devices"] == 1
        assert body["detached_topology_nodes"] == 1
        assert body["removed_files"] == 1
        assert not icon_file.exists()

        # 引用已解除，设备与节点仍保留
        refreshed = client.get(f"/api/v1/assets/devices/{device_id}", headers=headers)
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["icon"] is None
        nodes = client.get(f"/api/v1/topology/{topo_id}/nodes", headers=headers).json()
        assert nodes[0]["icon_id"] is None
        assert all(i["id"] != icon["id"] for i in client.get("/api/v1/assets/icons", headers=headers).json())

        # 重复删除返回 404
        assert client.delete(f"/api/v1/assets/icons/{icon['id']}", headers=headers).status_code == 404

        # 批量删除
        for idx in (1, 2):
            resp = client.post(
                "/api/v1/assets/icons/upload", headers=headers,
                files={"file": (f"del_batch_icon_{idx}.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")},
                data={"category": "other", "name_zh": f"批量删除图标{idx}"},
            )
            created_ids.append(resp.json()["id"])
        batch = client.post(
            "/api/v1/assets/icons/batch-delete", headers=headers,
            json={"icon_ids": created_ids[1:]},
        )
        assert batch.status_code == 200, batch.text
        assert batch.json()["deleted"] == 2
        assert batch.json()["removed_files"] == 2
        assert client.post(
            "/api/v1/assets/icons/batch-delete", headers=headers, json={"icon_ids": []},
        ).status_code == 422
    finally:
        if topo_id:
            client.delete(f"/api/v1/topology/{topo_id}", headers=headers)
        if device_id:
            client.delete(f"/api/v1/assets/devices/{device_id}", headers=headers)


def test_move_icon_category_batch_and_single(client: TestClient):
    """图标管理：单个图标转移分类、批量转移分类、非法参数校验。"""
    headers = _auth(client)
    client.post("/api/v1/assets/icons/import", headers=headers)
    icons = client.get("/api/v1/assets/icons", headers=headers).json()
    picks = [i for i in icons if i["category"] == "switch"][:2]
    assert len(picks) == 2
    ids = [i["id"] for i in picks]
    originals = [(i["id"], i["category"], i["name_zh"]) for i in picks]
    try:
        # 单个更新：同时改分类与中文名
        single = client.put(
            f"/api/v1/assets/icons/{ids[0]}", headers=headers,
            json={"category": "terminal", "name_zh": "测试终端图标"},
        )
        assert single.status_code == 200, single.text
        assert single.json()["category"] == "terminal"
        assert single.json()["name_zh"] == "测试终端图标"

        # 批量转移
        moved = client.post(
            "/api/v1/assets/icons/move-category", headers=headers,
            json={"icon_ids": ids, "category": "other"},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json() == {"updated": 2, "category": "other"}
        after = {i["id"]: i for i in client.get("/api/v1/assets/icons", headers=headers).json()}
        assert after[ids[0]]["category"] == "other"
        assert after[ids[1]]["category"] == "other"

        # 不存在的图标忽略，只更新存在的
        partial = client.post(
            "/api/v1/assets/icons/move-category", headers=headers,
            json={"icon_ids": [ids[0], 999999], "category": "switch"},
        )
        assert partial.status_code == 200, partial.text
        assert partial.json()["updated"] == 1

        # 空图标列表 422；空分类 422
        assert client.post(
            "/api/v1/assets/icons/move-category", headers=headers,
            json={"icon_ids": [], "category": "other"},
        ).status_code == 422
        assert client.post(
            "/api/v1/assets/icons/move-category", headers=headers,
            json={"icon_ids": ids, "category": ""},
        ).status_code == 422
    finally:
        for icon_id, category, name_zh in originals:
            client.put(
                f"/api/v1/assets/icons/{icon_id}", headers=headers,
                json={"category": category, "name_zh": name_zh},
            )


def test_icon_category_create_use_and_delete(client: TestClient):
    headers = _auth(client)
    base = "/api/v1/assets/icons"

    # 内置分类完整且带图标计数
    rows = client.get(f"{base}/categories", headers=headers)
    assert rows.status_code == 200, rows.text
    builtin = {row["code"]: row for row in rows.json()}
    assert {"switch", "router", "firewall", "server", "terminal"} <= builtin.keys()
    assert all(row["builtin"] for row in builtin.values())
    assert builtin["switch"]["icon_count"] > 0

    # 仅填名称即可新增，code 自动生成
    created = client.post(f"{base}/categories", headers=headers, json={"name": "语音视频"})
    assert created.status_code == 200, created.text
    row = created.json()
    code = row["code"]
    assert row["name"] == "语音视频" and not row["builtin"] and code.startswith("custom_")

    # 重复名称 / 非法标识 / 内置分类删除均拒绝
    assert client.post(f"{base}/categories", headers=headers, json={"name": "语音视频"}).status_code == 409
    assert client.post(f"{base}/categories", headers=headers, json={"name": "X", "code": "Bad-Code"}).status_code == 409
    assert client.delete(f"{base}/categories/switch", headers=headers).status_code == 409

    icons = client.get(base, headers=headers).json()
    pick = next(i for i in icons if i["category"] == "switch")
    try:
        # 单个转移与批量转移均支持新分类
        moved = client.put(f"{base}/{pick['id']}", headers=headers, json={"category": code})
        assert moved.status_code == 200, moved.text
        assert moved.json()["category"] == code
        batch = client.post(
            f"{base}/move-category", headers=headers,
            json={"icon_ids": [pick["id"]], "category": code},
        )
        assert batch.status_code == 200, batch.text

        # 仍有图标的分类不可删除；未知分类不可作为转移目标
        assert client.delete(f"{base}/categories/{code}", headers=headers).status_code == 409
        assert client.post(
            f"{base}/move-category", headers=headers,
            json={"icon_ids": [pick["id"]], "category": "not_exist_cat"},
        ).status_code == 409

        # 移回后删除空分类，分类列表不再包含它
        client.put(f"{base}/{pick['id']}", headers=headers, json={"category": "switch"})
        deleted = client.delete(f"{base}/categories/{code}", headers=headers)
        assert deleted.status_code == 204, deleted.text
        assert code not in {r["code"] for r in client.get(f"{base}/categories", headers=headers).json()}
    finally:
        client.put(f"{base}/{pick['id']}", headers=headers, json={"category": "switch"})
        client.delete(f"{base}/categories/{code}", headers=headers)
