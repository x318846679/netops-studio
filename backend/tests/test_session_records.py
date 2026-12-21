"""SSH 会话记录删除测试。

历史背景：``DELETE /sessions/{id}`` 只断开连接、保留记录，导致会话记录
永久累积（实测 9 条），并触发设备删除保护「存在 N 条远程会话记录」。
本文件覆盖新增的**永久删除单条**与**批量清理**能力。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import app
from app.models.assets import DeviceSession


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str) -> int:
    resp = client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch", "management_ip": "192.0.2.70"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _create_credential(client: TestClient, headers: dict[str, str], device_id: int) -> int:
    resp = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "采集账号", "username": "admin", "secret": "Collect@123"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _insert_session(device_id: int, status: str = "disconnected") -> int:
    """直接插入一条历史会话记录（避免真实 SSH 连接）。"""
    db = next(app.dependency_overrides[get_db]())
    try:
        session = DeviceSession(device_id=device_id, user_id=1, protocol="ssh", status=status)
        db.add(session)
        db.commit()
        db.refresh(session)
        return session.id
    finally:
        db.close()


def test_delete_single_session_record(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "删记录设备A")
    _create_credential(client, headers, device_id)
    sid = _insert_session(device_id)

    before = client.get("/api/v1/remote/sessions", headers=headers).json()
    assert any(s["id"] == sid for s in before)

    resp = client.delete(f"/api/v1/remote/sessions/{sid}/record", headers=headers)
    assert resp.status_code == 200, resp.text

    after = client.get("/api/v1/remote/sessions", headers=headers).json()
    assert not any(s["id"] == sid for s in after)

    db = next(app.dependency_overrides[get_db]())
    try:
        assert db.get(DeviceSession, sid) is None
    finally:
        db.close()


def test_delete_nonexistent_session_record_returns_404(client: TestClient):
    headers = _auth(client)
    resp = client.delete("/api/v1/remote/sessions/999999/record", headers=headers)
    assert resp.status_code == 404


def test_bulk_clear_only_disconnected(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "批量清理设备A")
    _create_credential(client, headers, device_id)
    db = next(app.dependency_overrides[get_db]())
    try:
        ids = []
        for status in ("disconnected", "disconnected", "active"):
            s = DeviceSession(device_id=device_id, user_id=1, protocol="ssh", status=status)
            db.add(s); db.flush(); ids.append(s.id)
        db.commit()
    finally:
        db.close()

    resp = client.delete(
        "/api/v1/remote/sessions/records", headers=headers,
        params={"device_id": device_id, "only_disconnected": True},
    )
    assert resp.status_code == 200, resp.text
    # 2 条 disconnected + 1 条 active 但无 SSH 句柄（stale）都被清理
    assert resp.json()["deleted"] == 3

    remaining = client.get("/api/v1/remote/sessions", headers=headers).json()
    remaining_ids = {s["id"] for s in remaining}
    assert all(sid not in remaining_ids for sid in ids)


def test_bulk_clear_preserves_session_with_live_ssh_handle(client: TestClient):
    """真正持有 SSH 句柄的 active 会话不能被"清理已断开"误删。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "活跃会话保留设备")
    live_id = _insert_session(device_id, status="active")

    # 注入一个假句柄，模拟该会话当前仍连着设备
    from app.services.remote_service import _SESSION_HANDLES, _SESSION_LOCK, SshSessionHandle

    handle = SshSessionHandle(
        client=type("FakeClient", (), {"close": lambda self: None})(),
        host="192.0.2.70", port=22, username="admin", credential_id=1,
    )
    with _SESSION_LOCK:
        _SESSION_HANDLES[live_id] = handle
    try:
        listed = client.get("/api/v1/remote/sessions", headers=headers).json()
        assert next(s for s in listed if s["id"] == live_id)["status"] == "active"

        resp = client.delete(
            "/api/v1/remote/sessions/records", headers=headers,
            params={"device_id": device_id, "only_disconnected": True},
        )
        assert resp.status_code == 200
        assert resp.json()["deleted"] == 0
        assert any(s["id"] == live_id for s in client.get("/api/v1/remote/sessions", headers=headers).json())
    finally:
        with _SESSION_LOCK:
            _SESSION_HANDLES.pop(live_id, None)


def test_bulk_clear_includes_stale_sessions(client: TestClient):
    """stale（DB 仍 active 但 SSH 句柄已丢失）也算已断开，应被清理。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "批量清理 stale 设备")
    stale_id = _insert_session(device_id, status="active")  # 无 SSH 句柄 → stale

    listed = client.get("/api/v1/remote/sessions", headers=headers).json()
    assert next(s for s in listed if s["id"] == stale_id)["status"] == "stale"

    resp = client.delete(
        "/api/v1/remote/sessions/records", headers=headers,
        params={"device_id": device_id, "only_disconnected": True},
    )
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 1
    assert not any(s["id"] == stale_id for s in client.get("/api/v1/remote/sessions", headers=headers).json())


def test_bulk_clear_all_for_device(client: TestClient):
    headers = _auth(client)
    device_a = _create_device(client, headers, "批量清理设备B")
    device_b = _create_device(client, headers, "批量清理设备C")
    db = next(app.dependency_overrides[get_db]())
    try:
        for did in (device_a, device_a, device_b):
            db.add(DeviceSession(device_id=did, user_id=1, protocol="ssh", status="active"))
        db.commit()
    finally:
        db.close()

    resp = client.delete(
        "/api/v1/remote/sessions/records", headers=headers,
        params={"device_id": device_a, "only_disconnected": False},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] == 2

    remaining = client.get("/api/v1/remote/sessions", headers=headers).json()
    assert sum(s["device_id"] == device_a for s in remaining) == 0
    assert sum(s["device_id"] == device_b for s in remaining) == 1


def test_deleting_sessions_unblocks_device_deletion(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "删会话解锁设备")
    _create_credential(client, headers, device_id)
    db = next(app.dependency_overrides[get_db]())
    try:
        for _ in range(9):
            db.add(DeviceSession(device_id=device_id, user_id=1, protocol="ssh", status="disconnected"))
        db.commit()
    finally:
        db.close()

    check = client.get(f"/api/v1/assets/devices/{device_id}/delete-check", headers=headers).json()
    assert check["can_delete"] is False
    assert any("远程会话记录" in reason for reason in check["reasons"])

    resp = client.delete(
        "/api/v1/remote/sessions/records", headers=headers,
        params={"device_id": device_id, "only_disconnected": True},
    )
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 9

    check = client.get(f"/api/v1/assets/devices/{device_id}/delete-check", headers=headers).json()
    assert not any("远程会话记录" in reason for reason in check["reasons"])


def test_close_keeps_record_but_delete_removes(client: TestClient):
    """断开操作仍保留记录（既有语义不变），永久删除才移除记录。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "断开保留记录设备")
    sid = _insert_session(device_id, status="active")

    closed = client.delete(f"/api/v1/remote/sessions/{sid}", headers=headers)
    assert closed.status_code == 200
    assert any(s["id"] == sid for s in client.get("/api/v1/remote/sessions", headers=headers).json())

    removed = client.delete(f"/api/v1/remote/sessions/{sid}/record", headers=headers)
    assert removed.status_code == 200
    assert not any(s["id"] == sid for s in client.get("/api/v1/remote/sessions", headers=headers).json())
