"""拓扑草稿闭环、乐观锁、版本保护、权限细化与 Alembic 基线测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.schemas.topology import TopologyGenerateOut
from app.services import topology_ai


def _auth(client, token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ai_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "ai_config.json"
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(path))
    monkeypatch.delenv("NETOPS_AI_API_KEY", raising=False)
    return path


def _create_topology(client, token: str, name: str) -> dict:
    resp = client.post(
        "/api/v1/topology",
        headers=_auth(client, token),
        json={"name": name, "category": "lan"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_ai_draft_preview_diff_and_apply(client, admin_token: str, ai_config_path: Path) -> None:
    """草稿确认前不改正式拓扑；确认后事务写入并自动快照。"""
    topo = _create_topology(client, admin_token, "草稿预览测试")
    tid = topo["id"]
    try:
        client.post(
            f"/api/v1/topology/{tid}/nodes",
            headers=_auth(client, admin_token),
            json={"node_type": "device", "name": "原有核心交换机", "device_type": "switch"},
        )
        rev = client.get(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token)).json()["revision"]

        draft_resp = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(client, admin_token),
            json={
                "description": "防火墙连接两台核心交换机，核心交换机连接三台接入交换机",
                "replace": True,
                "expected_revision": rev,
            },
        )
        assert draft_resp.status_code == 200, draft_resp.text
        draft = draft_resp.json()
        assert draft["status"] == "pending"
        assert draft["base_revision"] == rev
        assert draft["validation"]["valid"] is True
        assert draft["diff"]["replace"] is True
        assert "原有核心交换机" in draft["diff"]["removed_nodes"]
        assert draft["diff"]["added_nodes"]
        assert draft["diff"]["added_edges"] == len(draft["edges"])
        assert draft["intro"]["principle"]

        # 确认前正式拓扑一字未动
        assert len(client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json()) == 1
        assert client.get(f"/api/v1/topology/{tid}/edges", headers=_auth(client, admin_token)).json() == []
        assert len(client.get(f"/api/v1/topology/{tid}/drafts", headers=_auth(client, admin_token)).json()) == 1

        apply_resp = client.post(
            f"/api/v1/topology/{tid}/drafts/{draft['id']}/apply",
            headers=_auth(client, admin_token),
            json={"expected_revision": rev},
        )
        assert apply_resp.status_code == 200, apply_resp.text
        applied = apply_resp.json()
        assert applied["created_nodes"] == len(draft["nodes"])
        assert applied["created_edges"] == len(draft["edges"])
        assert applied["auto_snapshot_version"] is not None
        assert applied["revision"] > rev

        nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json()
        assert len(nodes) == len(draft["nodes"])
        assert all(node["device_id"] is None for node in nodes)
        versions = client.get(f"/api/v1/topology/{tid}/versions", headers=_auth(client, admin_token)).json()
        assert any(v["description"] == "AI 覆盖前自动快照" for v in versions)

        # 幂等保护：已应用草稿不可重复应用
        again = client.post(
            f"/api/v1/topology/{tid}/drafts/{draft['id']}/apply",
            headers=_auth(client, admin_token),
        )
        assert again.status_code == 409
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_draft_revision_conflict_rejected(client, admin_token: str, ai_config_path: Path) -> None:
    """生成草稿后拓扑被改动，应用必须被拒绝且不留部分写入。"""
    topo = _create_topology(client, admin_token, "草稿并发冲突")
    tid = topo["id"]
    try:
        draft = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(client, admin_token),
            json={"description": "防火墙连接两台核心交换机"},
        ).json()

        added = client.post(
            f"/api/v1/topology/{tid}/nodes",
            headers=_auth(client, admin_token),
            json={"node_type": "device", "name": "他人新增节点"},
        )
        assert added.status_code == 200

        conflict = client.post(
            f"/api/v1/topology/{tid}/drafts/{draft['id']}/apply",
            headers=_auth(client, admin_token),
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "REVISION_CONFLICT"
        assert conflict.json()["detail"]["current_revision"] > draft["base_revision"]

        # 拓扑保持在他人编辑后的状态，未被草稿覆盖
        nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json()
        assert [node["name"] for node in nodes] == ["他人新增节点"]
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_expected_revision_guard_on_mutations(client, admin_token: str) -> None:
    """带 expected_revision 的写操作拒绝过期修订号。"""
    topo = _create_topology(client, admin_token, "乐观锁守卫")
    tid = topo["id"]
    rev = topo["revision"]
    try:
        ok = client.post(
            f"/api/v1/topology/{tid}/nodes?expected_revision={rev}",
            headers=_auth(client, admin_token),
            json={"node_type": "device", "name": "节点A"},
        )
        assert ok.status_code == 200, ok.text
        assert client.get(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token)).json()["revision"] > rev

        stale = client.post(
            f"/api/v1/topology/{tid}/nodes?expected_revision={rev}",
            headers=_auth(client, admin_token),
            json={"node_type": "device", "name": "节点B"},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "REVISION_CONFLICT"
        assert len(client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json()) == 1
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_draft_validation_blocks_ip_conflict_and_dangling_edge(
    client, admin_token: str, ai_config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """草稿规则校验作为权威校验，阻断 IP 冲突与悬空连线。"""
    def fake_generate(db, user, topo_id, description, *, apply=True, replace=True, expected_revision=None):
        return TopologyGenerateOut(
            source="rule",
            summary="非法草稿",
            nodes=[
                {"key": "a", "name": "防火墙A", "device_type": "firewall", "device_ip": "10.0.0.1", "layer": 2},
                {"key": "b", "name": "核心B", "device_type": "switch", "device_ip": "10.0.0.1", "layer": 3},
            ],
            edges=[{"source": "a", "target": "missing", "link_role": "physical"}],
            intro={"principle": "p", "scenarios": ["s"], "key_points": ["k"]},
        )

    monkeypatch.setattr(topology_ai, "generate_topology", fake_generate)
    topo = _create_topology(client, admin_token, "非法草稿拦截")
    tid = topo["id"]
    try:
        draft = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(client, admin_token),
            json={"description": "非法草稿测试"},
        )
        assert draft.status_code == 200, draft.text
        validation = draft.json()["validation"]
        assert validation["valid"] is False
        assert any("IP 地址冲突" in err for err in validation["errors"])
        assert any("不存在的节点" in err for err in validation["errors"])

        apply_resp = client.post(
            f"/api/v1/topology/{tid}/drafts/{draft.json()['id']}/apply",
            headers=_auth(client, admin_token),
        )
        assert apply_resp.status_code == 409
        assert client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json() == []
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_draft_append_and_discard(client, admin_token: str, ai_config_path: Path) -> None:
    """追加模式保留原有节点；草稿可废弃。"""
    topo = _create_topology(client, admin_token, "草稿追加与废弃")
    tid = topo["id"]
    try:
        client.post(
            f"/api/v1/topology/{tid}/nodes",
            headers=_auth(client, admin_token),
            json={"node_type": "device", "name": "原有核心交换机", "device_type": "switch"},
        )
        draft = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(client, admin_token),
            json={"description": "防火墙连接两台服务器", "replace": False},
        ).json()
        assert draft["diff"]["removed_nodes"] == []
        assert draft["diff"]["replace"] is False

        applied = client.post(
            f"/api/v1/topology/{tid}/drafts/{draft['id']}/apply",
            headers=_auth(client, admin_token),
        )
        assert applied.status_code == 200, applied.text
        names = [n["name"] for n in client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json()]
        assert "原有核心交换机" in names
        assert len(names) == 1 + len(draft["nodes"])

        another = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(client, admin_token),
            json={"description": "接入交换机连接办公电脑"},
        ).json()
        discarded = client.post(
            f"/api/v1/topology/{tid}/drafts/{another['id']}/discard",
            headers=_auth(client, admin_token),
        )
        assert discarded.status_code == 200
        assert discarded.json()["status"] == "discarded"
        assert client.get(f"/api/v1/topology/{tid}/drafts", headers=_auth(client, admin_token)).json() == []
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_restore_creates_new_version_and_keeps_history(client, admin_token: str) -> None:
    """恢复历史版本生成新版本，历史版本仍可查询。"""
    topo = _create_topology(client, admin_token, "恢复生成新版本")
    tid = topo["id"]
    try:
        client.post(
            f"/api/v1/topology/{tid}/nodes",
            headers=_auth(client, admin_token),
            json={"node_type": "device", "name": "版本节点"},
        )
        v1 = client.post(f"/api/v1/topology/{tid}/save", headers=_auth(client, admin_token)).json()["version"]
        client.delete(
            f"/api/v1/topology/{tid}/nodes/{client.get(f'/api/v1/topology/{tid}/nodes', headers=_auth(client, admin_token)).json()[0]['id']}",
            headers=_auth(client, admin_token),
        )
        resp = client.post(
            f"/api/v1/topology/{tid}/restore",
            headers=_auth(client, admin_token),
            json={"version": v1},
        )
        assert resp.status_code == 200, resp.text
        versions = client.get(f"/api/v1/topology/{tid}/versions", headers=_auth(client, admin_token)).json()
        descriptions = [v["description"] for v in versions]
        assert "恢复前自动快照" in descriptions
        assert f"恢复自 v{v1}" in descriptions
        assert len(client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json()) == 1
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_topology_granular_permissions(client, admin_token: str, ai_config_path: Path) -> None:
    """只读用户不可分析/生成；运维人员可生成草稿但不可应用或删除。"""
    roles = {
        role["code"]: role["id"]
        for role in client.get("/api/v1/system/roles", headers=_auth(client, admin_token)).json()
    }
    for username, role_code in (("readonly_probe", "read_only"), ("operator_probe", "network_operator")):
        created = client.post(
            "/api/v1/system/users",
            headers=_auth(client, admin_token),
            json={
                "username": username,
                "password": "User@12345",
                "role_ids": [roles[role_code]],
            },
        )
        assert created.status_code == 200, created.text

    def login(username: str) -> str:
        resp = client.post("/api/v1/auth/login", json={"username": username, "password": "User@12345"})
        assert resp.status_code == 200, resp.text
        return resp.json()["access_token"]

    topo = _create_topology(client, admin_token, "权限细化测试")
    tid = topo["id"]
    try:
        ro = _auth(client, login("readonly_probe"))
        op = _auth(client, login("operator_probe"))
        assert client.post(f"/api/v1/topology/{tid}/analysis", headers=ro, json={}).status_code == 403
        assert client.post(f"/api/v1/topology/{tid}/ai-draft", headers=ro, json={"description": "防火墙连接核心交换机"}).status_code == 403
        assert client.get(f"/api/v1/topology/{tid}/snapshot", headers=ro).status_code == 200

        draft_resp = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=op,
            json={"description": "防火墙连接核心交换机"},
        )
        assert draft_resp.status_code == 200, draft_resp.text
        draft_id = draft_resp.json()["id"]
        assert client.post(f"/api/v1/topology/{tid}/drafts/{draft_id}/apply", headers=op).status_code == 403
        assert client.delete(f"/api/v1/topology/{tid}", headers=op).status_code == 403
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_draft_apply_failure_rolls_back_completely(
    client, admin_token: str, ai_config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """应用过程中发生异常时，已写入的节点/边/草稿状态全部回滚。"""
    from app.services import topology_draft

    original = topology_ai.apply_draft

    def failing_apply(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("模拟 IPAM 写入失败")

    monkeypatch.setattr(topology_ai, "apply_draft", failing_apply)
    topo = _create_topology(client, admin_token, "草稿事务回滚")
    tid = topo["id"]
    try:
        draft = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(client, admin_token),
            json={"description": "防火墙连接两台核心交换机"},
        ).json()
        with pytest.raises(RuntimeError, match="模拟 IPAM 写入失败"):
            client.post(
                f"/api/v1/topology/{tid}/drafts/{draft['id']}/apply",
                headers=_auth(client, admin_token),
            )
        assert client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(client, admin_token)).json() == []
        assert client.get(f"/api/v1/topology/{tid}/edges", headers=_auth(client, admin_token)).json() == []
        remaining = client.get(f"/api/v1/topology/{tid}/drafts", headers=_auth(client, admin_token)).json()
        assert len(remaining) == 1 and remaining[0]["status"] == "pending"
        assert client.get(f"/api/v1/topology/{tid}/versions", headers=_auth(client, admin_token)).json() == []
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(client, admin_token))


def test_alembic_baseline_on_empty_and_legacy_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Alembic 基线在空库建全表，在旧库就地补列且不丢数据。"""
    from alembic import command
    from alembic.config import Config

    backend_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))

    import sqlite3

    # 空库升级
    empty_db = tmp_path / "empty.db"
    monkeypatch.setenv("NETOPS_DB_PATH", str(empty_db))
    command.upgrade(cfg, "head")
    with sqlite3.connect(str(empty_db)) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(topologies)")}
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "revision" in cols
    assert "topology_drafts" in tables
    assert "alembic_version" in tables

    # 旧库：只有 topologies(id, name) 且有一行数据，升级后补列且保留数据
    legacy_db = tmp_path / "legacy.db"
    with sqlite3.connect(str(legacy_db)) as conn:
        conn.execute("CREATE TABLE topologies (id INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL)")
        conn.execute("INSERT INTO topologies (id, name) VALUES (1, '旧库拓扑')")
    monkeypatch.setenv("NETOPS_DB_PATH", str(legacy_db))
    command.upgrade(cfg, "head")
    with sqlite3.connect(str(legacy_db)) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(topologies)")}
        row = conn.execute("SELECT name FROM topologies WHERE id=1").fetchone()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "revision" in cols and "design_intro" in cols
    assert "topology_drafts" in tables
    assert row == ("旧库拓扑",)
