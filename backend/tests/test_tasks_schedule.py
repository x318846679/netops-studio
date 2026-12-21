"""时间管理增强测试：工作日历、计划基线、排期冲突、日程健康度与里程碑。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi.testclient import TestClient

from app.services import calendar_service, schedule_service
from app.services.calendar_service import CalendarSpec


_seq = 0


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    global _seq
    _seq += 1
    return f"{prefix}-{_seq}"


def _create(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    payload = {"title": _unique("排期任务")}
    payload.update(overrides)
    resp = client.post("/api/v1/tasks", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------- 工作日历

def _standard() -> CalendarSpec:
    """标准工作日：周一至周五 09:00-12:00、13:00-18:00，每日 8 小时。"""
    return CalendarSpec(
        key="standard",
        label="标准工作日 5×8",
        weekdays=(0, 1, 2, 3, 4),
        time_windows=((540, 720), (780, 1080)),
        hours_per_day=8.0,
    )


def test_calendar_elapsed_working_hours_skips_non_working():
    spec = _standard()
    # 周一 09:00 到 18:00 = 8 小时（12-13 午休不计）
    start = datetime(2026, 12, 7, 9, 0)
    end = datetime(2026, 12, 7, 18, 0)
    assert calendar_service.elapsed_working_hours(spec, start, end) == 8.0

    # 夜间不计入
    night_start = datetime(2026, 12, 7, 18, 0)
    night_end = datetime(2026, 12, 7, 23, 0)
    assert calendar_service.elapsed_working_hours(spec, night_start, night_end) == 0.0

    # 周末不计入
    sat = datetime(2026, 12, 12, 9, 0)
    sun = datetime(2026, 12, 13, 18, 0)
    assert calendar_service.elapsed_working_hours(spec, sat, sun) == 0.0


def test_calendar_holiday_exception():
    spec = CalendarSpec(
        key="custom",
        label="含节假日",
        weekdays=(0, 1, 2, 3, 4),
        time_windows=((540, 1080),),
        holidays=frozenset({"2026-12-08"}),
        hours_per_day=9.0,
    )
    assert spec.is_workday(date(2026, 12, 8)) is False
    assert spec.is_workday(date(2026, 12, 9)) is True
    # 12-07（周一）与 12-09（周三）各 9 小时，12-08 为节假日不计
    hours = calendar_service.elapsed_working_hours(
        spec, datetime(2026, 12, 7, 9, 0), datetime(2026, 12, 9, 18, 0)
    )
    assert hours == 18.0


def test_calendar_oncall_is_continuous():
    spec = CalendarSpec(
        key="oncall",
        label="7×24",
        weekdays=(0, 1, 2, 3, 4, 5, 6),
        time_windows=((0, 1440),),
        hours_per_day=24.0,
    )
    # 周末与夜间都连续计时
    hours = calendar_service.elapsed_working_hours(
        spec, datetime(2026, 12, 12, 22, 0), datetime(2026, 12, 13, 6, 0)
    )
    assert hours == 8.0


def test_calendar_add_working_days_skips_weekend():
    spec = _standard()
    # 周五 + 1 工作日 → 下周一
    assert calendar_service.add_working_days(spec, date(2026, 12, 11), 1) == date(2026, 12, 14)
    # 周五 + 3 工作日 → 周三
    assert calendar_service.add_working_days(spec, date(2026, 12, 11), 3) == date(2026, 12, 16)


def test_calendar_schedule_task_conflict_preserves_dates():
    """保留缓冲策略：前置预计完成时点晚于本任务开始时点时产出冲突提示。"""
    spec = _standard()
    result = calendar_service.schedule_task(
        spec,
        start_date=date(2026, 12, 7),
        duration_days=2,
        predecessors=[(date(2026, 12, 14), "FS", 0)],
    )
    assert result.conflicts, "前置预计完成时点晚于本任务开始，应产出冲突提示"
    assert "依赖冲突" in result.conflicts[0]
    # 推演窗口被推迟，但原始计划日期未被改写（由调用方保留）
    assert result.start_date >= date(2026, 12, 14)


def test_calendar_schedule_task_no_conflict_when_order_ok():
    spec = _standard()
    # 前置 12-11（周五）完成，本任务 12-14（周一）开始：顺序正确，仅跨周末
    result = calendar_service.schedule_task(
        spec,
        start_date=date(2026, 12, 14),
        duration_days=2,
        predecessors=[(date(2026, 12, 11), "FS", 0)],
    )
    assert result.conflicts == []
    assert result.start_date == date(2026, 12, 14)
    assert result.end_date == date(2026, 12, 15)


def test_calendar_buffer_tolerates_small_delay():
    """缓冲内的轻微延期不算冲突。"""
    spec = _standard()
    # 前置预计 12-17 完成，本任务 12-16 开始：重叠 1 个工作日
    result = calendar_service.schedule_task(
        spec,
        start_date=date(2026, 12, 16),
        duration_days=2,
        predecessors=[(date(2026, 12, 17), "FS", 1)],
    )
    assert result.conflicts == [], "缓冲 1 个工作日足以覆盖 1 天顶推"


def test_calendar_buffer_exceeded_reports_conflict():
    """超出缓冲的延期应报冲突。"""
    spec = _standard()
    # 前置预计 12-18 完成，本任务 12-16 开始：重叠 2 个工作日，缓冲 1 天
    result = calendar_service.schedule_task(
        spec,
        start_date=date(2026, 12, 16),
        duration_days=2,
        predecessors=[(date(2026, 12, 18), "FS", 1)],
    )
    assert result.conflicts, "顶推量超出缓冲应报冲突"
    assert "缓冲" in result.conflicts[0]


def test_calendar_no_conflict_when_gap_is_large():
    """前置提前完成、后续任务间隔较远时不应误报冲突。"""
    spec = _standard()
    # 前置 12-11 完成，本任务 12-28 才开始：间隔 12 个工作日，属正常排队
    result = calendar_service.schedule_task(
        spec,
        start_date=date(2026, 12, 28),
        duration_days=2,
        predecessors=[(date(2026, 12, 11), "FS", 0)],
    )
    assert result.conflicts == [], "间隔远大于缓冲不应报冲突"
    assert result.start_date == date(2026, 12, 28)


# ---------------------------------------------------------------- 日历 API

def test_calendar_endpoints(client: TestClient):
    headers = _auth(client)
    resp = client.get("/api/v1/tasks/calendars", headers=headers)
    assert resp.status_code == 200
    calendars = {item["key"]: item for item in resp.json()}
    assert {"standard", "oncall", "maintenance"} <= set(calendars)
    assert calendars["standard"]["hours_per_day"] == 8.0
    assert calendars["oncall"]["weekdays"] == [0, 1, 2, 3, 4, 5, 6]

    # 调整节假日例外
    update = client.put(
        "/api/v1/tasks/calendars/standard", headers=headers,
        json={"holidays": ["2027-01-01", "2027-01-02"]},
    )
    assert update.status_code == 200
    assert update.json()["holidays"] == ["2027-01-01", "2027-01-02"]

    # 非法星期取值应被拒绝
    bad = client.put(
        "/api/v1/tasks/calendars/standard", headers=headers,
        json={"weekdays": [0, 9]},
    )
    assert bad.status_code == 409


# ---------------------------------------------------------------- 计划基线

def test_baseline_frozen_on_first_plan(client: TestClient):
    headers = _auth(client)
    task = _create(
        client, headers,
        start_date="2026-12-07", due_date="2026-12-14",
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["baseline_start_date"] == "2026-12-07"
    assert detail["baseline_due_date"] == "2026-12-14"
    assert detail["baseline_variance_days"] == 0

    # 改期后基线保持不变，只更新当前计划
    resp = client.put(
        f"/api/v1/tasks/{task['id']}", headers=headers,
        json={"due_date": "2026-12-21"},
    )
    assert resp.status_code == 200
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["due_date"] == "2026-12-21"
    assert detail["baseline_due_date"] == "2026-12-14", "改期不得覆盖基线"
    assert detail["baseline_variance_days"] == 7, "基线偏差应为 7 天"


def test_baseline_not_refrozen_on_later_change(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers, due_date="2026-12-14")
    client.put(f"/api/v1/tasks/{task['id']}", headers=headers, json={"due_date": "2026-12-20"})
    client.put(f"/api/v1/tasks/{task['id']}", headers=headers, json={"due_date": "2026-12-25"})

    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["baseline_due_date"] == "2026-12-14"
    assert detail["baseline_variance_days"] == 11


# ---------------------------------------------------------------- 排期冲突

def test_dependency_conflict_reported(client: TestClient):
    headers = _auth(client)
    # 前置 12-18 完成，本任务 12-14 开始：顶推 4 个工作日，属真实冲突
    a = _create(client, headers, start_date="2026-12-07", due_date="2026-12-18")
    b = _create(client, headers, start_date="2026-12-14", due_date="2026-12-16")

    resp = client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers,
        json={"depends_on_id": a["id"], "dep_type": "FS"},
    )
    assert resp.status_code == 200

    detail = client.get(f"/api/v1/tasks/{b['id']}", headers=headers).json()
    assert detail["schedule"]["conflicts"], "前置预计完成时点晚于本任务开始，应报冲突"
    # 计划日期未被自动改写
    assert detail["due_date"] == "2026-12-16"

    conflicts = client.get("/api/v1/tasks/schedule/conflicts", headers=headers).json()
    assert any(item["task_id"] == b["id"] for item in conflicts)


def test_dependency_no_conflict_when_well_sequenced(client: TestClient):
    """前置提前完成、后继间隔较远时不应误报冲突。"""
    headers = _auth(client)
    a = _create(client, headers, start_date="2026-12-01", due_date="2026-12-11")
    b = _create(client, headers, start_date="2026-12-28", due_date="2026-12-30")

    client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers,
        json={"depends_on_id": a["id"], "dep_type": "FS"},
    )
    detail = client.get(f"/api/v1/tasks/{b['id']}", headers=headers).json()
    assert detail["schedule"]["conflicts"] == [], "正常排队不应报冲突"


def test_dependency_buffer_accepted(client: TestClient):
    headers = _auth(client)
    # 前置预计 12-17 完成，本任务 12-16 开始：顶推 1 个工作日，缓冲 3 天可吸收
    a = _create(client, headers, start_date="2026-12-07", due_date="2026-12-17")
    b = _create(client, headers, start_date="2026-12-16", due_date="2026-12-18")

    resp = client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers,
        json={"depends_on_id": a["id"], "dep_type": "FS", "buffer_days": 3},
    )
    assert resp.status_code == 200
    assert resp.json()["dep_type"] == "FS"
    assert resp.json()["buffer_days"] == 3.0

    detail = client.get(f"/api/v1/tasks/{b['id']}", headers=headers).json()
    assert detail["schedule"]["conflicts"] == [], "缓冲 3 个工作日足以覆盖 1 天顶推"


def test_dependency_type_and_buffer_persisted(client: TestClient):
    headers = _auth(client)
    a = _create(client, headers)
    b = _create(client, headers)
    client.post(
        f"/api/v1/tasks/{b['id']}/dependencies", headers=headers,
        json={"depends_on_id": a["id"], "dep_type": "SS", "buffer_days": 2},
    )
    listed = client.get(f"/api/v1/tasks/{b['id']}/dependencies", headers=headers).json()
    assert listed[0]["dep_type"] == "SS"
    assert listed[0]["buffer_days"] == 2.0


# ---------------------------------------------------------------- 健康度

def test_health_no_plan(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers)
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["health"] == "no_plan"
    assert detail["health_label"] == "未排期"


def test_health_on_track(client: TestClient):
    headers = _auth(client)
    task = _create(
        client, headers,
        start_date="2026-12-07", due_date="2026-12-31",
        estimate_hours=8, spent_hours=0,
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["health"] in {"on_track", "at_risk"}
    assert detail["delay_days"] is not None


def test_health_late_when_projected_past_due(client: TestClient):
    """预计完成日晚于计划截止日 → 已延期。"""
    headers = _auth(client)
    today = date.today()
    task = _create(
        client, headers,
        start_date=today.isoformat(),
        due_date=(today + timedelta(days=1)).isoformat(),
        estimate_hours=80, spent_hours=0,
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["health"] == "late"
    assert detail["delay_days"] > 0


def test_health_at_risk_when_no_slack(client: TestClient):
    """预计完成日正好等于截止日、无余量 → 有风险。"""
    headers = _auth(client)
    today = date.today()
    task = _create(
        client, headers,
        start_date=today.isoformat(),
        due_date=(today + timedelta(days=7)).isoformat(),
        estimate_hours=40, spent_hours=0,
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["health"] in {"late", "at_risk"}


def test_health_at_risk_when_blocked(client: TestClient):
    """阻塞中的任务视为有风险。"""
    headers = _auth(client)
    task = _create(
        client, headers,
        start_date="2026-12-01", due_date="2026-12-31",
        estimate_hours=8, spent_hours=0,
        status="blocked",
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["health"] == "at_risk"


def test_health_ample_slack_is_on_track(client: TestClient):
    """余量充足的任务不应被判为有风险。"""
    headers = _auth(client)
    today = date.today()
    task = _create(
        client, headers,
        start_date=today.isoformat(),
        due_date=(today + timedelta(days=60)).isoformat(),
        estimate_hours=8, spent_hours=0,
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["health"] == "on_track", "余量充足不应报风险"
    assert detail["delay_days"] is not None and detail["delay_days"] < 0


def test_health_filter(client: TestClient):
    headers = _auth(client)
    _create(client, headers)
    resp = client.get("/api/v1/tasks", headers=headers, params={"health": "no_plan"})
    assert resp.status_code == 200
    assert all(item["health"] == "no_plan" for item in resp.json())


def test_schedule_health_endpoint(client: TestClient):
    headers = _auth(client)
    _create(client, headers, start_date="2026-12-07", due_date="2026-12-31", estimate_hours=16)
    resp = client.get("/api/v1/tasks/schedule/health", headers=headers)
    assert resp.status_code == 200
    assert resp.json()
    for item in resp.json():
        assert item["health"] in {"on_track", "at_risk", "late", "no_plan"}
        assert "health_label" in item


def test_schedule_load_endpoint(client: TestClient):
    headers = _auth(client)
    _create(
        client, headers,
        start_date=date.today().isoformat(),
        due_date=(date.today() + timedelta(days=3)).isoformat(),
        estimate_hours=10,
    )
    resp = client.get("/api/v1/tasks/schedule/load", headers=headers, params={"horizon_days": 7})
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 8
    assert any(row["task_count"] > 0 for row in rows)


# ---------------------------------------------------------------- 里程碑

def test_milestone_zero_duration(client: TestClient):
    headers = _auth(client)
    task = _create(
        client, headers,
        start_date="2026-12-10", due_date="2026-12-10",
        is_milestone=True, duration_days=5,
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["is_milestone"] is True
    # 里程碑忽略工期，按零工期处理
    assert detail["schedule"]["duration_days"] == 0
    assert detail["schedule"]["projected_start"] == detail["schedule"]["projected_end"]


def test_milestone_filter(client: TestClient):
    headers = _auth(client)
    milestone = _create(client, headers, is_milestone=True)
    _create(client, headers)

    resp = client.get("/api/v1/tasks", headers=headers, params={"milestone": "true"})
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.json()]
    assert milestone["id"] in ids
    assert all(item["is_milestone"] for item in resp.json())


def test_milestone_counted_in_statistics(client: TestClient):
    headers = _auth(client)
    _create(client, headers, is_milestone=True)
    stats = client.get("/api/v1/tasks/statistics", headers=headers).json()
    assert stats["milestones"] >= 1


# ---------------------------------------------------------------- 关键路径

def test_critical_path_uses_duration_not_hours(client: TestClient):
    """关键路径按工期加权：工期长的链才是关键路径，即使工时更低。"""
    headers = _auth(client)
    a = _create(client, headers, duration_days=10)
    b = _create(client, headers, duration_days=1)
    c = _create(client, headers, duration_days=2)
    client.post(f"/api/v1/tasks/{b['id']}/dependencies", headers=headers, json={"depends_on_id": a["id"]})
    client.post(f"/api/v1/tasks/{c['id']}/dependencies", headers=headers, json={"depends_on_id": b["id"]})

    path = client.get("/api/v1/tasks/critical-path", headers=headers).json()
    # 测试库共享，全局关键路径可能包含其它用例的链，此处断言本链的相对顺序
    assert path.index(c["id"]) < path.index(b["id"]) < path.index(a["id"])


def test_actual_times_recorded(client: TestClient):
    headers = _auth(client)
    task = _create(client, headers)
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["actual_start_at"] is None
    assert detail["actual_end_at"] is None

    client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"status": "in_progress"},
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["actual_start_at"] is not None

    client.patch(
        f"/api/v1/tasks/{task['id']}/progress", headers=headers,
        json={"status": "done"},
    )
    detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert detail["actual_end_at"] is not None
