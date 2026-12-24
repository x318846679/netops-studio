"""外键一致性：可诊断报错、数据体检与自愈修复测试。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ConflictError
from app.services import data_backup_service, data_integrity_service


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _build_orphan_db(path: Path) -> None:
    """构造一张含孤儿外键引用的最小 SQLite 库。

    topology_nodes.device_id 指向 devices（RESTRICT），
    topology_nodes.site_id 指向 sites（SET NULL），便于覆盖两种修复策略。
    """
    con = sqlite3.connect(str(path))
    con.executescript(
        """
        PRAGMA foreign_keys=OFF;
        CREATE TABLE sites (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE devices (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE topology_nodes (
            id INTEGER PRIMARY KEY,
            name TEXT,
            device_id INTEGER REFERENCES devices(id) ON DELETE RESTRICT,
            site_id INTEGER REFERENCES sites(id) ON DELETE SET NULL
        );
        INSERT INTO sites (id, name) VALUES (1, '总部机房');
        INSERT INTO devices (id, name) VALUES (1, '核心交换机');
        INSERT INTO topology_nodes (id, name, device_id, site_id) VALUES (1, '正常节点', 1, 1);
        INSERT INTO topology_nodes (id, name, device_id, site_id) VALUES (2, '孤儿设备节点', 999, 1);
        INSERT INTO topology_nodes (id, name, device_id, site_id) VALUES (3, '孤儿站点节点', 1, 888);
        """
    )
    con.commit()
    con.close()


def _violations(path: Path) -> list[tuple]:
    con = sqlite3.connect(str(path))
    try:
        return list(con.execute("PRAGMA foreign_key_check"))
    finally:
        con.close()


# ---------------- 可诊断报错 ----------------

def test_validate_database_reports_actionable_details(tmp_path: Path) -> None:
    """外键不一致时，报错信息要指出哪张表、哪一列、哪一行。"""
    db_path = tmp_path / "orphan.db"
    _build_orphan_db(db_path)

    with pytest.raises(ConflictError) as exc_info:
        data_backup_service._validate_database(db_path)

    message = str(exc_info.value)
    assert "2 处外键不一致" in message
    assert "topology_nodes" in message
    assert "device_id" in message
    assert "行 2" in message
    assert "不存在的 id=999" in message
    assert "数据完整性体检" in message


def test_foreign_key_details_lists_each_violation(tmp_path: Path) -> None:
    db_path = tmp_path / "orphan.db"
    _build_orphan_db(db_path)
    con = sqlite3.connect(str(db_path))
    try:
        details = data_backup_service._foreign_key_details(con)
    finally:
        con.close()
    assert len(details) == 2
    assert any("device_id" in text and "999" in text for text in details)
    assert any("site_id" in text and "888" in text for text in details)


# ---------------- 体检与自愈 ----------------

def test_collect_violations_and_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """自愈按外键删除规则处理：RESTRICT 删子记录，SET NULL 置空。"""
    db_path = tmp_path / "orphan.db"
    _build_orphan_db(db_path)
    monkeypatch.setenv("NETOPS_DB_PATH", str(db_path))

    violations = data_integrity_service.collect_violations(db_path)
    assert len(violations) == 2
    by_column = {item["column"]: item for item in violations}
    assert by_column["device_id"]["on_delete"] == "RESTRICT"
    assert by_column["device_id"]["missing"] == 999
    assert by_column["site_id"]["on_delete"] == "SET NULL"
    assert by_column["site_id"]["missing"] == 888

    # 预演不修改数据
    plan = data_integrity_service.repair_integrity(dry_run=True)
    assert plan["dry_run"] is True
    assert plan["planned"] == 2
    assert plan["repaired"] == 0
    assert len(_violations(db_path)) == 2

    # 执行修复：先自动保存原始快照，再应用
    result = data_integrity_service.repair_integrity(dry_run=False)
    assert result["repaired"] == 2
    assert result["healthy"] is True
    assert result["remaining"] == 0
    assert _violations(db_path) == []
    safety_path = Path(result["safety_backup_path"])
    assert safety_path.exists() and safety_path.parent.name == "backups"
    # 快照保留修复前的原始状态，可回溯
    assert len(_violations(safety_path)) == 2

    con = sqlite3.connect(str(db_path))
    try:
        rows = {r[0]: r for r in con.execute(
            "SELECT id, device_id, site_id FROM topology_nodes ORDER BY id"
        )}
    finally:
        con.close()
    # RESTRICT 外键：删除孤儿子记录
    assert 2 not in rows
    # SET NULL 外键：保留记录，置空引用
    assert rows[3][1] == 1 and rows[3][2] is None
    # 正常节点不受影响
    assert rows[1][1] == 1 and rows[1][2] == 1


def test_check_integrity_healthy_on_clean_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "clean.db"
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        CREATE TABLE sites (id INTEGER PRIMARY KEY, name TEXT);
        INSERT INTO sites (id, name) VALUES (1, '总部机房');
        """
    )
    con.commit()
    con.close()
    monkeypatch.setenv("NETOPS_DB_PATH", str(db_path))
    result = data_integrity_service.check_integrity()
    assert result["healthy"] is True
    assert result["count"] == 0


# ---------------- API ----------------

def test_integrity_api_on_clean_db(client: TestClient) -> None:
    headers = _auth(client)
    resp = client.get("/api/v1/data-backup/integrity", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["healthy"] is True
    assert body["count"] == 0

    repair = client.post(
        "/api/v1/data-backup/integrity/repair",
        headers=headers,
        json={"apply": False},
    )
    assert repair.status_code == 200, repair.text
    result = repair.json()
    assert result["dry_run"] is True
    assert result["planned"] == 0
