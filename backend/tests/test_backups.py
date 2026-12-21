"""第八阶段：配置备份与信息采集测试。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.errors import ConflictError
from app.main import app
from app.models.assets import Device, DeviceModel
from app.services import collector_service, remote_service


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str, ip: str) -> int:
    resp = client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch", "management_ip": ip},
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


def test_manual_backup_versioning_and_diff(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "备份设备A", "192.0.2.20")
    config_v1 = "hostname R1\ninterface GigabitEthernet0/0\n ip address 10.0.0.1 255.255.255.0\n"
    config_v2 = "hostname R2\ninterface GigabitEthernet0/0\n ip address 10.0.0.1 255.255.255.0\n"

    v1 = client.post(
        "/api/v1/backups", headers=headers,
        json={"device_id": device_id, "config_text": config_v1, "notes": "基线"},
    )
    assert v1.status_code == 200, v1.text
    assert v1.json()["version"] == 1
    assert len(v1.json()["config_hash"]) == 64

    duplicate = client.post(
        "/api/v1/backups", headers=headers,
        json={"device_id": device_id, "config_text": config_v1},
    )
    assert duplicate.status_code == 409

    v2 = client.post(
        "/api/v1/backups", headers=headers,
        json={"device_id": device_id, "config_text": config_v2},
    )
    assert v2.status_code == 200
    assert v2.json()["version"] == 2

    diff = client.get(
        f"/api/v1/backups/{v2.json()['id']}/diff", headers=headers,
        params={"compare_id": v1.json()["id"]},
    )
    assert diff.status_code == 200
    assert "-hostname R1" in diff.json()["diff"]
    assert "+hostname R2" in diff.json()["diff"]

    detail = client.get(f"/api/v1/backups/{v1.json()['id']}", headers=headers)
    assert detail.json()["config_text"].startswith("hostname R1")

    deleted = client.delete(f"/api/v1/backups/{v2.json()['id']}", headers=headers)
    assert deleted.status_code == 200
    remaining = client.get("/api/v1/backups", headers=headers, params={"device_id": device_id}).json()
    assert [row["version"] for row in remaining] == [1]


def test_ssh_config_collection(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = _auth(client)
    monkeypatch.setattr(collector_service, "_ssh_execute", lambda *args, **kwargs: "hostname SW1\nvlan 10\n")
    device_id = _create_device(client, headers, "备份设备B", "192.0.2.21")
    credential_id = _create_credential(client, headers, device_id)

    collected = client.post(
        "/api/v1/backups/collect", headers=headers,
        json={"device_id": device_id, "credential_id": credential_id, "notes": "首次采集"},
    )
    assert collected.status_code == 200, collected.text
    assert collected.json()["source"] == "ssh"
    assert collected.json()["config_text"] == "hostname SW1\nvlan 10"

    duplicate = client.post(
        "/api/v1/backups/collect", headers=headers,
        json={"device_id": device_id, "credential_id": credential_id},
    )
    assert duplicate.status_code == 409


def test_collection_task_config(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = _auth(client)
    monkeypatch.setattr(collector_service, "_ssh_execute", lambda *args, **kwargs: "hostname CORE\n")
    device_id = _create_device(client, headers, "采集设备C", "192.0.2.22")
    credential_id = _create_credential(client, headers, device_id)

    created = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={"name": "核心配置采集", "task_type": "config", "device_id": device_id, "credential_id": credential_id},
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["id"]

    ran = client.post(f"/api/v1/collection/tasks/{task_id}/run", headers=headers)
    assert ran.status_code == 200, ran.text
    assert ran.json()["status"] == "success"

    results = client.get(f"/api/v1/collection/tasks/{task_id}/results", headers=headers).json()
    assert len(results) == 1
    payload = json.loads(results[0]["payload"])
    assert results[0]["result_type"] == "config"
    assert payload["version"] == 1

    backups = client.get("/api/v1/backups", headers=headers, params={"device_id": device_id}).json()
    assert backups[0]["config_text"] == "hostname CORE"


def test_arp_collection_reports_real_ip_conflicts(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = _auth(client)
    arp_output = (
        "Internet Address  Physical Address  Type\n"
        "192.168.1.10      00-11-22-33-44-55  dynamic\n"
        "192.168.1.10      aa-bb-cc-dd-ee-ff  dynamic\n"
    )
    monkeypatch.setattr(collector_service, "_ssh_execute", lambda *args, **kwargs: arp_output)
    device_id = _create_device(client, headers, "采集设备D", "192.0.2.23")
    credential_id = _create_credential(client, headers, device_id)

    created = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={"name": "ARP 采集", "task_type": "ip_conflict", "device_id": device_id, "credential_id": credential_id},
    )
    assert created.status_code == 200
    task_id = created.json()["id"]

    ran = client.post(f"/api/v1/collection/tasks/{task_id}/run", headers=headers)
    assert ran.status_code == 200, ran.text

    conflicts = client.get("/api/v1/collection/ip-conflicts", headers=headers).json()
    assert any(
        row["ip"] == "192.168.1.10" and row["kind"] == "multiple_mac" and len(row["macs"]) == 2
        for row in conflicts
    )


def test_device_delete_check_includes_config_backups(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "备份保护设备", "192.0.2.24")
    created = client.post(
        "/api/v1/backups", headers=headers,
        json={"device_id": device_id, "config_text": "hostname PROTECTED\n"},
    )
    assert created.status_code == 200

    check = client.get(f"/api/v1/assets/devices/{device_id}/delete-check", headers=headers)
    assert check.status_code == 200
    assert check.json()["can_delete"] is False
    assert any("配置备份" in reason for reason in check.json()["reasons"])


def test_backup_collect_ssh_failure_returns_conflict_not_500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """SSH 采集失败必须返回可读的业务错误（409），而不是 500「服务器内部错误」。

    真实场景：设备分页挂起或网络中断时 paramiko 抛 socket.timeout，
    若不转换，用户只能看到一个无信息量的 500。
    """
    headers = _auth(client)
    device_id = _create_device(client, headers, "采集超时设备", "192.0.2.26")
    credential_id = _create_credential(client, headers, device_id)

    def _timeout(*args, **kwargs):
        raise ConflictError("SSH 读取超时：设备在 30 秒内未返回新数据（设备可能需要交互确认、命令挂起或网络中断）")

    monkeypatch.setattr(collector_service, "_ssh_execute", _timeout)
    resp = client.post(
        "/api/v1/backups/collect", headers=headers,
        json={"device_id": device_id, "credential_id": credential_id},
    )
    assert resp.status_code == 409, resp.text
    assert "超时" in resp.json()["message"]


def test_backup_collect_retries_transient_connection_reset(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """命令执行阶段遇到设备瞬时 RST（10054）时自动重连重试一次。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "重试采集设备", "192.0.2.28")
    credential_id = _create_credential(client, headers, device_id)
    attempts: list[int] = []

    class _Client:
        def close(self) -> None:
            pass

    def _fake_connect(*args, **kwargs):
        attempts.append(1)
        return _Client()

    def _fake_read(client, command, **kwargs):
        if len(attempts) == 1:
            raise ConflictError(
                "SSH 网络异常：[WinError 10054] 远程主机强迫关闭了一个现有的连接。"
            )
        return "hostname RETRY\n", "", 0

    monkeypatch.setattr(remote_service, "connect_by_protocol", _fake_connect)
    monkeypatch.setattr(remote_service, "exec_command_read", _fake_read)
    monkeypatch.setattr(collector_service.time, "sleep", lambda seconds: None)

    resp = client.post(
        "/api/v1/backups/collect", headers=headers,
        json={"device_id": device_id, "credential_id": credential_id},
    )
    assert resp.status_code == 200, resp.text
    assert "hostname RETRY" in resp.json()["config_text"]
    assert len(attempts) == 2


def test_collection_task_records_readable_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """采集任务失败时必须把可读原因写入任务记录，而不是空的错误信息。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "采集失败设备", "192.0.2.27")
    credential_id = _create_credential(client, headers, device_id)

    def _timeout(*args, **kwargs):
        raise ConflictError("SSH 读取超时：设备在 30 秒内未返回新数据")

    monkeypatch.setattr(collector_service, "_ssh_execute", _timeout)
    created = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={"name": "失败采集", "task_type": "config", "device_id": device_id, "credential_id": credential_id},
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["id"]

    ran = client.post(f"/api/v1/collection/tasks/{task_id}/run", headers=headers)
    assert ran.status_code == 409, ran.text
    assert "超时" in ran.json()["message"]

    tasks = client.get("/api/v1/collection/tasks", headers=headers).json()
    failed = next(t for t in tasks if t["id"] == task_id)
    assert failed["status"] == "failed"
    assert "超时" in (failed["error"] or "")


def test_default_config_command_follows_cli_type():
    db = next(app.dependency_overrides[get_db]())
    try:
        model = DeviceModel(vendor="Cisco", model="IOS-XE", device_type="switch", cli_type="cisco")
        db.add(model)
        db.flush()
        device = Device(
            name="思科命令设备", device_type="switch", model_id=model.id,
            management_ip="192.0.2.25",
        )
        db.add(device)
        db.flush()
        assert collector_service.default_config_command(db, device.id) == "show running-config"
    finally:
        db.rollback()
        db.close()
