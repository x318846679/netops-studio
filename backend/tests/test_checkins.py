"""周期任务打卡测试：周期计算、打卡/取消、未打卡标红与日历边界。"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_daily_periodic_task_checkin_and_missed_calendar(client: TestClient):
    headers = _auth(client)
    today = date.today()
    start = today - timedelta(days=3)
    end = today + timedelta(days=2)
    created = client.post(
        "/api/v1/checkins/tasks", headers=headers,
        json={
            "name": "每日机房巡检",
            "description": "检查温湿度与告警",
            "frequency": "daily",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    task = created.json()
    task_id = task["id"]
    assert task["frequency"] == "daily"
    assert task["due_today"] is True
    assert task["checked_today"] is False

    try:
        params = {
            "task_id": task_id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        }
        response = client.get("/api/v1/checkins/calendar", headers=headers, params=params)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["today"] == today.isoformat()
        assert len(data["days"]) == 6
        days = {item["date"]: item for item in data["days"]}

        # 过去 4 天（含今天）应打卡但未打卡 -> 标红 missed=True
        for offset in range(-3, 1):
            cell = days[(today + timedelta(days=offset)).isoformat()]
            assert cell["expected"] is True
            assert cell["missed"] is True
            assert cell["future"] is False
            assert cell["checked_count"] == 0
        # 未来 2 天属于计划内但尚未逾期 -> 不应标红
        for offset in (1, 2):
            cell = days[(today + timedelta(days=offset)).isoformat()]
            assert cell["expected"] is True
            assert cell["missed"] is False
            assert cell["future"] is True

        checked = client.post(
            f"/api/v1/checkins/tasks/{task_id}/checkin", headers=headers, json={},
        )
        assert checked.status_code == 200, checked.text
        assert checked.json()["checkin_date"] == today.isoformat()

        tasks = client.get("/api/v1/checkins/tasks", headers=headers).json()
        row = next(item for item in tasks if item["id"] == task_id)
        assert row["checked_today"] is True
        assert row["due_today"] is True

        today_cell = client.get(
            "/api/v1/checkins/calendar", headers=headers,
            params={"task_id": task_id, "start_date": today.isoformat(), "end_date": today.isoformat()},
        ).json()["days"][0]
        assert today_cell["missed"] is False
        assert today_cell["checked_count"] == 1
        assert today_cell["checked_task_ids"] == [task_id]

        # 非计划日期不能打卡
        outside = (today - timedelta(days=10)).isoformat()
        bad = client.post(
            f"/api/v1/checkins/tasks/{task_id}/checkin", headers=headers,
            json={"checkin_date": outside},
        )
        assert bad.status_code == 409

        cancelled = client.delete(
            f"/api/v1/checkins/tasks/{task_id}/checkin", headers=headers,
            params={"date": today.isoformat()},
        )
        assert cancelled.status_code == 200, cancelled.text
        after_cancel = client.get(
            "/api/v1/checkins/calendar", headers=headers,
            params={"task_id": task_id, "start_date": today.isoformat(), "end_date": today.isoformat()},
        ).json()["days"][0]
        assert after_cancel["missed"] is True
    finally:
        client.delete(f"/api/v1/checkins/tasks/{task_id}", headers=headers)


def test_weekly_periodic_task_validation_and_due_days(client: TestClient):
    headers = _auth(client)
    today = date.today()

    invalid_weekly = client.post(
        "/api/v1/checkins/tasks", headers=headers,
        json={"name": "缺少星期", "frequency": "weekly", "weekdays": []},
    )
    assert invalid_weekly.status_code == 422
    invalid_monthly = client.post(
        "/api/v1/checkins/tasks", headers=headers,
        json={"name": "缺少日期", "frequency": "monthly"},
    )
    assert invalid_monthly.status_code == 422

    other_weekday = (today.isoweekday() % 7) + 1  # 与今天不同的星期
    created = client.post(
        "/api/v1/checkins/tasks", headers=headers,
        json={
            "name": "每周备份检查",
            "frequency": "weekly",
            "weekdays": [other_weekday],
            "start_date": (today - timedelta(days=30)).isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["id"]
    try:
        today_cell = client.get(
            "/api/v1/checkins/calendar", headers=headers,
            params={"task_id": task_id, "start_date": today.isoformat(), "end_date": today.isoformat()},
        ).json()["days"][0]
        assert today_cell["expected"] is False
        assert today_cell["missed"] is False

        bad = client.post(
            f"/api/v1/checkins/tasks/{task_id}/checkin", headers=headers, json={},
        )
        assert bad.status_code == 409

        due_day = today
        while due_day.isoweekday() != other_weekday:
            due_day -= timedelta(days=1)
        ok = client.post(
            f"/api/v1/checkins/tasks/{task_id}/checkin", headers=headers,
            json={"checkin_date": due_day.isoformat()},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["checkin_date"] == due_day.isoformat()
    finally:
        client.delete(f"/api/v1/checkins/tasks/{task_id}", headers=headers)


def test_monthly_and_range_schedule_rules():
    from app.models.checkins import PeriodicTask
    from app.services.checkin_service import is_due_on

    monthly = PeriodicTask(frequency="monthly", month_day=31, start_date=date(2026, 1, 1))
    assert is_due_on(monthly, date(2026, 1, 31)) is True
    assert is_due_on(monthly, date(2026, 2, 28)) is True  # 非闰年 2 月按月末
    assert is_due_on(monthly, date(2026, 2, 27)) is False
    assert is_due_on(monthly, date(2026, 4, 30)) is True

    bounded = PeriodicTask(
        frequency="daily", start_date=date(2026, 1, 10), end_date=date(2026, 1, 12)
    )
    assert is_due_on(bounded, date(2026, 1, 9)) is False
    assert is_due_on(bounded, date(2026, 1, 10)) is True
    assert is_due_on(bounded, date(2026, 1, 12)) is True
    assert is_due_on(bounded, date(2026, 1, 13)) is False


def test_calendar_aggregates_all_tasks(client: TestClient):
    headers = _auth(client)
    today = date.today()
    ids: list[int] = []
    try:
        for name, frequency in (("每日任务A", "daily"), ("每日任务B", "daily")):
            resp = client.post(
                "/api/v1/checkins/tasks", headers=headers,
                json={"name": name, "frequency": frequency, "start_date": today.isoformat()},
            )
            assert resp.status_code == 200, resp.text
            ids.append(resp.json()["id"])
        client.post(f"/api/v1/checkins/tasks/{ids[0]}/checkin", headers=headers, json={})
        calendar = client.get(
            "/api/v1/checkins/calendar", headers=headers,
            params={"start_date": today.isoformat(), "end_date": today.isoformat()},
        )
        assert calendar.status_code == 200, calendar.text
        cell = calendar.json()["days"][0]
        assert cell["expected_count"] >= 2
        assert cell["checked_count"] >= 1
        # 多任务中仍有未打卡任务 -> 当日标红
        assert cell["missed"] is True
    finally:
        for task_id in ids:
            client.delete(f"/api/v1/checkins/tasks/{task_id}", headers=headers)
