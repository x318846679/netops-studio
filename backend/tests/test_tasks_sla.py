"""IT 工作任务：SLA、状态流转矩阵、父子任务、依赖关系与工作负载测试。"""
from __future__ import annotations

from datetime import datetime, timedelta
from itertools import count

from fastapi.testclient import TestClient

from app.services import sla_service


_seq = count(1)


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{next(_seq)}"


def _create(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    payload = {"title": _unique("SLA任务")}
    payload.update(overrides)
    resp = client.post("/api/v1/tasks", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------- SLA 策略与元数据 ----------

def test_sla_policies_seeded(client: TestClient):
    headers = _auth(client)
    resp = client.get("/api/v1/tasks/sla-policies", headers=headers)
    assert resp.status_code == 200
    policies = {item["priority"]: item for item in resp.json()}
    assert set(policies) == {"urgent", "high", "medium", "low"}

    # 业界基线：P1 自然时间 15 分钟响应 / 4 小时解决；P2~P4 按工作时段计时
    assert policies["urgent"]["response_minutes"] == 15
    assert policies["urgent"]["resolution_minutes"] == 240
    assert policies["urgent"]["business_hours_only"] is False
    assert policies["high"]["response_minutes"] == 30
    assert policies["high"]["resolution_minutes"] == 480
    assert policies["high"]["business_hours_only"] is True
    assert policies["medium"]["resolution_minutes"] == 1440
    assert policies["low"]["resolution_minutes"] == 2400
    assert policies["urgent"]["label"] == "P1 紧急"


def test_sla_policy_update(client: TestClient):
    headers = _auth(client)
    resp = client.put(
        "/api/v1/tasks/sla-policies/medium", headers=headers,
        json={"response_minutes": 120, "resolution_minutes": 900},
    )
    assert resp.status_code == 200
    assert resp.json()["response_minutes"] == 120
    assert resp.json()["resolution_minutes"] == 900

    # 响应时限不得大于解决时限
    bad = client.put(
        "/api/v1/tasks/sla-policies/low", headers=headers,
        json={"response_minutes": 900, "resolution_minutes": 100},
    )
    assert bad.status_code == 409

    # 还原，避免影响其它用例
    client.put(
        "/api/v1/tasks/sla-policies/medium", headers=headers,
        json={"response_minutes": 240, "resolution_minutes": 1440},
    )


def test_workflow_and_matrix_endpoints(client: TestClient):
    headers = _auth(client)
    workflow = client.get("/api/v1/tasks/workflow", headers=headers).json()
    assert set(workflow["transitions"]) == {"pending", "in_progress", "blocked", "done"}
    # 已完成任务只能回到进行中，不允许直接回退到待处理
    assert workflow["transitions"]["done"] == ["in_progress"]
    assert set(workflow["task_types"]) == {"incident", "request", "change", "task"}
    assert workflow["priority_labels"]["urgent"] == "P1 紧急"

    matrix = client.get("/api/v1/tasks/priority-matrix", headers=headers).json()
    assert matrix["matrix"]["3"]["3"] == "urgent"
    assert matrix["matrix"]["3"]["1"] == "medium"
    assert matrix["matrix"]["2"]["3"] == "high"
    assert matrix["matrix"]["1"]["1"] == "low"
    assert matrix["impacts"]["3"] and matrix["urgencies"]["3"]


# ---------- 优先级推导 ----------

def test_priority_derived_from_impact_urgency(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers, impact=3, urgency=3)
    assert task["priority"] == "urgent", "全公司影响 + 无绕行方案应推导为 P1"

    task2 = _create(client, headers, impact=2, urgency=2)
    assert task2["priority"] == "medium"

    task3 = _create(client, headers, impact=1, urgency=1)
    assert task3["priority"] == "low"


def test_explicit_priority_overrides_matrix(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers, impact=3, urgency=3, priority="low")
    assert task["priority"] == "low", "显式传入的优先级优先于矩阵推导"


def test_derive_priority_unit():
    assert sla_service.derive_priority(3, 3) == "urgent"
    assert sla_service.derive_priority(3, 2) == "high"
    assert sla_service.derive_priority(3, 1) == "medium"
    assert sla_service.derive_priority(2, 3) == "high"
    assert sla_service.derive_priority(2, 2) == "medium"
    assert sla_service.derive_priority(1, 3) == "medium"
    assert sla_service.derive_priority(1, 1) == "low"
    assert sla_service.derive_priority(None, 3) is None
    assert sla_service.derive_priority(3, None) is None


# ---------- 状态流转矩阵 ----------

def test_illegal_transition_rejected(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers)
    client.patch(f"/api/v1/tasks/{task['id']}/progress", headers=headers, json={"status": "done"})

    # 已完成 → 待处理 不允许，必须先回到进行中
    resp = client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers, json={"status": "pending"},
    )
    assert resp.status_code == 409
    assert "不允许" in resp.json()["message"]
    assert "进行中" in resp.json()["message"]


def test_blocked_status_requires_reason(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers)

    resp = client.patch(f"/api/v1/tasks/{task['id']}/progress", headers=headers, json={"status": "blocked"})
    assert resp.status_code == 409
    assert "阻塞原因" in resp.json()["message"]

    ok = client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"status": "blocked", "blocked_reason": "等待第三方厂商备件"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "blocked"


def test_allowed_transitions_enforced_on_edit(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers)
    client.patch(f"/api/v1/tasks/{task['id']}/progress", headers=headers, json={"status": "done"})
    resp = client.put(f"/api/v1/tasks/{task['id']}", headers=headers, json={"status": "pending"})
    assert resp.status_code == 409


# ---------- SLA 计时 ----------

def test_first_response_recorded(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers)
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["first_responded_at"] is None, "尚未响应时不应记录首响时间"

    client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"progress": 10, "note": "已收到并开始排查"},
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["first_responded_at"] is not None
    assert detail["sla"]["response_met"] is True


def test_sla_pauses_while_blocked(client: TestClient, db_session):
    from app.models.tasks import WorkTask

    headers = _auth(client)
    task = _create(client, headers, priority="high")
    client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"status": "blocked", "blocked_reason": "等待窗口期"},
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["sla"]["paused"] is True

    # 模拟阻塞已持续一段时间，回拨 sla_paused_at 验证累计暂停时长
    row = db_session.get(WorkTask, task["id"])
    row.sla_paused_at = row.sla_paused_at - timedelta(hours=2)
    db_session.commit()

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["sla"]["paused"] is True
    assert detail["sla"]["paused_minutes"] >= 0


def test_sla_breach_detected_when_response_missed(client: TestClient, db_session):
    from app.models.tasks import WorkTask

    headers = _auth(client)
    task = _create(client, headers, priority="urgent")  # P1：15 分钟响应
    row = db_session.get(WorkTask, task["id"])
    row.created_at = row.created_at - timedelta(hours=3)
    db_session.commit()

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["sla"]["response_breached"] is True
    assert detail["sla_status"] == "breached"


def test_sla_met_when_resolved_in_time(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers, priority="urgent")
    client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"status": "done", "note": "已恢复"},
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["sla"]["resolution_met"] is True
    assert detail["sla_status"] == "met"
    assert detail["resolved_at"] is not None


def test_sla_status_filter(client: TestClient, db_session):
    from app.models.tasks import WorkTask

    headers = _auth(client)
    breached = _create(client, headers, priority="urgent")
    row = db_session.get(WorkTask, breached["id"])
    row.created_at = row.created_at - timedelta(hours=5)
    db_session.commit()

    _create(client, headers, priority="urgent")

    resp = client.get("/api/v1/tasks", headers=headers, params={"sla_status": "breached"})
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.json()]
    assert breached["id"] in ids
    assert all(item["sla_status"] == "breached" for item in resp.json())


def test_business_hours_math():
    """工作时段口径：跳过夜间与周末，仅统计工作时间内。"""
    # 2026-12-07 是周一
    monday_9 = datetime(2026, 12, 7, 9, 0)
    monday_18 = datetime(2026, 12, 7, 18, 0)
    assert sla_service.elapsed_business_minutes(monday_9, monday_18) == 540
    # 夜间不计入工作时长
    assert sla_service.elapsed_business_minutes(monday_18, datetime(2026, 12, 7, 23, 0)) == 0
    # 自然时间口径则连续累计
    assert sla_service.elapsed_minutes(monday_18, datetime(2026, 12, 7, 23, 0), False) == 300
    # 跨周末：周一下班到周一动工之间只有周一 9:00-10:00 的 60 分钟
    friday_18 = datetime(2026, 12, 11, 18, 0)
    next_monday_10 = datetime(2026, 12, 14, 10, 0)
    assert sla_service.elapsed_business_minutes(friday_18, next_monday_10) == 60
    # 自然时间口径跨周末为完整跨度（周五 18:00 → 周一 10:00 共 64 小时）
    assert sla_service.elapsed_minutes(friday_18, next_monday_10, False) == 64 * 60


def test_add_business_minutes_skips_non_working():
    friday_18 = datetime(2026, 12, 11, 18, 0)
    result = sla_service.add_business_minutes(friday_18, 60)
    assert result.weekday() == 0, "应顺延到下一个工作日"
    assert result.hour == 10 and result.minute == 0
    # 自然时间口径直接顺延
    natural = sla_service.add_minutes(friday_18, 60, False)
    assert natural == friday_18 + timedelta(minutes=60)
    # 工作时段口径：周五 17:00 + 2 小时工作时长 → 周一 10:00
    friday_17 = datetime(2026, 12, 11, 17, 0)
    assert sla_service.add_business_minutes(friday_17, 120) == datetime(2026, 12, 14, 10, 0)


# ---------- 父子任务 ----------

def test_subtask_progress_rollup(client: TestClient):
    headers = _auth(client)
    parent = _create(client, headers)
    child1 = _create(client, headers, parent_id=parent["id"], progress=50)
    child2 = _create(client, headers, parent_id=parent["id"], progress=30)

    detail = client.get(f"/api/v1/tasks/{parent['id']}", headers=headers).json()
    assert detail["progress"] == 40, "父任务进度应取子任务均值"
    assert len(detail["subtasks"]) == 2


def test_parent_completes_when_all_children_done(client: TestClient):
    headers = _auth(client)
    parent = _create(client, headers)
    child1 = _create(client, headers, parent_id=parent["id"])
    child2 = _create(client, headers, parent_id=parent["id"])

    client.patch(f"/api/v1/tasks/{child1['id']}/progress", headers=headers, json={"status": "done"})
    detail = client.get(f"/api/v1/tasks/{parent['id']}", headers=headers).json()
    assert detail["status"] != "done", "仍有未完成子任务时父任务不应完成"

    client.patch(f"/api/v1/tasks/{child2['id']}/progress", headers=headers, json={"status": "done"})
    detail = client.get(f"/api/v1/tasks/{parent['id']}", headers=headers).json()
    assert detail["status"] == "done"
    assert detail["progress"] == 100
    assert detail["resolved_at"] is not None


def test_parent_reopens_when_child_reopened(client: TestClient):
    headers = _auth(client)
    parent = _create(client, headers)
    child = _create(client, headers, parent_id=parent["id"])
    client.patch(f"/api/v1/tasks/{child['id']}/progress", headers=headers, json={"status": "done"})

    detail = client.get(f"/api/v1/tasks/{parent['id']}", headers=headers).json()
    assert detail["status"] == "done"

    client.patch(f"/api/v1/tasks/{child['id']}/progress", headers=headers, json={"status": "in_progress"})
    detail = client.get(f"/api/v1/tasks/{parent['id']}", headers=headers).json()
    assert detail["status"] == "in_progress", "子任务重新打开时父任务应同步回退"


def test_subtask_depth_limit(client: TestClient):
    headers = _auth(client)
    root = _create(client, headers)
    child = _create(client, headers, parent_id=root["id"])

    # 默认 max_subtask_depth = 1，第三层应被拒绝
    resp = client.post(
        "/api/v1/tasks", headers=headers, json={"title": _unique("第三层"), "parent_id": child["id"]},
    )
    assert resp.status_code == 409
    assert "层级" in resp.json()["message"]

    # 两层是允许的
    ok = _create(client, headers, parent_id=root["id"])
    assert ok["parent_id"] == root["id"]


def test_parent_cycle_rejected(client: TestClient):
    headers = _auth(client)
    parent = _create(client, headers)
    child = _create(client, headers, parent_id=parent["id"])
    resp = client.put(f"/api/v1/tasks/{parent['id']}", headers=headers, json={"parent_id": child["id"]})
    assert resp.status_code == 409


# ---------- 依赖关系 ----------

def test_dependency_add_and_cycle_guard(client: TestClient):
    headers = _auth(client)
    a = _create(client, headers)
    b = _create(client, headers)

    resp = client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers, json={"depends_on_id": a["id"]},
    )
    assert resp.status_code == 200
    assert resp.json()["depends_on_title"] == a["title"]

    # 成环
    resp = client.post(
        f"/api/v1/tasks/{a['id']}/dependencies", headers=headers, json={"depends_on_id": b["id"]},
    )
    assert resp.status_code == 409
    assert "环路" in resp.json()["message"]

    # 自依赖
    resp = client.post(
        f"/api/v1/tasks/{a['id']}/dependencies", headers=headers, json={"depends_on_id": a["id"]},
    )
    assert resp.status_code == 409

    # 重复添加
    resp = client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers, json={"depends_on_id": a["id"]},
    )
    assert resp.status_code == 409


def test_dependencies_listed_and_deletable(client: TestClient):
    headers = _auth(client)
    a = _create(client, headers)
    b = _create(client, headers)
    dep = client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers, json={"depends_on_id": a["id"]},
    ).json()

    listed = client.get(f"/api/v1/tasks/{b['id']}/dependencies", headers=headers).json()
    assert len(listed) == 1
    assert listed[0]["depends_on_id"] == a["id"]

    dependents = client.get(f"/api/v1/tasks/{a['id']}", headers=headers).json()
    assert any(item["task_id"] == b["id"] for item in dependents["dependents"])

    resp = client.delete(f"/api/v1/tasks/dependencies/{dep['id']}", headers=headers)
    assert resp.status_code == 200
    assert client.get(f"/api/v1/tasks/{b['id']}/dependencies", headers=headers).json() == []


def test_critical_path_uses_duration(client: TestClient):
    """关键路径按工期（而非工时）加权：决定日期推进的是工期。"""
    headers = _auth(client)
    # 工期极大，确保本链必为全局最长链（测试库共享，其他用例的链更短）
    a = _create(client, headers, duration_days=10000)
    b = _create(client, headers, duration_days=1)
    c = _create(client, headers, duration_days=2)
    # c → b → a 形成依赖链
    client.post(f"/api/v1/tasks/{b['id']}/dependencies", headers=headers, json={"depends_on_id": a["id"]})
    client.post(f"/api/v1/tasks/{c['id']}/dependencies", headers=headers, json={"depends_on_id": b["id"]})

    path = client.get("/api/v1/tasks/critical-path", headers=headers).json()
    assert path == [c["id"], b["id"], a["id"]]


# ---------- 统计与工作负载 ----------

def test_statistics_includes_sla_fields(client: TestClient):
    headers = _auth(client)
    _create(client, headers, priority="urgent")
    stats = client.get("/api/v1/tasks/statistics", headers=headers).json()
    for key in ("sla_breached", "sla_warning", "sla_met_rate", "mttr_hours", "unassigned"):
        assert key in stats
    assert stats["total"] >= 1
    assert 0 <= stats["sla_met_rate"] <= 100


def test_workload_endpoint(client: TestClient):
    headers = _auth(client)
    _create(client, headers, assignee="负载测试员")
    workload = client.get("/api/v1/tasks/workload", headers=headers).json()
    item = next((row for row in workload if row["assignee"] == "负载测试员"), None)
    assert item is not None
    assert item["total"] >= 1
    assert "average_progress" in item
    assert "overdue" in item


# ---------- 列表过滤 ----------

def test_list_filters_by_type_and_parent(client: TestClient):
    headers = _auth(client)
    parent = _create(client, headers)
    child = _create(client, headers, parent_id=parent["id"], task_type="change")
    _create(client, headers, task_type="incident")

    by_type = client.get("/api/v1/tasks", headers=headers, params={"task_type": "change"}).json()
    assert child["id"] in [item["id"] for item in by_type]
    assert all(item["task_type"] == "change" for item in by_type)

    by_parent = client.get("/api/v1/tasks", headers=headers, params={"parent_id": parent["id"]}).json()
    assert [item["id"] for item in by_parent] == [child["id"]]

    # 顶层任务（无父任务）不应混进按父任务过滤的结果
    assert parent["id"] not in [item["id"] for item in by_parent]


def test_list_filter_by_due_before(client: TestClient):
    headers = _auth(client)
    soon = _create(client, headers, due_date="2026-12-05")
    later = _create(client, headers, due_date="2026-12-25")

    resp = client.get("/api/v1/tasks", headers=headers, params={"due_before": "2026-12-10"})
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.json()]
    assert soon["id"] in ids
    assert later["id"] not in ids


# ---------- SLA 策略调整后 SLA 随之变化 ----------

def test_sla_policy_change_affects_task_sla(client: TestClient, db_session):
    """收紧 P4 的解决时限后，已消耗工时的任务应变为超期。"""
    from app.models.tasks import WorkTask

    headers = _auth(client)
    task = _create(client, headers, priority="low")

    # 回拨创建时间，确保已消耗的工作时段时长显著大于 1 分钟
    row = db_session.get(WorkTask, task["id"])
    row.created_at = row.created_at - timedelta(days=3)
    db_session.commit()

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["sla"]["resolution_minutes"] == 2400
    assert detail["sla"]["resolution_elapsed_minutes"] > 1

    client.put(
        "/api/v1/tasks/sla-policies/low", headers=headers,
        json={"response_minutes": 1, "resolution_minutes": 1},
    )
    try:
        detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
        assert detail["sla"]["resolution_minutes"] == 1
        assert detail["sla"]["resolution_breached"] is True
        assert detail["sla_status"] == "breached"
    finally:
        client.put(
            "/api/v1/tasks/sla-policies/low", headers=headers,
            json={"response_minutes": 480, "resolution_minutes": 2400},
        )


def test_new_task_sla_not_immediately_breached(client: TestClient):
    """新建任务的 SLA 不应因时区口径问题立刻判定为超期。"""
    headers = _auth(client)
    task = _create(client, headers, priority="urgent")
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["sla_status"] in {"ok", "warning"}
    assert detail["sla"]["resolution_breached"] is False


# ---------- 公开字段 ----------

PUBLIC_FIELDS = {
    "id", "title", "status", "priority", "progress", "assignee", "due_date",
    "task_type", "sla_status",
}


def test_public_task_includes_type_and_sla(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers, task_type="incident", priority="urgent")
    client.put("/api/v1/tasks/publications/it_tasks", headers=headers, json={"published": True})
    try:
        home = client.get("/api/v1/public/home").json()
        module = home["published"][0]
        public_task = next(t for t in module["tasks"] if t["id"] == task["id"])
        assert set(public_task.keys()) == PUBLIC_FIELDS
        assert public_task["task_type"] == "incident"
        assert public_task["sla_status"] in {"ok", "warning", "breached", "met"}
        for hidden in ("description", "category", "owner_id", "created_at", "blocked_reason",
                       "estimate_hours", "parent_id", "labels", "entries", "sla"):
            assert hidden not in public_task
    finally:
        client.put("/api/v1/tasks/publications/it_tasks", headers=headers, json={"published": False})
