"""IT 工单测试：CRUD、时间冲突、批量派单与复杂度分析。"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from itertools import count
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient

from app.models.auth import User
from app.models.tickets import ItTicket
from app.security.passwords import hash_password
from app.services import ai_service

_seq = count(1)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{next(_seq)}"


def _window(days: int = 1, hour: int = 9, duration_hours: int = 2) -> tuple[str, str]:
    start = datetime.now(timezone.utc).replace(
        hour=hour, minute=0, second=0, microsecond=0
    ) + timedelta(days=days)
    return start.isoformat(), (start + timedelta(hours=duration_hours)).isoformat()


def _create_ticket(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    start, end = _window()
    payload = {
        "title": _unique("测试工单"),
        "description": "网络切换窗口，需要现场配合。",
        "requester": "测试用户",
        "urgency": "medium",
        "start_at": start,
        "end_at": end,
        "estimated_minutes": 60,
    }
    payload.update(overrides)
    resp = client.post("/api/v1/tickets", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _csv_bytes(*rows: str) -> bytes:
    return ("\ufeff" + "\n".join(rows)).encode("utf-8")


def _xlsx_bytes(rows: list[list[str]]) -> bytes:
    """生成最小 xlsx，覆盖企微导出表常见的 inlineStr 单元格。"""
    def column(index: int) -> str:
        text = ""
        index += 1
        while index:
            index, remainder = divmod(index - 1, 26)
            text = chr(65 + remainder) + text
        return text

    sheet_rows = []
    for row_index, row in enumerate(rows, start=1):
        cells = []
        for column_index, value in enumerate(row):
            ref = f"{column(column_index)}{row_index}"
            cells.append(
                f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'
            )
        sheet_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>',
        )
    return buffer.getvalue()


def _reset_wecom_config() -> None:
    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.models.tickets import WecomIntegrationSetting

    with SessionLocal() as db:
        for row in db.scalars(select(WecomIntegrationSetting)):
            db.delete(row)
        db.commit()


def _make_user(db_session, prefix: str) -> User:
    user = User(
        username=_unique(prefix),
        display_name=f"{prefix}显示名",
        password_hash=hash_password("Test@12345"),
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


# ---------------------------------------------------------------- CRUD

def test_ticket_crud_and_validation(client: TestClient, admin_token: str):
    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    assert re.match(r"^TK-\d{4}$", ticket["code"])
    assert ticket["status"] == "pending"
    assert ticket["assigned_to_id"] is None
    assert ticket["created_by_name"]

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["id"] == ticket["id"]

    listed = client.get(
        "/api/v1/tickets", headers=headers, params={"status": "pending", "urgency": "medium"}
    )
    assert listed.status_code == 200
    assert any(item["id"] == ticket["id"] for item in listed.json())

    updated = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        headers=headers,
        json={"title": "改名后的工单", "urgency": "high", "status": "in_progress"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "改名后的工单"
    assert updated.json()["urgency"] == "high"

    completed = client.post(
        f"/api/v1/tickets/{ticket['id']}/complete", headers=headers, json={"actual_minutes": 45}
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "done"
    assert completed.json()["actual_minutes"] == 45
    assert completed.json()["completed_at"]

    deleted = client.delete(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers).status_code == 404

    start, _ = _window(days=6)
    invalid_window = client.post(
        "/api/v1/tickets", headers=headers,
        json={
            "title": "非法时间", "urgency": "low",
            "start_at": start, "end_at": start,
        },
    )
    assert invalid_window.status_code == 422

    start, end = _window(days=7)
    invalid_estimate = client.post(
        "/api/v1/tickets", headers=headers,
        json={
            "title": "非法工时", "urgency": "low",
            "start_at": start, "end_at": end, "estimated_minutes": 0,
        },
    )
    assert invalid_estimate.status_code == 422


# ---------------------------------------------------------------- 冲突检测

def test_conflict_detection_respects_assignee_and_merge_group(
    client: TestClient, admin_token: str, db_session
):
    headers = _auth(admin_token)
    user_a = _make_user(db_session, "冲突甲")
    user_b = _make_user(db_session, "冲突乙")
    start, end = _window(days=8)

    ticket_a = _create_ticket(client, headers, start_at=start, end_at=end)
    ticket_b = _create_ticket(client, headers, start_at=start, end_at=end)

    # 直接写库构造重叠排期：指派入口现在会把冲突工单排入队列顺延，
    # 这里单独验证冲突检测本身。
    for ticket in (ticket_a, ticket_b):
        db_session.get(ItTicket, ticket["id"]).assigned_to_id = user_a.id
    db_session.commit()

    conflict = client.post(f"/api/v1/tickets/{ticket_b['id']}/conflicts", headers=headers)
    assert conflict.status_code == 200, conflict.text
    assert conflict.json()["has_conflict"] is True
    assert ticket_a["id"] in [item["id"] for item in conflict.json()["conflicts"]]

    # 不同负责人不冲突
    db_session.get(ItTicket, ticket_b["id"]).assigned_to_id = user_b.id
    db_session.commit()
    no_conflict = client.post(f"/api/v1/tickets/{ticket_b['id']}/conflicts", headers=headers).json()
    assert no_conflict["has_conflict"] is False

    # 同一并行组不冲突
    group = "AGG-TEST-MERGE"
    assert client.patch(
        f"/api/v1/tickets/{ticket_a['id']}", headers=headers, json={"merge_group": group}
    ).status_code == 200
    assert client.patch(
        f"/api/v1/tickets/{ticket_b['id']}", headers=headers,
        json={"assigned_to_id": user_a.id, "merge_group": group},
    ).status_code == 200
    merged = client.post(f"/api/v1/tickets/{ticket_b['id']}/conflicts", headers=headers).json()
    assert merged["has_conflict"] is False
    assert merged["message"]


def test_manual_assign_queues_ticket_after_existing_workload(
    client: TestClient, admin_token: str, db_session
):
    headers = _auth(admin_token)
    busy = _make_user(db_session, "忙碌工程师")
    idle = _make_user(db_session, "空闲工程师")

    start_a, end_a = _window(days=25)
    start_b = (datetime.fromisoformat(start_a) + timedelta(hours=1)).isoformat()
    end_b = (datetime.fromisoformat(start_b) + timedelta(hours=2)).isoformat()
    ticket_a = _create_ticket(client, headers, start_at=start_a, end_at=end_a)
    ticket_b = _create_ticket(client, headers, start_at=start_b, end_at=end_b)

    first = client.post(
        f"/api/v1/tickets/{ticket_a['id']}/assign", headers=headers,
        json={"assignee_id": busy.id},
    )
    assert first.status_code == 200, first.text
    first_data = first.json()
    assert first_data["queued"] is False
    assert first_data["queue_position"] == 1
    assert first_data["ticket"]["assigned_to_id"] == busy.id
    assert first_data["ticket"]["status"] == "assigned"
    assert first_data["ticket"]["start_at"] == ticket_a["start_at"]

    # 与已有工单重叠：允许指派，但排到队列末尾并顺延
    second = client.post(
        f"/api/v1/tickets/{ticket_b['id']}/assign", headers=headers,
        json={"assignee_id": busy.id},
    )
    assert second.status_code == 200, second.text
    second_data = second.json()
    assert second_data["queued"] is True
    assert second_data["queue_position"] == 2
    shifted = second_data["ticket"]
    assert shifted["assigned_to_id"] == busy.id
    assert shifted["start_at"] == ticket_a["end_at"]
    assert (
        datetime.fromisoformat(shifted["end_at"]) - datetime.fromisoformat(shifted["start_at"])
        == datetime.fromisoformat(ticket_b["end_at"]) - datetime.fromisoformat(ticket_b["start_at"])
    )

    # 空闲工程师直接按原时间窗指派
    free_start, free_end = _window(days=26)
    ticket_c = _create_ticket(client, headers, start_at=free_start, end_at=free_end)
    idle_result = client.post(
        f"/api/v1/tickets/{ticket_c['id']}/assign", headers=headers,
        json={"assignee_id": idle.id},
    )
    assert idle_result.status_code == 200, idle_result.text
    idle_data = idle_result.json()
    assert idle_data["queued"] is False
    assert idle_data["queue_position"] == 1
    assert idle_data["ticket"]["assigned_to_id"] == idle.id
    assert idle_data["ticket"]["start_at"] == ticket_c["start_at"]


# ---------------------------------------------------------------- 批量派单

def test_batch_auto_assign_spreads_across_available_staff(
    client: TestClient, admin_token: str, db_session
):
    headers = _auth(admin_token)
    user_a = _make_user(db_session, "派单甲")
    user_b = _make_user(db_session, "派单乙")
    assert client.get("/api/v1/tickets/assignees", headers=headers).status_code == 200

    created = []
    for index in range(4):
        start, end = _window(days=10 + index)
        created.append(_create_ticket(client, headers, start_at=start, end_at=end, urgency="high"))
    ticket_ids = [item["id"] for item in created]

    resp = client.post(
        "/api/v1/tickets/batch-assign", headers=headers, json={"ticket_ids": ticket_ids}
    )
    assert resp.status_code == 200, resp.text
    results = resp.json()
    assert len(results) == 4
    assignee_ids = {item["ticket"]["assigned_to_id"] for item in results}
    assert len(assignee_ids) >= 2, f"批量派单集中到了同一人员：{assignee_ids}"
    assert user_a.id in assignee_ids or user_b.id in assignee_ids
    assert all(item["ticket"]["status"] == "assigned" for item in results)
    assert all(item["assigned_to_name"] and item["reason"] for item in results)


# ---------------------------------------------------------------- 复杂度分析

def test_analyze_complexity_falls_back_to_rule(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path
):
    monkeypatch.delenv("NETOPS_AI_API_KEY", raising=False)
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(tmp_path / "missing_ai_config.json"))
    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers, urgency="critical", estimated_minutes=600)

    resp = client.post(f"/api/v1/tickets/{ticket['id']}/analyze", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "rule"
    assert data["level"] in ("low", "medium", "high", "critical")
    assert isinstance(data["score"], int)
    assert isinstance(data["factors"], list)

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers).json()
    assert detail["complexity"] == data["level"]
    assert detail["complexity_score"] == data["score"]


def test_analyze_complexity_uses_ai_when_available(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path
):
    config_path = tmp_path / "ai_config.json"
    config_path.write_text(
        json.dumps({"enabled": True, "base_url": "https://llm.test/v1", "model": "test-model"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("NETOPS_AI_API_KEY", "sk-test-key")
    calls: list[list[dict[str, str]]] = []

    def fake_call(config, api_key, messages):
        calls.append(messages)
        return (
            '```json\n{"level":"high","score":66,"factors":["跨部门协同"],"suggestion":"优先安排"}\n```',
            None,
        )

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)

    resp = client.post(f"/api/v1/tickets/{ticket['id']}/analyze", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "ai"
    assert data["level"] == "high"
    assert data["score"] == 66
    assert data["factors"] == ["跨部门协同"]
    assert data["suggestion"] == "优先安排"
    assert calls and "只返回 JSON" in calls[0][0]["content"]


# ---------------------------------------------------------------- 挂起与关联工单

def test_suspend_releases_time_window_and_resume_restores_conflict(
    client: TestClient, admin_token: str, db_session
):
    headers = _auth(admin_token)
    assignee = _make_user(db_session, "挂起执行人")
    start, end = _window(days=20)

    ticket_a = _create_ticket(client, headers, start_at=start, end_at=end)
    ticket_b = _create_ticket(client, headers, start_at=start, end_at=end)
    # 直接写库让两张工单占用同一时间窗，避免指派入口的入队顺延影响挂起语义。
    for ticket in (ticket_a, ticket_b):
        db_session.get(ItTicket, ticket["id"]).assigned_to_id = assignee.id
    db_session.commit()

    conflicts = client.post(f"/api/v1/tickets/{ticket_b['id']}/conflicts", headers=headers).json()
    assert conflicts["has_conflict"] is True

    suspended = client.post(f"/api/v1/tickets/{ticket_a['id']}/suspend", headers=headers)
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["status"] == "suspended"
    assert suspended.json()["assigned_to_id"] == assignee.id
    assert suspended.json()["start_at"] == ticket_a["start_at"]

    no_conflict = client.post(f"/api/v1/tickets/{ticket_b['id']}/conflicts", headers=headers)
    assert no_conflict.json()["has_conflict"] is False

    resumed = client.post(f"/api/v1/tickets/{ticket_a['id']}/resume", headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "assigned"

    conflicts = client.post(f"/api/v1/tickets/{ticket_b['id']}/conflicts", headers=headers).json()
    assert conflicts["has_conflict"] is True
    assert ticket_a["id"] in [item["id"] for item in conflicts["conflicts"]]


def test_related_ticket_ids_roundtrip(client: TestClient, admin_token: str):
    headers = _auth(admin_token)
    other_a = _create_ticket(client, headers, start_at=_window(days=21)[0], end_at=_window(days=21)[1])
    other_b = _create_ticket(client, headers, start_at=_window(days=22)[0], end_at=_window(days=22)[1])

    created = _create_ticket(
        client, headers, related_ticket_ids=[other_a["id"], other_b["id"]]
    )
    assert created["related_ticket_ids"] == [other_a["id"], other_b["id"]]
    assert client.get(f"/api/v1/tickets/{created['id']}", headers=headers).json()[
        "related_ticket_ids"
    ] == [other_a["id"], other_b["id"]]

    updated = client.patch(
        f"/api/v1/tickets/{created['id']}", headers=headers,
        json={"related_ticket_ids": [other_b["id"]]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["related_ticket_ids"] == [other_b["id"]]

    self_link = client.patch(
        f"/api/v1/tickets/{created['id']}", headers=headers,
        json={"related_ticket_ids": [created["id"]]},
    )
    assert self_link.status_code == 409
    missing_link = client.patch(
        f"/api/v1/tickets/{created['id']}", headers=headers,
        json={"related_ticket_ids": [999999]},
    )
    assert missing_link.status_code == 409


# ---------------------------------------------------------------- 应用分析结果

def test_apply_analysis_actions_and_suspend_resume(
    client: TestClient, admin_token: str, db_session
):
    headers = _auth(admin_token)
    assignee = _make_user(db_session, "应用分析执行人")
    start, end = _window(days=30, hour=8, duration_hours=8)
    ticket = _create_ticket(client, headers, start_at=start, end_at=end, description="故障")
    other = _create_ticket(client, headers, start_at=_window(days=31)[0], end_at=_window(days=31)[1])
    assert client.patch(
        f"/api/v1/tickets/{ticket['id']}", headers=headers,
        json={"assigned_to_id": assignee.id},
    ).status_code == 200

    new_end = (datetime.fromisoformat(start) + timedelta(minutes=90)).isoformat()
    actions = [
        {"type": "set_estimated_minutes", "label": "调整预估工时", "value": 90, "reason": "按分析调整"},
        {"type": "append_description", "label": "补充描述", "value": "；已补充背景", "reason": "描述过短"},
        {"type": "adjust_window", "label": "调整时间窗", "value": {"start_at": start, "end_at": new_end}, "reason": "收紧窗口"},
        {"type": "link_tickets", "label": "关联工单", "value": [other["id"]], "reason": "工单相关"},
    ]
    resp = client.post(
        f"/api/v1/tickets/{ticket['id']}/apply-analysis", headers=headers, json={"actions": actions}
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert set(payload["applied"]) == {item["label"] for item in actions}
    result = payload["ticket"]
    assert result["estimated_minutes"] == 90
    assert "已补充背景" in result["description"]
    assert other["id"] in result["related_ticket_ids"]
    actual_end = datetime.fromisoformat(result["end_at"])
    if actual_end.tzinfo is not None:
        actual_end = actual_end.astimezone(timezone.utc).replace(tzinfo=None)
    assert actual_end == datetime.fromisoformat(new_end).astimezone(timezone.utc).replace(tzinfo=None)

    suspended = client.post(f"/api/v1/tickets/{ticket['id']}/suspend", headers=headers)
    assert suspended.status_code == 200 and suspended.json()["status"] == "suspended"
    assert client.post(f"/api/v1/tickets/{ticket['id']}/complete", headers=headers).status_code == 409
    assert client.post(
        f"/api/v1/tickets/{ticket['id']}/assign", headers=headers,
        json={"assignee_id": assignee.id},
    ).status_code == 409
    assert client.post(f"/api/v1/tickets/{ticket['id']}/assign", headers=headers).status_code == 409

    resumed = client.post(f"/api/v1/tickets/{ticket['id']}/resume", headers=headers)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "assigned"

    invalid = client.post(
        f"/api/v1/tickets/{ticket['id']}/apply-analysis", headers=headers,
        json={"actions": [{"type": "set_estimated_minutes", "label": "非法工时", "value": 0}]},
    )
    assert invalid.status_code == 409

    plain = _create_ticket(client, headers, start_at=_window(days=32)[0], end_at=_window(days=32)[1])
    assert client.post(f"/api/v1/tickets/{plain['id']}/suspend", headers=headers).status_code == 200
    plain_resume = client.post(f"/api/v1/tickets/{plain['id']}/resume", headers=headers)
    assert plain_resume.json()["status"] == "pending"


def test_analyze_actions_parsed_from_ai_and_missing_actions(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch, tmp_path
):
    config_path = tmp_path / "ai_config.json"
    config_path.write_text(
        json.dumps({"enabled": True, "base_url": "https://llm.test/v1", "model": "test-model"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("NETOPS_AI_API_KEY", "sk-test-key")
    answers = [
        json.dumps({
            "level": "high", "score": 66, "factors": [], "suggestion": "优先安排",
            "actions": [
                {"type": "set_urgency", "label": "提升紧急度", "value": "critical", "reason": "AI 判断"},
                {"type": "set_estimated_minutes", "label": "调整工时", "value": 120, "reason": "AI 判断"},
                {"type": "unknown_action", "label": "非法动作", "value": 1, "reason": ""},
                {"type": "set_urgency", "label": "非法取值", "value": "oops", "reason": ""},
            ],
        }),
        json.dumps({"level": "low", "score": 10, "factors": [], "suggestion": "常规"}),
    ]

    def fake_call(config, api_key, messages):
        return answers.pop(0), None

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)

    resp = client.post(f"/api/v1/tickets/{ticket['id']}/analyze", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "ai"
    assert [item["type"] for item in data["actions"]] == ["set_urgency", "set_estimated_minutes"]
    assert data["actions"][0]["value"] == "critical"
    assert data["actions"][0]["label"] == "提升紧急度"

    another = _create_ticket(client, headers)
    resp_no_actions = client.post(f"/api/v1/tickets/{another['id']}/analyze", headers=headers)
    assert resp_no_actions.status_code == 200, resp_no_actions.text
    assert resp_no_actions.json()["source"] == "ai"
    assert resp_no_actions.json()["actions"] == []


# ---------------------------------------------------------------- 公开入口与快捷窗口

PUBLIC_TICKET_FIELDS = {
    "id", "code", "title", "status", "urgency", "start_at", "end_at",
    "assigned_to_name", "estimated_minutes",
}


def test_public_home_ticket_board_is_guest_readable_and_sanitized(client: TestClient, admin_token: str):
    headers = _auth(admin_token)
    secret = _unique("内部描述不应公开")
    ticket = _create_ticket(client, headers, description=secret)

    resp = client.get("/api/v1/public/home")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    board = payload["ticket_board"]
    assert board["module_key"] == "it_tickets"
    assert board["title"]
    public = next(item for item in board["tickets"] if item["id"] == ticket["id"])
    assert set(public) == PUBLIC_TICKET_FIELDS
    assert secret not in json.dumps(payload, ensure_ascii=False)
    assert "description" not in public


def test_guest_can_create_ticket_without_auth(client: TestClient, admin_token: str):
    from app.api.v1 import public as public_api

    public_api._GUEST_SUBMISSIONS.clear()
    payload = {
        "title": _unique("游客报障"),
        "description": "会议室投影无法连接，需要现场支持。",
        "requester": "一线同事",
        "urgency": "high",
    }
    resp = client.post("/api/v1/public/tickets", json=payload)
    assert resp.status_code == 200, resp.text
    receipt = resp.json()
    assert receipt["status"] == "pending"
    assert receipt["code"].startswith("TK-")

    detail = client.get(f"/api/v1/tickets/{receipt['id']}", headers=_auth(admin_token))
    assert detail.status_code == 200
    data = detail.json()
    assert data["requester"].startswith("游客 ·")
    assert data["created_by_name"] == "游客报单"
    assert data["description"].startswith("[游客报单 · 一线同事]")

    assignees = client.get("/api/v1/tickets/assignees", headers=_auth(admin_token))
    assert assignees.status_code == 200
    assert all(item["username"] != "guest_reporter" for item in assignees.json())

    invalid = client.post("/api/v1/public/tickets", json={"title": "短", "description": "短", "requester": ""})
    assert invalid.status_code == 422
    invalid_message = invalid.json()["message"]
    assert "问题标题" in invalid_message
    assert "问题描述" in invalid_message
    assert "联系人" in invalid_message


def test_quick_window_requires_auth_and_groups_tickets(client: TestClient, admin_token: str):
    assert client.get("/api/v1/tickets/quick-window").status_code == 401
    headers = _auth(admin_token)
    triage_ticket = _create_ticket(client, headers, urgency="high")
    resp = client.get("/api/v1/tickets/quick-window", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert {"generated_at", "my_tickets", "triage_tickets", "stats"}.issubset(data)
    assert data["stats"]["triage"] >= 1
    assert any(item["id"] == triage_ticket["id"] for item in data["triage_tickets"])


class _FakeResponse:
    status_code = 200

    def __init__(self, data: dict):
        self._data = data

    def json(self) -> dict:
        return self._data


def test_wecom_sync_adds_updates_and_skips_unchanged(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.services import ticket_wecom_service

    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    monkeypatch.setattr(
        ticket_wecom_service.settings.wecom, "sheet_webhook", "https://example.invalid/webhook"
    )
    calls: list[dict] = []

    def fake_post(url: str, *, json: dict, timeout: int) -> _FakeResponse:
        calls.append(json)
        if "add_records" in json:
            records = [
                {"record_id": f"rec-{index}"}
                for index in range(len(json["add_records"]))
            ]
            return _FakeResponse({"errcode": 0, "errmsg": "ok", "add_records": records})
        return _FakeResponse({"errcode": 0, "errmsg": "ok", "update_records": [
            {"record_id": item["record_id"]} for item in json["update_records"]
        ]})

    monkeypatch.setattr(ticket_wecom_service.httpx, "post", fake_post)

    added = client.post(
        "/api/v1/tickets/wecom-sync", headers=headers, json={"ticket_ids": [ticket["id"]]}
    )
    assert added.status_code == 200, added.text
    assert added.json()["added"] == 1
    assert added.json()["updated"] == 0

    skipped = client.post(
        "/api/v1/tickets/wecom-sync", headers=headers, json={"ticket_ids": [ticket["id"]]}
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["skipped"] == 1
    assert skipped.json()["added"] == 0

    changed = client.patch(
        f"/api/v1/tickets/{ticket['id']}", headers=headers,
        json={"title": _unique("企微同步更新")},
    )
    assert changed.status_code == 200, changed.text
    updated = client.post(
        "/api/v1/tickets/wecom-sync", headers=headers, json={"ticket_ids": [ticket["id"]]}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["updated"] == 1
    assert any("update_records" in call for call in calls)
    cfg = ticket_wecom_service.settings.wecom
    assert calls[0]["schema"][cfg.text_field]["type"] == "text"
    assert calls[0]["schema"][cfg.urgency_field]["type"] == "single_select"
    assert cfg.end_field in calls[0]["add_records"][0]["values"]
    assert cfg.related_field in calls[0]["add_records"][0]["values"]


def test_wecom_sync_reports_remote_errors(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.services import ticket_wecom_service

    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    monkeypatch.setattr(
        ticket_wecom_service.settings.wecom, "sheet_webhook", "https://example.invalid/webhook"
    )

    def fake_post(url: str, *, json: dict, timeout: int) -> _FakeResponse:
        return _FakeResponse({"errcode": 40001, "errmsg": "invalid webhook key"})

    monkeypatch.setattr(ticket_wecom_service.httpx, "post", fake_post)

    resp = client.post(
        "/api/v1/tickets/wecom-sync", headers=headers, json={"ticket_ids": [ticket["id"]]}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["failed"] == 1
    assert "invalid webhook key" in body["message"]


def test_wecom_pull_updates_ticket_from_sheet(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.core.database import SessionLocal
    from app.models.tickets import ItTicket
    from app.services import ticket_wecom_service as svc

    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    cfg = svc.settings.wecom
    monkeypatch.setattr(cfg, "sheet_webhook", "https://example.invalid/webhook")
    monkeypatch.setattr(cfg, "corp_id", "corp-test")
    monkeypatch.setattr(cfg, "corp_secret", "secret-test")
    monkeypatch.setattr(cfg, "doc_id", "doc-test")
    monkeypatch.setattr(cfg, "sheet_id", "sheet-test")
    svc._TOKEN_CACHE["token"] = ""
    svc._TOKEN_CACHE["expires_at"] = 0.0

    remote: list[dict] = []

    def fake_post(url: str, *, json: dict | None = None, params: dict | None = None, timeout: int = 15):
        if "get_records" in url:
            return _FakeResponse({"errcode": 0, "errmsg": "ok", "records": remote, "has_more": False})
        if json and "add_records" in json:
            records = [{"record_id": f"rec-{index}"} for index in range(len(json["add_records"]))]
            return _FakeResponse({"errcode": 0, "errmsg": "ok", "add_records": records})
        return _FakeResponse({"errcode": 0, "errmsg": "ok", "update_records": []})

    monkeypatch.setattr(svc.httpx, "post", fake_post)
    monkeypatch.setattr(
        svc.httpx, "get",
        lambda url, params=None, timeout=15: _FakeResponse(
            {"errcode": 0, "access_token": "test-token", "expires_in": 7200}
        ),
    )

    pushed = client.post(
        "/api/v1/tickets/wecom-sync", headers=headers, json={"ticket_ids": [ticket["id"]]}
    )
    assert pushed.status_code == 200, pushed.text
    assert pushed.json()["added"] == 1

    with SessionLocal() as db:
        obj = db.get(ItTicket, ticket["id"])
        values = svc._values_for(db, obj)
    values[cfg.text_field] = values[cfg.text_field].replace(
        "描述：网络切换窗口，需要现场配合。", "描述：文档内更新了描述。"
    )
    values[cfg.status_field] = [{"text": "处理中"}]
    remote.append({"record_id": "rec-0", "values": values})

    pulled = client.post(
        "/api/v1/tickets/wecom-pull", headers=headers, json={"codes": [ticket["code"]]}
    )
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["applied"] == 1

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["description"] == "文档内更新了描述。"
    assert body["status"] == "in_progress"


def test_wecom_pull_skips_ticket_with_unpushed_local_changes(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.core.database import SessionLocal
    from app.models.tickets import ItTicket
    from app.services import ticket_wecom_service as svc

    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    cfg = svc.settings.wecom
    monkeypatch.setattr(cfg, "sheet_webhook", "https://example.invalid/webhook")
    monkeypatch.setattr(cfg, "corp_id", "corp-test")
    monkeypatch.setattr(cfg, "corp_secret", "secret-test")
    monkeypatch.setattr(cfg, "doc_id", "doc-test")
    monkeypatch.setattr(cfg, "sheet_id", "sheet-test")
    svc._TOKEN_CACHE["token"] = ""
    svc._TOKEN_CACHE["expires_at"] = 0.0

    remote: list[dict] = []

    def fake_post(url: str, *, json: dict | None = None, params: dict | None = None, timeout: int = 15):
        if "get_records" in url:
            return _FakeResponse({"errcode": 0, "errmsg": "ok", "records": remote, "has_more": False})
        if json and "add_records" in json:
            return _FakeResponse({
                "errcode": 0, "errmsg": "ok",
                "add_records": [{"record_id": f"rec-{index}"} for index in range(len(json["add_records"]))],
            })
        return _FakeResponse({"errcode": 0, "errmsg": "ok", "update_records": []})

    monkeypatch.setattr(svc.httpx, "post", fake_post)
    monkeypatch.setattr(
        svc.httpx, "get",
        lambda url, params=None, timeout=15: _FakeResponse(
            {"errcode": 0, "access_token": "test-token", "expires_in": 7200}
        ),
    )

    pushed = client.post(
        "/api/v1/tickets/wecom-sync", headers=headers, json={"ticket_ids": [ticket["id"]]}
    )
    assert pushed.json()["added"] == 1
    with SessionLocal() as db:
        obj = db.get(ItTicket, ticket["id"])
        remote.append({"record_id": "rec-0", "values": svc._values_for(db, obj)})

    local_title = _unique("本地未推送")
    changed = client.patch(
        f"/api/v1/tickets/{ticket['id']}", headers=headers, json={"title": local_title}
    )
    assert changed.status_code == 200, changed.text

    pulled = client.post(
        "/api/v1/tickets/wecom-pull", headers=headers, json={"codes": [ticket["code"]]}
    )
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["conflicts"] == 1
    assert pulled.json()["applied"] == 0

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert detail.json()["title"] == local_title


def test_wecom_config_api_masks_secrets_and_encrypts_on_save(
    client: TestClient, admin_token: str
):
    from app.core.database import SessionLocal
    from app.models.tickets import WecomIntegrationSetting
    from app.services.wecom_config_service import effective_config

    _reset_wecom_config()
    try:
        headers = _auth(admin_token)
        webhook = "https://qyapi.weixin.qq.com/cgi-bin/wedoc/smartsheet/webhook?key=page-test"
        secret = "page-corp-secret"
        saved = client.put(
            "/api/v1/wecom/config", headers=headers,
            json={
                "enabled": True,
                "sheet_webhook": webhook,
                "corp_id": "page-corp",
                "corp_secret": secret,
                "doc_id": "page-doc",
                "sheet_id": "page-sheet",
                "timeout_seconds": 20,
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["has_sheet_webhook"] is True
        assert body["has_corp_secret"] is True
        assert body["configured"] is True
        assert body["timeout_seconds"] == 20

        with SessionLocal() as db:
            row = db.get(WecomIntegrationSetting, 1)
            assert row is not None
            assert row.sheet_webhook_ciphertext != webhook
            assert webhook not in (row.sheet_webhook_ciphertext or "")
            assert secret not in (row.corp_secret_ciphertext or "")
            cfg = effective_config(db)
            assert cfg.effective_webhook == webhook
            assert cfg.effective_corp_secret == secret

        fetched = client.get("/api/v1/wecom/config", headers=headers)
        assert fetched.status_code == 200, fetched.text
        raw = fetched.text
        assert webhook not in raw
        assert secret not in raw
        assert fetched.json()["has_sheet_webhook"] is True

        cleared = client.put(
            "/api/v1/wecom/config", headers=headers,
            json={"clear_sheet_webhook": True, "clear_corp_secret": True},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["has_sheet_webhook"] is False
        assert cleared.json()["has_corp_secret"] is False
        with SessionLocal() as db:
            assert effective_config(db).effective_webhook == ""
            assert effective_config(db).effective_corp_secret == ""
    finally:
        _reset_wecom_config()


def test_wecom_sync_uses_page_config_instead_of_yaml(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.services import ticket_wecom_service as svc

    _reset_wecom_config()
    try:
        headers = _auth(admin_token)
        ticket = _create_ticket(client, headers)
        page_webhook = "https://qyapi.weixin.qq.com/cgi-bin/wedoc/smartsheet/webhook?key=page-sync"
        monkeypatch.setattr(
            svc.settings.wecom, "sheet_webhook", "https://example.invalid/yaml-webhook"
        )
        saved = client.put(
            "/api/v1/wecom/config", headers=headers,
            json={
                "enabled": True,
                "sheet_webhook": page_webhook,
                "text_field": "fPageText",
                "urgency_field": "fPageUrg",
                "status_field": "fPageStatus",
                "start_field": "fPageStart",
                "end_field": "fPageEnd",
                "assignee_field": "fPageOwner",
                "minutes_field": "fPageMinutes",
                "merge_group_field": "fPageGroup",
                "related_field": "fPageRelated",
            },
        )
        assert saved.status_code == 200, saved.text

        calls: list[tuple[str, dict]] = []

        def fake_post(url: str, *, json: dict, timeout: int) -> _FakeResponse:
            calls.append((url, json))
            if "add_records" in json:
                records = [
                    {"record_id": f"page-rec-{index}"}
                    for index in range(len(json["add_records"]))
                ]
                return _FakeResponse({"errcode": 0, "errmsg": "ok", "add_records": records})
            return _FakeResponse({"errcode": 0, "errmsg": "ok", "update_records": []})

        monkeypatch.setattr(svc.httpx, "post", fake_post)
        resp = client.post(
            "/api/v1/tickets/wecom-sync", headers=headers,
            json={"ticket_ids": [ticket["id"]]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["added"] == 1
        assert calls
        assert calls[0][0] == page_webhook
        payload = calls[0][1]
        assert "fPageText" in payload["schema"]
        assert "fPageText" in payload["add_records"][0]["values"]
        assert "f04Gwj" not in payload["schema"]
    finally:
        _reset_wecom_config()


def test_wecom_pull_uses_page_config_instead_of_yaml(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.core.database import SessionLocal
    from app.models.tickets import ItTicket
    from app.services import ticket_wecom_service as svc

    _reset_wecom_config()
    try:
        headers = _auth(admin_token)
        ticket = _create_ticket(client, headers)
        page_webhook = "https://qyapi.weixin.qq.com/cgi-bin/wedoc/smartsheet/webhook?key=page-pull"
        monkeypatch.setattr(svc.settings.wecom, "corp_id", "yaml-corp")
        monkeypatch.setattr(svc.settings.wecom, "corp_secret", "yaml-secret")
        monkeypatch.setattr(svc.settings.wecom, "doc_id", "yaml-doc")
        monkeypatch.setattr(svc.settings.wecom, "sheet_id", "yaml-sheet")
        saved = client.put(
            "/api/v1/wecom/config", headers=headers,
            json={
                "enabled": True,
                "sheet_webhook": page_webhook,
                "corp_id": "page-corp",
                "corp_secret": "page-secret",
                "doc_id": "page-doc",
                "sheet_id": "page-sheet",
                "text_field": "fPullText",
                "urgency_field": "fPullUrg",
                "status_field": "fPullStatus",
                "start_field": "fPullStart",
                "end_field": "fPullEnd",
                "assignee_field": "fPullOwner",
                "minutes_field": "fPullMinutes",
                "merge_group_field": "fPullGroup",
                "related_field": "fPullRelated",
            },
        )
        assert saved.status_code == 200, saved.text

        svc._TOKEN_CACHE["token"] = ""
        svc._TOKEN_CACHE["expires_at"] = 0.0
        svc._TOKEN_CACHE["credential_key"] = ""
        remote: list[dict] = []
        get_params: list[dict] = []
        read_payloads: list[dict] = []

        def fake_post(url: str, *, json: dict | None = None, params: dict | None = None, timeout: int = 15):
            if "get_records" in url:
                read_payloads.append(json or {})
                return _FakeResponse({
                    "errcode": 0, "errmsg": "ok", "records": remote, "has_more": False,
                })
            if json and "add_records" in json:
                records = [
                    {"record_id": f"page-rec-{index}"}
                    for index in range(len(json["add_records"]))
                ]
                return _FakeResponse({"errcode": 0, "errmsg": "ok", "add_records": records})
            return _FakeResponse({"errcode": 0, "errmsg": "ok", "update_records": []})

        monkeypatch.setattr(svc.httpx, "post", fake_post)

        def fake_get(url: str, params: dict | None = None, timeout: int = 15):
            get_params.append(params or {})
            return _FakeResponse({
                "errcode": 0, "access_token": "page-token", "expires_in": 7200,
            })

        monkeypatch.setattr(svc.httpx, "get", fake_get)

        pushed = client.post(
            "/api/v1/tickets/wecom-sync", headers=headers,
            json={"ticket_ids": [ticket["id"]]},
        )
        assert pushed.status_code == 200, pushed.text
        assert pushed.json()["added"] == 1
        with SessionLocal() as db:
            obj = db.get(ItTicket, ticket["id"])
            values = svc._values_for(db, obj)
        values["fPullText"] = values["fPullText"].replace(
            "描述：网络切换窗口，需要现场配合。", "描述：页面配置拉取更新。"
        )
        remote.append({"record_id": "page-rec-0", "values": values})

        pulled = client.post(
            "/api/v1/tickets/wecom-pull", headers=headers,
            json={"codes": [ticket["code"]]},
        )
        assert pulled.status_code == 200, pulled.text
        assert pulled.json()["applied"] == 1
        assert get_params
        assert get_params[0]["corpid"] == "page-corp"
        assert get_params[0]["corpsecret"] == "page-secret"
        assert read_payloads
        assert "fPullText" in read_payloads[0]["field_ids"]
        detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
        assert detail.json()["description"] == "页面配置拉取更新。"
    finally:
        _reset_wecom_config()


def test_wecom_status_import_from_csv(client: TestClient, admin_token: str):
    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    csv_content = _csv_bytes(
        "文本,状态",
        f"{ticket['code']}｜导入测试,已完成",
        "TK-99999｜不存在,处理中",
        f"{ticket['code']}｜导入测试,未知状态",
    )
    resp = client.post(
        "/api/v1/tickets/wecom-import", headers=headers,
        files={"file": ("wecom.csv", csv_content, "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert body["updated"] == 1
    assert body["unchanged"] == 0
    assert body["skipped"] == 1
    assert body["failed"] == 1
    assert any("未找到工单 TK-99999" in error for error in body["errors"])

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "done"


def test_wecom_status_import_from_xlsx_with_field_ids(client: TestClient, admin_token: str):
    headers = _auth(admin_token)
    ticket = _create_ticket(client, headers)
    rows = [
        ["f04Gwj", "fQMc5"],
        [f"{ticket['code']}｜Excel 导入", "处理中"],
    ]
    resp = client.post(
        "/api/v1/tickets/wecom-import", headers=headers,
        files={"file": ("wecom.xlsx", _xlsx_bytes(rows), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1
    assert body["updated"] == 1
    assert body["failed"] == 0

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert detail.json()["status"] == "in_progress"


def test_public_home_ticket_board_hides_done_and_cancelled(client: TestClient, admin_token: str):
    headers = _auth(admin_token)
    active = _create_ticket(client, headers)
    done = _create_ticket(client, headers)
    cancelled = _create_ticket(client, headers)
    completed = client.post(f"/api/v1/tickets/{done['id']}/complete", headers=headers)
    assert completed.status_code == 200, completed.text
    updated = client.patch(
        f"/api/v1/tickets/{cancelled['id']}", headers=headers, json={"status": "cancelled"}
    )
    assert updated.status_code == 200, updated.text

    resp = client.get("/api/v1/public/home")
    assert resp.status_code == 200, resp.text
    ids = {item["id"] for item in resp.json()["ticket_board"]["tickets"]}
    assert active["id"] in ids
    assert done["id"] not in ids
    assert cancelled["id"] not in ids


def test_wecom_auto_sync_scheduler_respects_interval_and_records_status(
    client: TestClient, admin_token: str, monkeypatch: pytest.MonkeyPatch
):
    from app.core.database import SessionLocal
    from app.core.errors import ConflictError
    from app.schemas.tickets import TicketWecomSyncOut
    from app.services import ticket_wecom_scheduler, ticket_wecom_service

    _reset_wecom_config()
    try:
        headers = _auth(admin_token)
        saved = client.put(
            "/api/v1/wecom/config", headers=headers,
            json={
                "enabled": True,
                "sheet_webhook": "https://qyapi.weixin.qq.com/cgi-bin/wedoc/smartsheet/webhook?key=auto-sync",
                "auto_sync_enabled": True,
                "auto_sync_interval_minutes": 5,
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["auto_sync_enabled"] is True
        assert saved.json()["auto_sync_interval_minutes"] == 5

        calls: list[str] = []

        def fake_sync(db, *, ticket_ids=None, include_cancelled=False):
            calls.append("sync")
            return TicketWecomSyncOut(
                total=1, added=1, synced_at=datetime.now(timezone.utc),
                message="自动同步完成",
            )

        monkeypatch.setattr(ticket_wecom_service, "sync_tickets", fake_sync)
        t0 = datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc)
        with SessionLocal() as db:
            assert ticket_wecom_scheduler.run_due_sync(db, now=t0) is True
            assert len(calls) == 1
            assert ticket_wecom_scheduler.run_due_sync(
                db, now=t0 + timedelta(minutes=1)
            ) is False
            assert len(calls) == 1
            assert ticket_wecom_scheduler.run_due_sync(
                db, now=t0 + timedelta(minutes=5)
            ) is True
            assert len(calls) == 2

        fetched = client.get("/api/v1/wecom/config", headers=headers)
        assert fetched.status_code == 200, fetched.text
        config = fetched.json()
        assert config["last_auto_sync_message"] == "自动同步完成"
        assert config["last_auto_sync_at"] == (t0 + timedelta(minutes=5)).isoformat()

        def failing_sync(db, *, ticket_ids=None, include_cancelled=False):
            calls.append("fail")
            raise ConflictError("企业微信表格请求失败：ConnectError")

        monkeypatch.setattr(ticket_wecom_service, "sync_tickets", failing_sync)
        with SessionLocal() as db:
            assert ticket_wecom_scheduler.run_due_sync(
                db, now=t0 + timedelta(minutes=10)
            ) is True
        assert len(calls) == 3
        failed_config = client.get("/api/v1/wecom/config", headers=headers).json()
        assert failed_config["last_auto_sync_message"].startswith("自动推送失败：")

        off = client.put(
            "/api/v1/wecom/config", headers=headers, json={"auto_sync_enabled": False}
        )
        assert off.status_code == 200, off.text
        with SessionLocal() as db:
            assert ticket_wecom_scheduler.run_due_sync(
                db, now=t0 + timedelta(days=2)
            ) is False
        assert len(calls) == 3
    finally:
        _reset_wecom_config()
