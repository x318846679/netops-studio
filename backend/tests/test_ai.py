"""AI 助手配置、上下文注入与问答 API 测试。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.assets import Site
from app.models.auth import User
from app.models.inventory import Material, StockMovement
from app.models.network import AuditLog
from app.security.credential_vault import CredentialVaultError
from app.services import ai_platform_tools, ai_service


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ai_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "ai_config.json"
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(path))
    monkeypatch.delenv("NETOPS_AI_API_KEY", raising=False)
    return path


def test_ai_config_round_trip_is_redacted(
    client, admin_token: str, ai_config_path: Path
) -> None:
    resp = client.put(
        "/api/v1/ai/config",
        headers=_auth(admin_token),
        json={
            "enabled": True,
            "base_url": "https://llm.example.com/v1/",
            "model": "test-model",
            "api_key": "sk-test-secret",
            "temperature": 0.3,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["enabled"] is True
    assert data["base_url"] == "https://llm.example.com/v1"
    assert data["model"] == "test-model"
    assert data["has_api_key"] is True
    assert "sk-test-secret" not in json.dumps(data, ensure_ascii=False)

    raw = ai_config_path.read_text(encoding="utf-8")
    assert "sk-test-secret" not in raw
    stored = json.loads(raw)
    assert stored["api_key_ciphertext"]
    assert stored["api_key_nonce"]

    follow = client.get("/api/v1/ai/config", headers=_auth(admin_token))
    assert follow.status_code == 200
    assert follow.json()["has_api_key"] is True


def test_ai_chat_injects_module_context_and_calls_model(
    client, admin_token: str, ai_config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_resp = client.put(
        "/api/v1/ai/config",
        headers=_auth(admin_token),
        json={
            "enabled": True,
            "base_url": "https://llm.example.com/v1",
            "model": "test-model",
            "api_key": "sk-test-secret",
        },
    )
    assert config_resp.status_code == 200, config_resp.text

    device_resp = client.post(
        "/api/v1/assets/devices",
        headers=_auth(admin_token),
        json={
            "name": "AI-测试交换机",
            "device_type": "switch",
            "management_ip": "192.0.2.10",
            "status": "online",
        },
    )
    assert device_resp.status_code == 200, device_resp.text

    captured: dict[str, object] = {}

    def fake_call(config, api_key, messages):
        captured["config"] = config
        captured["api_key"] = api_key
        captured["messages"] = messages
        return "建议补充冗余上联链路。", {"total_tokens": 42}

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    resp = client.post(
        "/api/v1/ai/chat",
        headers=_auth(admin_token),
        json={"question": "分析设备状态", "module": "devices"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["answer"] == "建议补充冗余上联链路。"
    assert data["module"] == "devices"
    assert data["model"] == "test-model"
    assert data["usage"] == {"total_tokens": 42}
    assert captured["api_key"] == "sk-test-secret"

    messages = captured["messages"]
    assert isinstance(messages, list)
    assert messages[0]["role"] == "system"
    assert "当前模块：devices" in messages[1]["content"]
    assert "AI-测试交换机" in messages[1]["content"]


def test_ai_chat_rejects_when_disabled(
    client, admin_token: str, ai_config_path: Path
) -> None:
    resp = client.post(
        "/api/v1/ai/chat",
        headers=_auth(admin_token),
        json={"question": "你好", "module": "general"},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "AI_DISABLED"


def test_ai_suggestions_by_module(client, admin_token: str) -> None:
    resp = client.get(
        "/api/v1/ai/suggestions",
        params={"module": "links"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) >= 2
    assert all(item["module"] == "links" for item in items)


def test_ai_config_falls_back_when_credential_vault_unavailable(
    client, admin_token: str, ai_config_path: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NETOPS_AI_KEY_PATH", str(tmp_path / "ai_config.key"))

    def broken_vault(_secret: str):
        raise CredentialVaultError("vault unavailable")

    monkeypatch.setattr(ai_service, "encrypt_secret", broken_vault)
    resp = client.put(
        "/api/v1/ai/config",
        headers=_auth(admin_token),
        json={"enabled": True, "api_key": "fallback-secret"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["has_api_key"] is True
    assert resp.json()["api_key_source"] == "local_keyfile"
    assert ai_service.get_api_key() == "fallback-secret"


def _enable_ai(client, admin_token: str) -> None:
    resp = client.put(
        "/api/v1/ai/config",
        headers=_auth(admin_token),
        json={
            "enabled": True,
            "base_url": "https://llm.example.com/v1",
            "model": "test-model",
            "api_key": "sk-test-secret",
        },
    )
    assert resp.status_code == 200, resp.text


def test_ai_chat_executes_platform_tool_calls(
    client, admin_token: str, ai_config_path: Path, monkeypatch: pytest.MonkeyPatch,
    db_session,
) -> None:
    _enable_ai(client, admin_token)
    payload = json.dumps([{
        "name": "platform_create",
        "arguments": {
            "resource": "site",
            "data": {"name": "AI-工具测试站点", "code": "AI-TOOL", "description": "由 AI 创建"},
        },
    }], ensure_ascii=False)
    first_answer = f"<<<AI_TOOLS>>>\n{payload}\n<<<END_AI_TOOLS>>>"
    responses = iter([(first_answer, {"total_tokens": 11}), ("站点已创建。", {"total_tokens": 9})])
    calls: list[list[dict[str, str]]] = []

    def fake_call(config, api_key, messages):
        calls.append(messages)
        return next(responses)

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    resp = client.post(
        "/api/v1/ai/chat",
        headers=_auth(admin_token),
        json={"question": "创建站点 AI-工具测试站点", "module": "general", "allow_write": True},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["answer"] == "站点已创建。"
    assert len(data["operations"]) == 1
    assert data["operations"][0]["status"] == "success"
    assert data["operations"][0]["resource"] == "site"
    assert len(calls) == 2
    assert "平台已执行工具调用" in calls[1][-1]["content"]

    site = db_session.scalar(select(Site).where(Site.name == "AI-工具测试站点"))
    assert site is not None
    assert site.code == "AI-TOOL"
    assert db_session.scalar(
        select(AuditLog).where(AuditLog.action == "ai.tool.platform_create")
    ) is not None


def test_platform_tools_crud_and_forbidden_boundaries(db_session) -> None:
    admin = db_session.scalar(select(User).where(User.username == "admin"))
    assert admin is not None

    created = ai_platform_tools.execute_tool_call(
        db_session, admin, "platform_create",
        {"resource": "site", "data": {"name": "AI-CRUD-站点", "code": "AI-CRUD"}},
    )
    assert created["status"] == "success"
    site_id = created["target_id"]

    updated = ai_platform_tools.execute_tool_call(
        db_session, admin, "platform_update",
        {"resource": "site", "id": site_id, "data": {"description": "AI 已更新"}},
    )
    assert updated["status"] == "success"
    assert updated["data"]["description"] == "AI 已更新"

    listed = ai_platform_tools.execute_tool_call(
        db_session, admin, "platform_list",
        {"resource": "site", "filters": {"code": "AI-CRUD"}, "limit": 5},
    )
    assert listed["status"] == "success"
    assert any(item["id"] == site_id for item in listed["data"])

    deleted = ai_platform_tools.execute_tool_call(
        db_session, admin, "platform_delete", {"resource": "site", "id": site_id}
    )
    assert deleted["status"] == "success"
    assert db_session.get(Site, site_id) is None

    forbidden = ai_platform_tools.execute_tool_call(
        db_session, admin, "platform_list", {"resource": "device_credential"}
    )
    assert forbidden["status"] == "error"
    assert "远程登录凭据" in forbidden["error"]

    readonly = SimpleNamespace(
        is_superuser=False, permissions={"ai:read", "device:read"},
        id=999, username="readonly-tester",
    )
    denied = ai_platform_tools.execute_tool_call(
        db_session, readonly, "platform_create",
        {"resource": "device", "data": {"name": "AI-禁止设备", "device_type": "switch"}},
    )
    assert denied["status"] == "error"
    assert "ai:write" in denied["error"]

    switched_off = ai_platform_tools.execute_tool_call(
        db_session, admin, "platform_create",
        {"resource": "device", "data": {"name": "AI-关闭写入", "device_type": "switch"}},
        allow_write=False,
    )
    assert switched_off["status"] == "error"
    assert "已关闭 AI 直接修改数据" in switched_off["error"]


def test_inventory_quick_inbound_creates_then_reuses_material(db_session) -> None:
    """AI 应能用一次工具调用完成新物料建档 + 入库，并复用已有物料。"""
    admin = db_session.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    code = f"AI-QI-{uuid4().hex[:6].upper()}"
    name = "AI-快速入库交换机"
    material = None
    movement_ids: list[int] = []
    try:
        created = ai_platform_tools.execute_tool_call(
            db_session, admin, "inventory_quick_inbound",
            {
                "material_code": code.lower(),
                "material_name": name,
                "unit": "台",
                "quantity": 5,
                "unit_price": 120,
                "movement_type": "purchase_in",
                "handler": "AI-测试",
                "remark": "AI 自动建物料入库",
            },
        )
        assert created["status"] == "success", created
        assert created["data"]["material"]["created"] is True
        movement_ids.append(created["target_id"])

        material = db_session.scalar(select(Material).where(Material.code == code.upper()))
        assert material is not None
        assert material.name == name
        assert material.unit_price == 120

        movement = db_session.get(StockMovement, created["target_id"])
        assert movement is not None
        assert movement.material_id == material.id
        assert movement.direction == "in"
        assert movement.quantity == 5
        assert movement.doc_no.startswith("IN")
        assert db_session.scalar(
            select(AuditLog).where(AuditLog.action == "ai.tool.inventory_quick_inbound")
        ) is not None

        reused = ai_platform_tools.execute_tool_call(
            db_session, admin, "inventory_quick_inbound",
            {
                "material_id": material.id,
                "quantity": 2,
                "movement_type": "return_in",
                "handler": "AI-测试",
            },
        )
        assert reused["status"] == "success", reused
        assert reused["data"]["material"]["created"] is False
        movement_ids.append(reused["target_id"])
        assert db_session.get(StockMovement, reused["target_id"]).quantity == 2

        readonly = SimpleNamespace(
            is_superuser=False,
            permissions={"ai:read", "inventory:read", "inventory:write"},
            id=1000, username="inventory-readonly-tester",
        )
        denied = ai_platform_tools.execute_tool_call(
            db_session, readonly, "inventory_quick_inbound",
            {"material_id": material.id, "quantity": 1},
        )
        assert denied["status"] == "error"
        assert "ai:write" in denied["error"]

        assert "inventory_quick_inbound" in ai_platform_tools.prompt_text(admin)
    finally:
        for movement_id in movement_ids:
            row = db_session.get(StockMovement, movement_id)
            if row is not None:
                db_session.delete(row)
        if material is not None:
            db_session.delete(material)
        db_session.commit()


@pytest.mark.parametrize("module", ["inventory", "tasks"])
def test_ai_suggestions_for_inventory_and_tasks(client, admin_token: str, module: str) -> None:
    resp = client.get(
        "/api/v1/ai/suggestions",
        params={"module": module},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    assert len(items) >= 2
    assert all(item["module"] == module for item in items)
    if module == "inventory":
        assert any(item["label"] == "新建物料并入库" for item in items)
