"""系统管理 API 测试：概览、用户、角色权限、审计与安全约束。"""
from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_system_overview_users_roles_permissions(client: TestClient):
    headers = _auth(client)
    overview = client.get("/api/v1/system/overview", headers=headers)
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["users_total"] >= 1
    assert data["roles_total"] >= 4
    assert data["permissions_total"] >= 1

    users = client.get("/api/v1/system/users", headers=headers)
    assert users.status_code == 200, users.text
    assert any(user["username"] == "admin" for user in users.json())

    roles = client.get("/api/v1/system/roles", headers=headers)
    assert roles.status_code == 200, roles.text
    system_admin = next(role for role in roles.json() if role["code"] == "system_admin")
    assert system_admin["is_builtin"] is True
    assert any(permission["code"] == "*" for permission in system_admin["permissions"])

    permissions = client.get("/api/v1/system/permissions", headers=headers)
    assert permissions.status_code == 200, permissions.text
    assert any(permission["code"] == "*" for permission in permissions.json())


def test_system_user_and_role_crud_with_audit(client: TestClient):
    headers = _auth(client)
    suffix = uuid4().hex[:8]
    role_id: int | None = None
    user_id: int | None = None
    try:
        permissions = client.get("/api/v1/system/permissions", headers=headers).json()
        inventory_read = next(
            permission for permission in permissions if permission["code"] == "inventory:read"
        )
        role_resp = client.post(
            "/api/v1/system/roles",
            headers=headers,
            json={
                "code": f"test_{suffix}",
                "name": "测试只读角色",
                "description": "系统管理测试",
                "permission_ids": [inventory_read["id"]],
            },
        )
        assert role_resp.status_code == 200, role_resp.text
        role = role_resp.json()
        role_id = role["id"]
        assert role["is_builtin"] is False
        assert [permission["code"] for permission in role["permissions"]] == ["inventory:read"]

        user_resp = client.post(
            "/api/v1/system/users",
            headers=headers,
            json={
                "username": f"sys_test_{suffix}",
                "display_name": "系统测试用户",
                "email": f"{suffix}@example.com",
                "password": "Test@12345",
                "role_ids": [role_id],
            },
        )
        assert user_resp.status_code == 200, user_resp.text
        user = user_resp.json()
        user_id = user["id"]
        assert user["display_name"] == "系统测试用户"
        assert [item["code"] for item in user["roles"]] == [role["code"]]

        updated = client.put(
            f"/api/v1/system/users/{user_id}",
            headers=headers,
            json={"display_name": "系统测试用户改", "is_active": False},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["is_active"] is False

        reset = client.post(
            f"/api/v1/system/users/{user_id}/reset-password",
            headers=headers,
            json={"new_password": "Reset@12345"},
        )
        assert reset.status_code == 200, reset.text

        audit = client.get(
            "/api/v1/system/audit-logs",
            headers=headers,
            params={"action": "system.user.create", "keyword": f"sys_test_{suffix}"},
        )
        assert audit.status_code == 200, audit.text
        assert audit.json()["total"] >= 1

        deleted = client.delete(f"/api/v1/system/users/{user_id}", headers=headers)
        assert deleted.status_code == 200, deleted.text
        user_id = None
        deleted_role = client.delete(f"/api/v1/system/roles/{role_id}", headers=headers)
        assert deleted_role.status_code == 200, deleted_role.text
        role_id = None
    finally:
        if user_id is not None:
            client.delete(f"/api/v1/system/users/{user_id}", headers=headers)
        if role_id is not None:
            client.delete(f"/api/v1/system/roles/{role_id}", headers=headers)


def test_system_protects_self_and_builtin_roles(client: TestClient):
    headers = _auth(client)
    me = client.get("/api/v1/auth/me", headers=headers).json()

    deactivate_self = client.put(
        f"/api/v1/system/users/{me['id']}", headers=headers, json={"is_active": False}
    )
    assert deactivate_self.status_code == 409
    assert "当前登录账号" in deactivate_self.json()["message"]

    delete_self = client.delete(f"/api/v1/system/users/{me['id']}", headers=headers)
    assert delete_self.status_code == 409
    assert "当前登录账号" in delete_self.json()["message"]

    roles = client.get("/api/v1/system/roles", headers=headers).json()
    builtin = next(role for role in roles if role["code"] == "system_admin")
    update_builtin = client.put(
        f"/api/v1/system/roles/{builtin['id']}",
        headers=headers,
        json={"name": "改名"},
    )
    assert update_builtin.status_code == 403
    assert "内置角色" in update_builtin.json()["message"]


def test_non_superuser_system_admin_cannot_reset_superuser_password(client: TestClient):
    headers = _auth(client)
    suffix = uuid4().hex[:8]
    user_id: int | None = None
    try:
        roles = client.get("/api/v1/system/roles", headers=headers).json()
        system_admin = next(role for role in roles if role["code"] == "system_admin")
        created = client.post(
            "/api/v1/system/users",
            headers=headers,
            json={
                "username": f"sys_admin_{suffix}",
                "password": "Test@12345",
                "role_ids": [system_admin["id"]],
                "is_superuser": False,
            },
        )
        assert created.status_code == 200, created.text
        user_id = created.json()["id"]
        login = client.post(
            "/api/v1/auth/login",
            json={"username": f"sys_admin_{suffix}", "password": "Test@12345"},
        )
        assert login.status_code == 200, login.text
        non_super_headers = {
            "Authorization": f"Bearer {login.json()['access_token']}"
        }
        admin_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
        denied = client.post(
            f"/api/v1/system/users/{admin_id}/reset-password",
            headers=non_super_headers,
            json={"new_password": "Hacked@12345"},
        )
        assert denied.status_code == 403
        assert "超级管理员" in denied.json()["message"]
    finally:
        if user_id is not None:
            client.delete(f"/api/v1/system/users/{user_id}", headers=headers)
