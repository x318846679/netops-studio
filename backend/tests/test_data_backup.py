"""站点共享目录数据库备份与还原测试。"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.database import SessionLocal, engine
from app.models.assets import Device
from app.models.network import BackupRecord, DeviceConfigBackup
from app.services import backup_service, data_backup_service, share_client


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_site(client: TestClient, headers: dict[str, str], name: str) -> int:
    resp = client.post(
        "/api/v1/assets/sites",
        headers=headers,
        json={"name": name, "code": name[:8], "description": "备份测试站点"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _local_share(share_dir: Path):
    """把共享目录访问替换为本地临时目录（无需真实 net use）。"""

    @contextmanager
    def _fake(path: str | None, username=None, secret=None):
        assert path
        yield share_dir

    return _fake


def test_backup_config_encrypts_share_credentials_and_validates_path(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    headers = _auth(client)
    site_id = _create_site(client, headers, "共享备份配置站点")
    share_dir = tmp_path / "share"
    share_dir.mkdir()
    monkeypatch.setattr(data_backup_service, "share_access", _local_share(share_dir))

    bad = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={"enabled": True, "share_path": "relative/share"},
    )
    assert bad.status_code == 409, bad.text

    resp = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={
            "enabled": True,
            "scope": "full",
            "share_path": str(share_dir),
            "username": "backupuser",
            "secret": "Share@Pass123",
            "interval_hours": 6,
            "retain_count": 3,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["has_secret"] is True
    assert "secret" not in body
    assert body["scope"] == "full"
    assert body["interval_hours"] == 6

    invalid_scope = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={"scope": "everything"},
    )
    assert invalid_scope.status_code == 422

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT secret_ciphertext, secret_nonce, key_source FROM site_backup_configs WHERE site_id=:sid"),
            {"sid": site_id},
        ).one()
    assert "Share@Pass123" not in row[0]
    assert row[1] and row[2]


def test_manual_backup_lists_records_and_restores_safely(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    headers = _auth(client)
    site_id = _create_site(client, headers, "共享备份还原站点")
    share_dir = tmp_path / "restore-share"
    share_dir.mkdir()
    monkeypatch.setattr(data_backup_service, "share_access", _local_share(share_dir))

    configured = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={"enabled": True, "share_path": str(share_dir), "interval_hours": 24, "retain_count": 2},
    )
    assert configured.status_code == 200, configured.text

    run = client.post(
        f"/api/v1/data-backup/sites/{site_id}/backup", headers=headers,
        json={"scope": "database"},
    )
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["scope"] == "database"
    assert (share_dir / result["file_name"]).exists()
    assert result["size_bytes"] > 0

    records = client.get(
        "/api/v1/data-backup/records", headers=headers, params={"site_id": site_id}
    )
    assert records.status_code == 200
    locations = {row["location"] for row in records.json()}
    assert {"local", "remote"} <= locations
    local_record = next(row for row in records.json() if row["location"] == "local")

    unconfirmed = client.post(
        "/api/v1/data-backup/restore", headers=headers,
        json={"record_id": local_record["id"], "confirm": False},
    )
    assert unconfirmed.status_code == 409
    assert "确认" in unconfirmed.json()["message"]

    restored = client.post(
        "/api/v1/data-backup/restore", headers=headers,
        json={"record_id": local_record["id"], "confirm": True},
    )
    assert restored.status_code == 200, restored.text
    assert Path(restored.json()["safety_backup_path"]).exists()

    # 还原后数据库仍可正常读写，站点配置随之保留。
    after = client.get(f"/api/v1/data-backup/configs/{site_id}", headers=headers)
    assert after.status_code == 200, after.text
    assert after.json()["site_id"] == site_id


def test_full_backup_archives_runtime_files_and_restores_safely(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    headers = _auth(client)
    site_id = _create_site(client, headers, "全量备份还原站点")
    share_dir = tmp_path / "full-share"
    share_dir.mkdir()

    project_root = tmp_path / "project"
    config_file = project_root / "config" / "settings.yaml"
    runtime_file = project_root / "data" / "runtime.txt"
    key_file = project_root / "data" / "credentials" / "master.key.dpapi"
    icon_file = project_root / "resources" / "icons" / "test.svg"
    for path, content in (
        (config_file, "theme: light\n"),
        (runtime_file, "runtime-original"),
        (icon_file, "<svg xmlns='http://www.w3.org/2000/svg'/>"),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(b"dummy-master-key")
    monkeypatch.setattr(data_backup_service, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(data_backup_service, "share_access", _local_share(share_dir))

    configured = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={"enabled": True, "scope": "full", "share_path": str(share_dir), "retain_count": 2},
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["scope"] == "full"

    run = client.post(
        f"/api/v1/data-backup/sites/{site_id}/backup", headers=headers,
        json={"scope": "full"},
    )
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["scope"] == "full"
    assert result["file_name"].endswith(".zip")

    remote_archive = share_dir / result["file_name"]
    assert remote_archive.exists()
    with zipfile.ZipFile(remote_archive) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["scope"] == "full"
        entries = manifest["files"]
        paths = {entry["path"] for entry in entries}
        assert {
            "data/netops.db", "config/settings.yaml", "data/runtime.txt",
            "data/credentials/master.key.dpapi", "resources/icons/test.svg",
        } <= paths
        for entry in entries:
            digest = hashlib.sha256(archive.read(entry["path"])).hexdigest()
            assert digest == entry["sha256"]

    config_file.write_text("theme: dark\n", encoding="utf-8")
    runtime_file.write_text("runtime-changed", encoding="utf-8")
    key_file.write_bytes(b"changed-master-key")

    records = client.get(
        "/api/v1/data-backup/records", headers=headers, params={"site_id": site_id}
    )
    assert records.status_code == 200
    local_full = next(
        row for row in records.json()
        if row["scope"] == "full" and row["location"] == "local" and row["status"] == "success"
    )

    restored = client.post(
        "/api/v1/data-backup/restore", headers=headers,
        json={"record_id": local_full["id"], "confirm": True},
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["scope"] == "full"
    assert Path(body["safety_backup_path"]).suffix == ".zip"
    assert Path(body["safety_backup_path"]).exists()
    assert "重启服务" in body["message"]
    assert config_file.read_text(encoding="utf-8") == "theme: light\n"
    assert runtime_file.read_text(encoding="utf-8") == "runtime-original"
    assert key_file.read_bytes() == b"dummy-master-key"

    after = client.get(f"/api/v1/data-backup/configs/{site_id}", headers=headers)
    assert after.status_code == 200, after.text


def test_device_config_backup_exports_collected_configs_in_plaintext_and_restores(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    headers = _auth(client)
    site_id = _create_site(client, headers, "设备配置备份站点")
    share_dir = tmp_path / "device-config-share"
    share_dir.mkdir()
    monkeypatch.setattr(data_backup_service, "share_access", _local_share(share_dir))

    marker = "COLLECTED_CONFIG_MARKER_7f3a"
    manual_marker = "MANUAL_CONFIG_MARKER_9c2d"
    with SessionLocal() as db:
        device = Device(
            name="配置备份交换机", device_type="switch", site_id=site_id,
            management_ip="192.0.2.77", status="active",
        )
        db.add(device)
        db.flush()
        backup_service.store_collected_backup(
            db, device.id, f"hostname SW1\n{marker}\n", "原始版本"
        )
        backup_service.store_collected_backup(
            db, device.id, f"hostname SW1\n{marker}\ninterface Gi0/1\n", "变更版本"
        )
        backup_service.create_manual_backup(
            db, device.id, f"hostname MANUAL\n{manual_marker}\n", "手工录入版本"
        )
        db.commit()
        device_id = device.id

    configured = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={
            "enabled": True, "scope": "device_config", "share_path": str(share_dir),
            "interval_hours": 24, "retain_count": 3,
        },
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["scope"] == "device_config"

    run = client.post(
        f"/api/v1/data-backup/sites/{site_id}/backup", headers=headers,
        json={"scope": "device_config"},
    )
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["scope"] == "device_config"
    assert result["file_name"].endswith(".zip")

    remote_archive = share_dir / result["file_name"]
    with zipfile.ZipFile(remote_archive) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["scope"] == "device_config"
        assert manifest["version"] == 2
        assert manifest["encryption"] == "none"
        assert manifest["config_count"] == 2
        assert len(manifest["configs"]) == 2
        config_files = [
            name for name in archive.namelist()
            if name.startswith("data/device_config_backups/") and name.endswith(".txt")
        ]
        assert len(config_files) == 2
        all_text = "\n".join(archive.read(name).decode("utf-8") for name in config_files)
        assert marker in all_text
        assert "interface Gi0/1" in all_text
        assert manual_marker not in all_text
        for entry in manifest["configs"]:
            assert entry["source"] == "ssh"
            text = archive.read(entry["file"]).decode("utf-8")
            assert hashlib.sha256(text.encode("utf-8")).hexdigest() == entry["sha256"]
            assert backup_service._config_hash(text) == entry["config_hash"]

    records = client.get(
        "/api/v1/data-backup/records", headers=headers, params={"site_id": site_id}
    )
    assert records.status_code == 200
    local_record = next(
        row for row in records.json()
        if row["scope"] == "device_config" and row["location"] == "local" and row["status"] == "success"
    )

    # 模拟配置历史丢失：设备仍在，但版本记录被清空。
    with SessionLocal() as db:
        db.query(DeviceConfigBackup).filter(DeviceConfigBackup.device_id == device_id).delete()
        db.commit()

    restored = client.post(
        "/api/v1/data-backup/restore", headers=headers,
        json={"record_id": local_record["id"], "confirm": True},
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["scope"] == "device_config"
    assert "新增 2 个" in body["message"]
    assert Path(body["safety_backup_path"]).exists()

    with SessionLocal() as db:
        rows = list(db.scalars(
            select(DeviceConfigBackup)
            .where(DeviceConfigBackup.device_id == device_id)
            .order_by(DeviceConfigBackup.version)
        ))
        assert [row.version for row in rows] == [1, 2]
        assert marker in rows[-1].config_text
        assert all(row.source == "ssh" for row in rows)

    # 导入配置版本不应覆盖数据库，其余记录仍可正常读取。
    after = client.get(f"/api/v1/data-backup/configs/{site_id}", headers=headers)
    assert after.status_code == 200, after.text
    assert after.json()["scope"] == "device_config"


def test_device_config_backup_rejects_site_without_collected_configs(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    headers = _auth(client)
    site_id = _create_site(client, headers, "无采集配置站点")
    share_dir = tmp_path / "empty-device-config-share"
    share_dir.mkdir()
    monkeypatch.setattr(data_backup_service, "share_access", _local_share(share_dir))

    configured = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={"enabled": True, "scope": "device_config", "share_path": str(share_dir)},
    )
    assert configured.status_code == 200, configured.text

    run = client.post(
        f"/api/v1/data-backup/sites/{site_id}/backup", headers=headers,
        json={"scope": "device_config"},
    )
    assert run.status_code == 409
    assert "没有配置备份模块采集的配置" in run.json()["message"]
    assert list(share_dir.iterdir()) == []


def test_retention_does_not_delete_other_scope_remote_backups(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    headers = _auth(client)
    site_id = _create_site(client, headers, "保留策略隔离站点")
    share_dir = tmp_path / "retention-share"
    share_dir.mkdir()
    monkeypatch.setattr(data_backup_service, "share_access", _local_share(share_dir))

    full_name = "netops_full_保留测试.zip"
    full_file = share_dir / full_name
    full_file.write_bytes(b"fake-full-backup")
    with SessionLocal() as db:
        device = Device(
            name="采集设备", device_type="switch", site_id=site_id,
            management_ip="192.0.2.88", status="active",
        )
        db.add(device)
        db.flush()
        backup_service.store_collected_backup(db, device.id, "hostname KEEP\n")
        db.add(BackupRecord(
            site_id=site_id, kind="manual", scope="full", location="remote",
            status="success", file_name=full_name, file_path=str(full_file),
            size_bytes=full_file.stat().st_size, message="保留测试全量副本",
        ))
        db.commit()

    configured = client.put(
        f"/api/v1/data-backup/configs/{site_id}", headers=headers,
        json={"enabled": True, "scope": "full", "share_path": str(share_dir), "retain_count": 1},
    )
    assert configured.status_code == 200, configured.text

    run = client.post(
        f"/api/v1/data-backup/sites/{site_id}/backup", headers=headers,
        json={"scope": "device_config"},
    )
    assert run.status_code == 200, run.text

    assert full_file.exists()
    records = client.get(
        "/api/v1/data-backup/records", headers=headers, params={"site_id": site_id}
    )
    assert records.status_code == 200
    assert any(
        row["scope"] == "full" and row["location"] == "remote"
        for row in records.json()
    )


def test_free_drive_skips_letters_used_by_windows(monkeypatch: pytest.MonkeyPatch):
    """盘符探测必须基于已占用集合，不能对不可访问盘符调用 Path.exists。"""
    monkeypatch.setattr(share_client, "_used_drives", lambda: {"X", "Y", "Z"})
    assert share_client._free_drive() == "W"


def test_net_use_error_classifiers():
    assert share_client._is_drive_in_use_error("发生系统错误 85。\n本地设备名已在使用中。")
    assert share_client._is_drive_in_use_error("System error 85 has occurred.")
    assert share_client._is_multi_user_connection_error("发生系统错误 1219。")
    assert share_client._is_multi_user_connection_error("Multiple connections to a server by the same user")
    assert not share_client._is_drive_in_use_error("用户名或密码错误")
    assert not share_client._is_multi_user_connection_error("拒绝访问")


def test_direct_share_usable_checks_write(tmp_path: Path):
    assert share_client._direct_share_usable(tmp_path) is True
    assert list(tmp_path.iterdir()) == []

    a_file = tmp_path / "not-a-directory.txt"
    a_file.write_text("x", encoding="utf-8")
    assert share_client._direct_share_usable(a_file) is False
