"""室内平面图（简易 CAD 图纸）测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _new_plan(client: TestClient, headers: dict[str, str], name: str) -> int:
    resp = client.post(
        "/api/v1/floorplans", headers=headers,
        json={"name": name, "width": 1000, "height": 700, "grid_size": 20, "meters_per_grid": 0.5},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_floorplan_crud_and_drawing(client: TestClient):
    headers = _auth(client)
    pid = _new_plan(client, headers, "测试室内平面图")

    try:
        got = client.get(f"/api/v1/floorplans/{pid}", headers=headers)
        assert got.status_code == 200
        assert got.json()["grid_size"] == 20
        assert got.json()["elements"] == []

        elements = [
            {"id": "w1", "kind": "wall", "points": [[100, 100], [300, 100]], "stroke": "#333", "width": 3, "dim": True},
            {"id": "r1", "kind": "room", "points": [[100, 100], [300, 240]], "label": "机房", "fill": "#e6f4ff"},
            {"id": "t1", "kind": "text", "points": [[120, 60]], "text": "机柜 A"},
            {"id": "m1", "kind": "marker", "points": [[180, 160]], "label": "摄像头 01",
             "subLabel": "192.168.1.10", "icon": "terminal/terminal-camera.svg",
             "iconSize": 28, "deviceId": 1},
        ]
        saved = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": elements, "width": 1200, "height": 800},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["width"] == 1200
        assert saved.json()["elements"] == elements

        listed = client.get("/api/v1/floorplans", headers=headers)
        assert any(p["id"] == pid and len(p["elements"]) == 4 for p in listed.json())

        # 非法图形类型 / 非法坐标应拒绝
        bad = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": [{"id": "x", "kind": "unknown", "points": []}]},
        )
        assert bad.status_code == 422
        bad_point = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": [{"id": "x", "kind": "wall", "points": [["a", 1], [2, 3]]}]},
        )
        assert bad_point.status_code == 422
        bad_device = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": [{"id": "x", "kind": "marker", "points": [[1, 2]],
                                "deviceId": "abc"}]},
        )
        assert bad_device.status_code == 422
        bad_icon = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": [{"id": "x", "kind": "marker", "points": [[1, 2]],
                                "icon": "../secret.svg"}]},
        )
        assert bad_icon.status_code == 422
        # 校验失败不应破坏已保存的图纸
        assert len(client.get(f"/api/v1/floorplans/{pid}", headers=headers).json()["elements"]) == 4

        updated = client.put(
            f"/api/v1/floorplans/{pid}", headers=headers,
            json={"name": "改名后的平面图", "grid_size": 25, "meters_per_grid": 1.0, "background_opacity": 0.6},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "改名后的平面图"
        assert updated.json()["grid_size"] == 25
        assert updated.json()["meters_per_grid"] == 1.0
        assert updated.json()["background_opacity"] == 0.6
    finally:
        client.delete(f"/api/v1/floorplans/{pid}", headers=headers)


def test_floorplan_background_upload(client: TestClient):
    headers = _auth(client)
    pid = _new_plan(client, headers, "底图测试平面图")
    try:
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        uploaded = client.post(
            f"/api/v1/floorplans/{pid}/background", headers=headers,
            files={"file": ("floor.png", png, "image/png")},
        )
        assert uploaded.status_code == 200, uploaded.text
        body = uploaded.json()
        assert body["path"].startswith(f"plan_{pid}_")
        assert body["url"].endswith(body["path"])
        detail = client.get(f"/api/v1/floorplans/{pid}", headers=headers).json()
        assert detail["background_path"] == body["path"]
        image = client.get(f"/api/v1/floorplans/{pid}/background/image", headers=headers)
        assert image.status_code == 200
        assert image.content == png

        removed = client.delete(f"/api/v1/floorplans/{pid}/background", headers=headers)
        assert removed.status_code == 200
        assert client.get(f"/api/v1/floorplans/{pid}", headers=headers).json()["background_path"] is None
        assert client.get(f"/api/v1/floorplans/{pid}/background/image", headers=headers).status_code == 404

        bad = client.post(
            f"/api/v1/floorplans/{pid}/background", headers=headers,
            files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
        )
        assert bad.status_code == 409
    finally:
        client.delete(f"/api/v1/floorplans/{pid}", headers=headers)


def test_floorplan_marker_printer_association(client: TestClient):
    headers = _auth(client)
    pid = _new_plan(client, headers, "打印机关联平面图")
    try:
        elements = [{
            "id": "m1", "kind": "marker", "points": [[180, 160]],
            "label": "3F 打印机", "subLabel": "192.168.1.77",
            "printerId": 7, "icon": "terminal/terminal-pc.svg", "iconSize": 28,
        }]
        saved = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": elements},
        )
        assert saved.status_code == 200, saved.text
        stored = saved.json()["elements"][0]
        assert stored["printerId"] == 7
        assert stored.get("deviceId") is None

        bad_printer = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": [{
                "id": "x", "kind": "marker", "points": [[1, 2]], "printerId": "abc",
            }]},
        )
        assert bad_printer.status_code == 422
        both = client.put(
            f"/api/v1/floorplans/{pid}/drawing", headers=headers,
            json={"elements": [{
                "id": "x", "kind": "marker", "points": [[1, 2]],
                "deviceId": 1, "printerId": 7,
            }]},
        )
        assert both.status_code == 422
        assert len(client.get(f"/api/v1/floorplans/{pid}", headers=headers).json()["elements"]) == 1
    finally:
        client.delete(f"/api/v1/floorplans/{pid}", headers=headers)
