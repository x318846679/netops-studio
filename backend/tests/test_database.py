"""数据库配置、表结构与系统 API 测试。"""
from __future__ import annotations

import asyncio
import json
import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.database import SessionLocal, engine
from app.models import *  # noqa: F403  确保所有模型已注册
from app.core.database import Base

EXPECTED_TABLES = {
    "users", "roles", "permissions", "user_roles", "role_permissions",
    "sites", "rooms", "racks", "rack_units", "rack_installations",
    "power_units", "power_connections", "icon_registry", "device_models",
    "devices", "device_interfaces", "device_credentials", "device_sessions",
    "vrfs", "vlans", "ip_prefixes", "ip_addresses", "links", "link_endpoints",
    "link_faults", "topologies", "topology_nodes", "topology_edges",
    "topology_versions", "topology_drafts", "device_config_backups", "collection_tasks",
    "collection_results", "audit_logs", "site_backup_configs", "backup_records",
}


def test_all_tables_created():
    actual = set(Base.metadata.tables.keys())
    missing = EXPECTED_TABLES - actual
    assert not missing, f"缺少数据表: {missing}"


def test_sqlite_pragmas():
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 30000
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one().lower() == "wal"


def test_foreign_key_enforced():
    from sqlalchemy.exc import IntegrityError
    from app.models.assets import Device

    with SessionLocal() as db:
        device = Device(name="FK-测试设备", device_type="switch", site_id=999999)
        db.add(device)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            raise AssertionError("外键约束未生效")


def test_integrity_check_api(client: TestClient, admin_token: str):
    resp = client.get(
        "/api/v1/system/db/integrity-check",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["result"] == "ok"


def test_dashboard_summary(client: TestClient, admin_token: str):
    resp = client.get(
        "/api/v1/dashboard/summary",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "devices_total" in body
    assert "ip_usage_percent" in body
    assert isinstance(body["recent_activities"], list)


def test_audit_log_captures_login(client: TestClient):
    client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    token = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    ).json()["access_token"]
    resp = client.get(
        "/api/v1/system/audit-logs",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["total"] >= 1


def test_sqlite_lock_returns_actionable_conflict():
    """SQLite 写锁必须提示用户稍后重试/关闭占用程序，而不是 500 笼统报错。"""
    from app.core.errors import sqlalchemy_error_handler

    exc = OperationalError(
        "INSERT INTO device_sessions (...) VALUES (...)",
        {},
        sqlite3.OperationalError("database is locked"),
    )
    response = asyncio.run(sqlalchemy_error_handler(None, exc))
    assert response.status_code == 409
    payload = json.loads(response.body)
    assert payload["code"] == "DATABASE_BUSY"
    assert "数据库正忙" in payload["message"]
    assert "稍后重试" in payload["message"]
