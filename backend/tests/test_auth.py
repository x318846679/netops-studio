"""认证与权限测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_login_success(client: TestClient):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "Admin@12345"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "admin"
    assert "*" in body["user"]["permissions"]


def test_login_wrong_password(client: TestClient):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert resp.status_code == 401
    assert resp.json()["code"] == "UNAUTHORIZED"


def test_me_requires_token(client: TestClient):
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401


def test_me_with_token(client: TestClient, admin_token: str):
    resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["username"] == "admin"


def test_invalid_token(client: TestClient):
    resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert resp.status_code == 401


def test_change_password_too_short(client: TestClient, admin_token: str):
    resp = client.post(
        "/api/v1/auth/change-password",
        json={"old_password": "Admin@12345", "new_password": "123"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 422
