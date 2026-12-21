"""IT 工作任务进度管理测试：任务 CRUD、进度推进、统计与模块公开发布。"""
from __future__ import annotations

from itertools import count

from fastapi.testclient import TestClient


_seq = count(1)

#: 公开视图允许暴露的字段，缺一不可、多一项即为信息泄露
PUBLIC_TASK_FIELDS = {
    "id",
    "title",
    "status",
    "priority",
    "progress",
    "assignee",
    "due_date",
    "task_type",
    "sla_status",
}


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{next(_seq)}"


def _create_task(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    payload = {
        "title": _unique("测试任务"),
        "description": "内部描述，不应出现在公开页面",
        "status": "pending",
        "priority": "medium",
        "progress": 0,
        "assignee": "张三",
        "category": "运维",
    }
    payload.update(overrides)
    resp = client.post("/api/v1/tasks", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------- 任务 CRUD ----------

def test_task_crud(client: TestClient):
    headers = _auth(client)
    task = _create_task(client, headers, title=_unique("CRUD任务"))

    assert task["id"] > 0
    assert task["title"].startswith("CRUD任务")
    assert task["status"] == "pending"
    assert task["progress"] == 0
    assert task["owner_id"] is not None

    # 列表可查到
    listed = client.get("/api/v1/tasks", headers=headers, params={"keyword": task["title"]})
    assert listed.status_code == 200
    assert any(t["id"] == task["id"] for t in listed.json())

    # 详情含进度记录
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["entries"], "创建任务后应自动写入一条进度记录"

    # 编辑
    updated = client.put(
        f"/api/v1/tasks/{task['id']}", headers=headers,
        json={"title": "改名后的任务", "priority": "urgent", "assignee": "李四"},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "改名后的任务"
    assert updated.json()["priority"] == "urgent"
    assert updated.json()["assignee"] == "李四"

    # 删除
    deleted = client.delete(f"/api/v1/tasks/{task['id']}", headers=headers)
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/tasks/{task['id']}", headers=headers).status_code == 404


def test_task_description_keeps_multiple_paragraphs(client: TestClient):
    headers = _auth(client)
    description = "第一段：背景说明\n\n第二段：处理方案\n保留段内换行\n\n第三段：验收标准"
    task = _create_task(client, headers, description=description)

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["description"] == description

    updated_description = "新第一段\n\n新第二段"
    updated = client.put(
        f"/api/v1/tasks/{task['id']}", headers=headers,
        json={"description": updated_description},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["description"] == updated_description


def test_task_validation(client: TestClient):
    headers = _auth(client)

    empty_title = client.post("/api/v1/tasks", headers=headers, json={"title": ""})
    assert empty_title.status_code == 422

    bad_status = client.post(
        "/api/v1/tasks", headers=headers, json={"title": "非法状态", "status": "unknown"},
    )
    assert bad_status.status_code == 422

    bad_progress = client.post(
        "/api/v1/tasks", headers=headers, json={"title": "非法进度", "progress": 150},
    )
    assert bad_progress.status_code == 422

    missing = client.get("/api/v1/tasks/999999", headers=headers)
    assert missing.status_code == 404


def test_task_filters(client: TestClient):
    headers = _auth(client)
    marker = _unique("筛选标记")
    task = _create_task(
        client, headers, title=marker, status="blocked", priority="high", assignee="王五",
    )

    by_status = client.get("/api/v1/tasks", headers=headers, params={"status": "blocked"}).json()
    assert any(t["id"] == task["id"] for t in by_status)

    by_priority = client.get("/api/v1/tasks", headers=headers, params={"priority": "high"}).json()
    assert any(t["id"] == task["id"] for t in by_priority)

    by_assignee = client.get("/api/v1/tasks", headers=headers, params={"assignee": "王五"}).json()
    assert any(t["id"] == task["id"] for t in by_assignee)

    by_keyword = client.get("/api/v1/tasks", headers=headers, params={"keyword": marker}).json()
    assert [t["id"] for t in by_keyword] == [task["id"]]


# ---------- 进度推进 ----------

def test_progress_records_entries(client: TestClient):
    headers = _auth(client)
    task = _create_task(client, headers, progress=20)

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert len(detail["entries"]) == 1
    assert detail["entries"][0]["note"] == "任务创建"

    patched = client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"progress": 60, "status": "in_progress", "note": "已完成设备备份"},
    )
    assert patched.status_code == 200
    assert patched.json()["progress"] == 60
    assert patched.json()["status"] == "in_progress"

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert len(detail["entries"]) == 2
    latest = detail["entries"][-1]
    assert latest["progress"] == 60
    assert latest["status"] == "in_progress"
    assert latest["note"] == "已完成设备备份"
    assert latest["operator"], "推进进度应记录操作人"


def test_done_status_auto_completes_progress(client: TestClient):
    headers = _auth(client)
    task = _create_task(client, headers, progress=30)

    patched = client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers, json={"status": "done"},
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "done"
    assert patched.json()["progress"] == 100, "标记完成时应自动补齐进度为 100"


def test_progress_rejects_out_of_range(client: TestClient):
    headers = _auth(client)
    task = _create_task(client, headers)
    resp = client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers, json={"progress": 200},
    )
    assert resp.status_code == 422


# ---------- 统计 ----------

def test_statistics(client: TestClient):
    headers = _auth(client)
    before = client.get("/api/v1/tasks/statistics", headers=headers).json()

    created = _create_task(client, headers, progress=50)
    client.patch(
        f"/api/v1/tasks/{created['id']}/progress", headers=headers, json={"status": "done"},
    )

    after = client.get("/api/v1/tasks/statistics", headers=headers).json()
    assert after["total"] == before["total"] + 1
    assert after["done"] == before["done"] + 1
    assert 0 <= after["completion_rate"] <= 100
    assert 0 <= after["average_progress"] <= 100


# ---------- 模块公开发布与公开首页 ----------

def test_publication_toggle_controls_public_home(client: TestClient):
    headers = _auth(client)

    # 未发布时公开首页不含该模块
    resp = client.put(
        "/api/v1/tasks/publications/it_tasks", headers=headers, json={"published": False},
    )
    assert resp.status_code == 200
    assert resp.json()["published"] is False

    home = client.get("/api/v1/public/home")
    assert home.status_code == 200, "公开首页应免登录可访问"
    assert home.json()["published"] == []

    # 发布后公开首页出现该模块
    published = client.put(
        "/api/v1/tasks/publications/it_tasks", headers=headers,
        json={"published": True, "title": "IT 工作任务进度"},
    )
    assert published.status_code == 200
    assert published.json()["published"] is True
    assert published.json()["title"] == "IT 工作任务进度"

    home = client.get("/api/v1/public/home")
    assert home.status_code == 200
    modules = home.json()["published"]
    assert len(modules) == 1
    assert modules[0]["module_key"] == "it_tasks"
    assert modules[0]["title"] == "IT 工作任务进度"

    # 关闭发布后重新隐藏
    client.put("/api/v1/tasks/publications/it_tasks", headers=headers, json={"published": False})
    assert client.get("/api/v1/public/home").json()["published"] == []


def test_public_home_hides_internal_fields(client: TestClient):
    headers = _auth(client)
    marker = _unique("公开脱敏任务")
    task = _create_task(
        client, headers, title=marker, description="机密内部备注", category="内部分类",
        assignee="赵六",
    )
    client.put("/api/v1/tasks/publications/it_tasks", headers=headers, json={"published": True})
    try:
        home = client.get("/api/v1/public/home").json()
        module = home["published"][0]
        public_task = next(t for t in module["tasks"] if t["id"] == task["id"])

        assert set(public_task.keys()) == PUBLIC_TASK_FIELDS
        for hidden in ("description", "category", "owner_id", "created_at", "updated_at", "entries"):
            assert hidden not in public_task, f"公开视图不应包含 {hidden}"

        assert public_task["title"] == marker
        assert public_task["assignee"] == "赵六"

        # 原始响应体中也不应出现内部信息
        raw = client.get("/api/v1/public/home").text
        assert "机密内部备注" not in raw
        assert "内部分类" not in raw
    finally:
        client.put("/api/v1/tasks/publications/it_tasks", headers=headers, json={"published": False})


def test_public_home_requires_no_auth(client: TestClient):
    # 无 Authorization 头也应返回 200
    resp = client.get("/api/v1/public/home")
    assert resp.status_code == 200
    assert "app_name" in resp.json()


def test_tasks_api_requires_auth(client: TestClient):
    assert client.get("/api/v1/tasks").status_code == 401
    assert client.post("/api/v1/tasks", json={"title": "未授权"}).status_code == 401


# ---------- AI 辅助 ----------

def test_ai_draft_task_falls_back_to_rule(client: TestClient):
    headers = _auth(client)
    resp = client.post(
        "/api/v1/tasks/ai/draft",
        headers=headers,
        json={"text": "核心交换机故障，影响业务，需要紧急处理"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "rule"
    assert data["task_type"] == "incident"
    assert data["priority"] == "urgent"
    assert "核心交换机" in data["title"]


def test_ai_draft_task_uses_model_when_enabled(client: TestClient, monkeypatch):
    import json

    from app.services import ai_service

    headers = _auth(client)
    config = {
        "enabled": True,
        "base_url": "https://llm.example.com/v1",
        "model": "test-model",
        "temperature": 0.2,
        "max_tokens": 1200,
        "timeout_seconds": 60,
    }
    monkeypatch.setattr(ai_service, "get_effective_config", lambda: dict(config))
    monkeypatch.setattr(ai_service, "get_api_key", lambda _config: "sk-test")
    monkeypatch.setattr(
        ai_service, "call_model",
        lambda _config, _api_key, _messages: (
            json.dumps({
                "title": "核心交换机固件升级",
                "description": "升级核心交换机固件并验证业务",
                "task_type": "change",
                "priority": "high",
                "impact": 2,
                "urgency": 2,
                "estimate_hours": 6,
                "duration_days": 1,
                "labels": ["网络"],
                "category": "变更管理",
                "confidence": 0.92,
                "explanation": "识别为变更任务",
            }),
            None,
        ),
    )

    resp = client.post(
        "/api/v1/tasks/ai/draft",
        headers=headers,
        json={"text": "核心交换机固件升级，影响业务"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "ai"
    assert data["title"] == "核心交换机固件升级"
    assert data["task_type"] == "change"
    assert data["priority"] == "high"
    assert data["estimate_hours"] == 6
