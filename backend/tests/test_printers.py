"""打印机管理模块测试。"""
from __future__ import annotations

from datetime import datetime, timedelta
from itertools import count

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models.printers import Printer, PrinterStatusEvent, PrinterTestPrint
from app.services import (
    printer_ai_service, printer_alert_service, printer_collector,
    printer_history_service, printer_ipp,
)

_seq = count(1)


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{next(_seq)}"


def _create_printer(client: TestClient, headers: dict[str, str], ip: str = "192.0.2.10") -> int:
    resp = client.post("/api/v1/printers", headers=headers, json={
        "code": _unique("PRN"), "name": _unique("打印机"), "brand": "HP",
        "model": "LaserJet", "ip": ip, "location": "3F-A01",
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_printer_crud_and_dashboard(client: TestClient):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        got = client.get(f"/api/v1/printers/{pid}", headers=headers)
        assert got.status_code == 200
        assert got.json()["ip"] == "192.0.2.10"

        updated = client.put(f"/api/v1/printers/{pid}", headers=headers,
                             json={"location": "4F-B02", "enabled": False})
        assert updated.status_code == 200
        assert updated.json()["location"] == "4F-B02"
        assert updated.json()["enabled"] is False

        listed = client.get("/api/v1/printers", headers=headers, params={"keyword": "4F-B02"})
        assert listed.status_code == 200
        assert any(item["id"] == pid for item in listed.json())

        dash = client.get("/api/v1/printers/dashboard", headers=headers)
        assert dash.status_code == 200
        assert dash.json()["total"] >= 1

        bad = client.post("/api/v1/printers", headers=headers, json={"code": "", "name": "x", "ip": "bad"})
        assert bad.status_code == 422
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_decode_error_state():
    assert printer_collector.decode_error_state(None) == []
    assert printer_collector.decode_error_state("0x00") == []
    assert printer_collector.decode_error_state("0x04") == ["卡纸"]
    assert printer_collector.decode_error_state("0x44") == ["缺纸", "卡纸"]


def test_collect_with_mocked_io(monkeypatch):
    class FakePrinter:
        ip = "192.0.2.20"
        snmp_community = "public"
        snmp_timeout = 1.0
        print_port = 9100
        oid_overrides = {}

    values = {
        printer_collector.OID_PRINTER_STATUS: "3",
        printer_collector.OID_ERROR_STATE: "0x00",
        printer_collector.OID_TONER_LEVEL: "250",
        printer_collector.OID_TONER_CAPACITY: "1000",
        printer_collector.OID_SYS_DESCR: "HP LaserJet",
        printer_collector.PAGE_COUNTER_OIDS[0]: "1234",
    }
    monkeypatch.setattr(printer_collector, "snmp_get",
                        lambda ip, oid, community, timeout: values.get(oid))
    monkeypatch.setattr(printer_collector, "snmp_get_int",
                        lambda ip, oid, community, timeout: (
                            int(values[oid]) if oid in values else None
                        ))
    monkeypatch.setattr(printer_collector, "probe_port", lambda ip, port, timeout: True)

    result = printer_collector.collect(FakePrinter())
    assert result["status"] == "online"
    assert result["toner_percent"] == 25
    assert result["total_pages"] == 1234
    assert result["error_codes"] == []
    assert result["print_port_open"] is True


def test_diagnose_with_mocked_io(monkeypatch):
    class FakePrinter:
        ip = "192.0.2.21"
        snmp_community = "public"
        snmp_timeout = 1.0
        print_port = 9100
        oid_overrides = {}
        model = "LaserJet"
        location = "3F-A02"

    snapshot = {
        "status": "online", "toner_percent": 25, "drum_percent": 80,
        "total_pages": 1234, "error_codes": [], "last_error": None,
        "last_seen_at": "2026-01-01T00:00:00", "snmp_ok": True,
        "print_port_open": True, "sys_descr": "HP LaserJet",
    }
    monkeypatch.setattr(printer_collector, "ping_host", lambda ip, timeout: (True, 12))
    monkeypatch.setattr(printer_collector, "probe_port",
                        lambda ip, port, timeout: port == 9100)
    monkeypatch.setattr(printer_collector, "collect", lambda printer: dict(snapshot))

    alert_prefix = printer_collector.OID_ALERT_CODE.rsplit(".", 1)[0]

    def fake_int(ip, oid, community, timeout):
        if oid == printer_collector.OID_INPUT_STATUS:
            return 4  # 未就绪
        if oid == printer_collector.OID_OUTPUT_STATUS:
            return 3  # 就绪
        if oid.startswith(alert_prefix):
            return 7  # 卡纸告警
        return None

    monkeypatch.setattr(printer_collector, "snmp_get_int", fake_int)
    monkeypatch.setattr(
        printer_collector, "snmp_get",
        lambda ip, oid, community, timeout: "SN-123" if oid == printer_collector.OID_SERIAL else None,
    )

    report = printer_collector.diagnose(FakePrinter())
    assert [section["key"] for section in report["sections"]] == [
        "network", "ports", "snmp", "config", "terminal",
    ]
    snmp_items = {item["label"]: item for item in report["sections"][2]["items"]}
    assert snmp_items["纸盒状态"]["value"] == "未就绪"
    assert snmp_items["纸盒状态"]["ok"] is False
    assert "卡纸" in snmp_items["活动告警"]["value"]
    assert snmp_items["序列号"]["value"] == "SN-123"
    titles = [finding["title"] for finding in report["findings"]]
    assert "纸盒状态异常" in titles
    assert "Printer-MIB 活动告警" in titles
    assert "打印端口未开放" not in titles


def test_diagnose_endpoint(client: TestClient, monkeypatch):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        sample = {
            "generated_at": "2026-01-01T00:00:00",
            "sections": [],
            "findings": [{
                "severity": "info", "title": "正常", "cause": "无",
                "evidence": "全部通过", "suggestion": "无需处理",
            }],
            "summary": "正常",
        }
        monkeypatch.setattr(printer_collector, "diagnose", lambda printer: dict(sample))
        resp = client.post(f"/api/v1/printers/{pid}/diagnose", headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["printer_id"] == pid
        assert data["printer_name"]
        assert data["findings"][0]["title"] == "正常"
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_status_event_dedup_and_mttr(client: TestClient):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    db = SessionLocal()
    try:
        printer = db.get(Printer, pid)
        healthy = {"status": "online", "last_error": None, "total_pages": 100}
        first = printer_history_service.record_event(db, printer, healthy, "poll")
        duplicate = printer_history_service.record_event(db, printer, dict(healthy), "poll")
        fault = printer_history_service.record_event(
            db, printer, {"status": "error", "last_error": "卡纸", "total_pages": 110}, "manual"
        )
        assert first is not None and duplicate is None and fault is not None
        assert fault.source == "manual"

        now = datetime.now()
        first.occurred_at = (now - timedelta(minutes=60)).isoformat(timespec="seconds")
        fault.occurred_at = (now - timedelta(minutes=50)).isoformat(timespec="seconds")
        db.add_all([
            PrinterStatusEvent(
                printer_id=pid, status="online", reason=None, total_pages=120,
                source="poll", occurred_at=(now - timedelta(minutes=35)).isoformat(timespec="seconds"),
            ),
            PrinterStatusEvent(
                printer_id=pid, status="offline", reason=None, total_pages=120,
                source="poll", occurred_at=(now - timedelta(minutes=20)).isoformat(timespec="seconds"),
            ),
        ])
        db.commit()

        report = printer_history_service.build_timeline(db, pid, days=1)
        stats = report["stats"]
        assert stats["fault_count"] == 2
        assert stats["mttr_minutes"] == 15.0
        assert stats["downtime_minutes"] == 35.0
        assert stats["availability_percent"] == 41.7
        assert report["episodes"][0]["duration_minutes"] == 15.0
        assert report["episodes"][0]["ended_at"] is not None
        assert report["episodes"][1]["ongoing"] is True
        assert len(report["stats"]["trend"]) == 2
    finally:
        db.close()
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_timeline_and_reliability_endpoints(client: TestClient):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        db = SessionLocal()
        try:
            now = datetime.now()
            db.add_all([
                PrinterStatusEvent(
                    printer_id=pid, status="error", reason="缺纸", total_pages=200,
                    source="poll", occurred_at=(now - timedelta(minutes=25)).isoformat(timespec="seconds"),
                ),
                PrinterStatusEvent(
                    printer_id=pid, status="online", reason=None, total_pages=205,
                    source="manual", occurred_at=(now - timedelta(minutes=15)).isoformat(timespec="seconds"),
                ),
            ])
            db.commit()
        finally:
            db.close()

        resp = client.get(f"/api/v1/printers/{pid}/timeline", headers=headers,
                          params={"days": 1})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(data["events"]) == 2
        assert data["stats"]["fault_count"] == 1
        assert data["stats"]["mttr_minutes"] == 10.0
        assert data["episodes"][0]["reason"] == "缺纸"

        overview = client.get("/api/v1/printers/reliability", headers=headers,
                              params={"days": 1})
        assert overview.status_code == 200, overview.text
        payload = overview.json()
        assert payload["summary"]["printer_count"] >= 1
        assert any(item["printer_id"] == pid for item in payload["items"])
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_alert_flapping_is_suppressed(client: TestClient, monkeypatch):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    calls: list[dict] = []

    def fake_post(url, json, timeout):
        calls.append(json)
        return type("R", (), {
            "status_code": 200, "content": b"{}",
            "json": lambda self: {"errcode": 0},
        })()

    try:
        monkeypatch.setattr(printer_alert_service.httpx, "post", fake_post)
        client.put("/api/v1/printers/settings", headers=headers, json={
            "enabled": True, "webhook_type": "wecom",
            "webhook_url": "https://example.invalid/hook",
            "require_confirmations": 2,
        })
        current = [{
            "status": "error", "toner_percent": 60, "drum_percent": None,
            "total_pages": 300, "error_codes": ["卡纸"], "last_error": "卡纸",
            "last_seen_at": "2026-01-01T00:00:00", "snmp_ok": True,
            "print_port_open": True,
        }]
        monkeypatch.setattr(
            printer_collector, "collect", lambda printer: dict(current[0])
        )
        assert client.post(f"/api/v1/printers/{pid}/refresh", headers=headers).status_code == 200
        assert calls == []  # 首次异常只进入待确认

        current[0] = {
            "status": "online", "toner_percent": 60, "drum_percent": None,
            "total_pages": 301, "error_codes": [], "last_error": None,
            "last_seen_at": "2026-01-01T00:00:01", "snmp_ok": True,
            "print_port_open": True,
        }
        assert client.post(f"/api/v1/printers/{pid}/refresh", headers=headers).status_code == 200
        assert calls == []  # 闪断在未达确认次数前恢复，不推送
        alerts = client.get("/api/v1/printers/alerts", headers=headers).json()
        related = [item for item in alerts["items"] if item["printer_id"] == pid]
        assert related and all(item["resolved_at"] for item in related)
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_manual_inspection_report(client: TestClient, monkeypatch):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        monkeypatch.setattr(printer_collector, "collect", lambda printer: {
            "status": "online", "toner_percent": 70, "drum_percent": 80,
            "total_pages": 400, "error_codes": [], "last_error": None,
            "last_seen_at": "2026-01-01T00:00:00", "snmp_ok": True,
            "print_port_open": True,
        })
        resp = client.post("/api/v1/printers/inspections/run", headers=headers)
        assert resp.status_code == 200, resp.text
        report = resp.json()
        assert report["trigger"] == "manual"
        assert report["total"] >= 1
        assert any(item["printer_id"] == pid for item in report["details"])
        assert "巡检" in report["summary"]

        listed = client.get("/api/v1/printers/inspections", headers=headers)
        assert listed.status_code == 200
        assert any(item["id"] == report["id"] for item in listed.json())
        detail = client.get(f"/api/v1/printers/inspections/{report['id']}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["id"] == report["id"]
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_ai_compatibility_analysis_normalizes_result(monkeypatch):
    class FakePrinter:
        ip = "192.0.2.30"
        snmp_community = "secret-community"
        snmp_timeout = 1.0
        oid_overrides = {}

    values = {
        printer_collector.OID_SYS_DESCR: "HP LaserJet MFP",
        printer_collector.OID_PRINTER_STATUS: "3",
    }
    monkeypatch.setattr(
        printer_collector, "snmp_get",
        lambda ip, oid, community, timeout: values.get(oid),
    )
    probe = printer_collector.probe_compatibility(FakePrinter())
    assert len(probe["probes"]) == len(printer_collector.COMPATIBILITY_OIDS)
    assert next(row for row in probe["probes"] if row["key"] == "sys_descr")["ok"] is True

    report = {
        "printer_id": 1, "printer_name": "测试打印机", "oid_overrides": {},
        "summary": "诊断完成", "findings": [], "sections": [],
    }
    captured: dict = {}

    def fake_assist(name, system_prompt, context, fallback):
        captured.update(context)
        return {
            "brand_guess": "HP LaserJet",
            "compatibility_score": "72",
            "summary": "可尝试标准 PrintMIB 覆盖",
            "findings": [{"title": "纸盒 OID 无响应", "detail": "见探测表", "severity": "error"}],
            "oid_suggestions": [
                {
                    "key": "total_pages", "oid": "1.3.6.1.2.1.43.10.2.1.4.1.1",
                    "reason": "验证标准计数器", "confidence": "high",
                },
                {"key": "bogus", "oid": "1.2.3", "reason": "应被丢弃"},
            ],
            "next_steps": ["先验证再应用"],
        }, "ai"

    monkeypatch.setattr(printer_ai_service.ai_service, "structured_assist", fake_assist)
    result = printer_ai_service.analyze(report, probe)
    assert result["source"] == "ai"
    assert result["compatibility_score"] == 72
    assert [item["key"] for item in result["oid_suggestions"]] == ["total_pages"]
    assert result["oid_suggestions"][0]["verified"] is False
    assert "snmp_community" not in captured["printer"]


def test_ai_diagnose_probe_and_apply_oid_endpoints(client: TestClient, monkeypatch):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        report = {
            "printer_id": pid, "printer_name": "测试打印机", "oid_overrides": {},
            "summary": "诊断完成", "findings": [], "sections": [],
        }
        probe = {"generated_at": "2026-01-01T00:00:00", "probes": []}
        monkeypatch.setattr(
            "app.services.printer_service.diagnose_printer", lambda db, printer_id: report
        )
        monkeypatch.setattr(
            printer_collector, "probe_compatibility", lambda printer: probe
        )
        monkeypatch.setattr(
            printer_ai_service.ai_service, "structured_assist",
            lambda name, system_prompt, context, fallback: ({
                "brand_guess": "HP", "compatibility_score": 80,
                "summary": "建议验证 OID",
                "findings": [],
                "oid_suggestions": [{
                    "key": "total_pages", "oid": "1.3.6.1.2.1.43.10.2.1.4.1.1",
                    "reason": "验证计数器", "confidence": "medium",
                }],
                "next_steps": ["验证后应用"],
            }, "ai"),
        )

        resp = client.post(f"/api/v1/printers/{pid}/ai-diagnose", headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "ai"
        assert data["oid_suggestions"][0]["key"] == "total_pages"

        monkeypatch.setattr(printer_collector, "probe_oid", lambda ip, oid, community, timeout: {
            "oid": oid, "value": "12345", "ok": True, "probed_at": "2026-01-01T00:00:00",
        })
        oid = "1.3.6.1.2.1.43.10.2.1.4.1.1"
        probed = client.post(f"/api/v1/printers/{pid}/probe-oid", headers=headers,
                             json={"oid": oid})
        assert probed.status_code == 200, probed.text
        assert probed.json()["value"] == "12345"

        applied = client.post(f"/api/v1/printers/{pid}/apply-oid", headers=headers,
                              json={"key": "total_pages", "oid": oid})
        assert applied.status_code == 200, applied.text
        assert applied.json()["oid_overrides"]["total_pages"] == oid
        assert client.post(f"/api/v1/printers/{pid}/apply-oid", headers=headers,
                           json={"key": "bogus", "oid": oid}).status_code >= 400
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_snmp_ber_roundtrip():
    """内置 SNMP v2c BER 编解码：OID 与整数/字符串值可正确往返。"""
    oid = "1.3.6.1.2.1.25.3.5.1.1.1"
    assert printer_collector._encode_oid(oid)[2] == 0x2B  # 1.3 合成首字节
    assert printer_collector._decode_oid(printer_collector._encode_oid(oid)[2:]) == oid

    varbind = printer_collector._tlv(0x30, printer_collector._encode_oid(oid)
                                     + printer_collector._encode_integer(3))
    pdu = printer_collector._tlv(0xA2, printer_collector._encode_integer(1)
                                 + printer_collector._encode_integer(0)
                                 + printer_collector._encode_integer(0)
                                 + printer_collector._tlv(0x30, varbind))
    message = printer_collector._tlv(0x30, printer_collector._encode_integer(1)
                                     + printer_collector._tlv(0x04, b"public") + pdu)
    assert printer_collector._snmp_response_value(message, oid) == "3"


def test_refresh_and_alert_dedup(client: TestClient, monkeypatch):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    calls: list[dict] = []
    try:
        snapshot = {
            "status": "error", "toner_percent": 8, "drum_percent": None,
            "total_pages": 100, "error_codes": ["卡纸"], "last_error": "卡纸",
            "last_seen_at": "2026-01-01T00:00:00", "snmp_ok": True, "print_port_open": True,
        }
        monkeypatch.setattr(printer_collector, "collect", lambda printer: dict(snapshot))

        def fake_post(url, json, timeout):
            calls.append(json)
            return type("R", (), {
                "status_code": 200,
                "content": b"{}",
                "json": lambda self: {"errcode": 0},
            })()

        monkeypatch.setattr(printer_alert_service.httpx, "post", fake_post)
        client.put("/api/v1/printers/settings", headers=headers, json={
            "enabled": True, "webhook_type": "wecom",
            "webhook_url": "https://example.invalid/hook", "dedup_minutes": 30,
        })
        first = client.post(f"/api/v1/printers/{pid}/refresh", headers=headers)
        assert first.status_code == 200
        second = client.post(f"/api/v1/printers/{pid}/refresh", headers=headers)
        assert second.status_code == 200
        assert len(calls) == 2  # 卡纸 + 碳粉低，两次内容不同均推送
        before = len(calls)
        client.post(f"/api/v1/printers/{pid}/refresh", headers=headers)
        assert len(calls) == before  # 重复告警不再推送

        alerts = client.get("/api/v1/printers/alerts", headers=headers).json()
        assert alerts["open_alerts"] >= 2
        alert_id = alerts["items"][0]["id"]
        assert client.post(f"/api/v1/printers/alerts/{alert_id}/resolve", headers=headers).status_code == 200
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_consumables_and_cost(client: TestClient):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        created = client.post(f"/api/v1/printers/{pid}/consumables", headers=headers, json={
            "name": "黑色碳粉", "kind": "toner", "model_no": "Q2612A",
            "capacity_pages": 2000, "life_percent": 40,
        })
        assert created.status_code == 200, created.text
        cid = created.json()["id"]

        changed = client.post(f"/api/v1/printers/{pid}/consumables/changes", headers=headers, json={
            "consumable_id": cid, "consumable_name": "黑色碳粉",
            "pages_at_change": 5000, "quantity": 1, "unit_cost": 120.0,
        })
        assert changed.status_code == 200, changed.text

        cost = client.get(f"/api/v1/printers/{pid}/cost", headers=headers)
        assert cost.status_code == 200
        data = cost.json()
        assert data["change_count"] >= 1
        assert data["consumable_cost"] >= 120
        assert client.delete(f"/api/v1/printers/{pid}/consumables/{cid}", headers=headers).status_code == 200
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_test_print_success_path(client: TestClient, monkeypatch):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        sent: list[int] = []
        monkeypatch.setattr(printer_collector, "send_test_page", lambda printer: sent.append(printer.id))
        # 禁止 API 内部追踪线程与测试争用同一个 mock 状态
        class _NoThread:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                pass

        monkeypatch.setattr("app.api.v1.printers.threading.Thread", _NoThread)
        monkeypatch.setattr(printer_collector, "collect", lambda printer: {
            "status": "online", "toner_percent": None, "drum_percent": None,
            "total_pages": 1, "error_codes": [], "last_error": None,
            "last_seen_at": None, "snmp_ok": True, "print_port_open": True,
        })
        monkeypatch.setattr("app.services.printer_service.time.sleep", lambda seconds: None)

        started = client.post(f"/api/v1/printers/{pid}/test-print", headers=headers)
        assert started.status_code == 200, started.text
        rid = started.json()["id"]
        assert sent == [pid]

        from app.services import printer_service
        record = printer_service.track_test_print(pid, rid, timeout_seconds=10)
        assert record.status == "success"
        assert record.pages_after == 1
        assert "测试打印成功" in record.message

        records = client.get("/api/v1/printers/test-prints", headers=headers,
                             params={"printer_id": pid}).json()
        assert any(item["id"] == rid and item["status"] == "success" for item in records)
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_driver_upload_and_self_service(client: TestClient):
    headers = _auth(client)
    pid = _create_printer(client, headers)
    try:
        upload = client.post(
            "/api/v1/printers/drivers/upload", headers=headers,
            data={"name": "HP Universal", "brand": "HP", "model": "LaserJet"},
            files={"file": ("hp.zip", b"PK\x03\x04driver", "application/zip")},
        )
        assert upload.status_code == 200, upload.text
        driver_id = upload.json()["id"]
        assert client.post(f"/api/v1/printers/{pid}/bind-driver", headers=headers,
                           json={"driver_id": driver_id}).status_code == 200

        download = client.get(f"/api/v1/printers/drivers/{driver_id}/download", headers=headers)
        assert download.status_code == 200
        assert download.content.startswith(b"PK")

        package = client.get(f"/api/v1/printers/{pid}/config-package", headers=headers)
        assert package.status_code == 200
        assert "Add-PrinterPort" in package.text

        qr = client.get(f"/api/v1/printers/{pid}/qrcode", headers=headers)
        assert qr.status_code == 200
        assert qr.headers["content-type"].startswith("image/svg+xml")

        public = client.get(f"/api/v1/public/printers/{pid}")
        assert public.status_code == 200
        assert "admin_password" not in public.json()
        assert public.json()["driver"]["id"] == driver_id

        assert client.delete(f"/api/v1/printers/drivers/{driver_id}", headers=headers).status_code == 200
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_pjl_password_encrypted_and_not_exposed(client: TestClient):
    """PJL 作业密码加密入库，接口只回传是否已设置，不回传明文/密文。"""
    headers = _auth(client)
    plaintext = "MyPjl#2026"
    resp = client.post("/api/v1/printers", headers=headers, json={
        "code": _unique("PRN"), "name": _unique("PJLPWD"), "ip": "192.0.2.71",
        "pjl_password": plaintext,
    })
    assert resp.status_code == 200, resp.text
    pid = resp.json()["id"]
    try:
        # 列表与详情都不得出现明文或密文列，只给标志
        listed = client.get("/api/v1/printers", headers=headers).json()
        list_item = next(item for item in listed if item["id"] == pid)
        for data in (
            resp.json(),
            client.get(f"/api/v1/printers/{pid}", headers=headers).json(),
            list_item,
        ):
            assert data.get("has_pjl_password") is True
            assert "pjl_password" not in data
            assert "pjl_password_cipher" not in data
            assert plaintext not in str(data)

        # 数据库里只存密文，不存明文
        with SessionLocal() as db:
            row = db.get(Printer, pid)
            assert row.pjl_password_cipher
            assert row.pjl_password_nonce
            assert row.pjl_password_key_source
            assert plaintext not in (row.pjl_password_cipher or "")

        # 传空串清除密码
        cleared = client.put(f"/api/v1/printers/{pid}", headers=headers,
                             json={"pjl_password": ""})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["has_pjl_password"] is False
        with SessionLocal() as db:
            row = db.get(Printer, pid)
            assert row.pjl_password_cipher is None
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_clear_jobs_with_pjl_password(client: TestClient, monkeypatch):
    """清队列时若配置了 PJL 密码，PJL 指令须携带作业密码。"""
    headers = _auth(client)
    pid = _create_printer(client, headers, ip="192.0.2.72")
    sent: list[bytes] = []
    monkeypatch.setattr(printer_collector, "_socket_send",
                        lambda ip, port, payload, timeout=3.0: sent.append(payload))
    try:
        # 未配置密码：不带密码行
        plain = client.post(f"/api/v1/printers/{pid}/clear-jobs", headers=headers)
        assert plain.status_code == 200, plain.text
        assert plain.json()["ok"] is True
        assert b"PASSWORD" not in sent[-1]

        # 配置密码后：PJL 指令带作业密码
        client.put(f"/api/v1/printers/{pid}", headers=headers, json={"pjl_password": "secret123"})
        withpwd = client.post(f"/api/v1/printers/{pid}/clear-jobs", headers=headers)
        assert withpwd.status_code == 200, withpwd.text
        assert b'@PJL JOB PASSWORD="secret123"' in sent[-1]
        assert "含作业密码" in withpwd.json()["message"]
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def test_pjl_password_line_security(monkeypatch):
    """PJL 密码行：转义引号/反斜杠，拒绝换行控制字符与超长。"""
    line = printer_collector._pjl_password_line('a"b\\c')
    assert line == b'@PJL JOB PASSWORD="a\\"b\\\\c"\r\n'
    assert printer_collector._pjl_password_line(None) == b""
    assert printer_collector._pjl_password_line("   ") == b""
    for bad in ("line\njob", "esc\x1b", "ctrl\x01", "x" * 129):
        try:
            printer_collector._pjl_password_line(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"非法 PJL 密码应被拒绝：{bad!r}")


def _ipp_attr(tag: int, name: str, value: bytes) -> bytes:
    name_b = name.encode("utf-8")
    return bytes([tag]) + len(name_b).to_bytes(2, "big") + name_b + len(value).to_bytes(2, "big") + value


def _ipp_response(jobs: list[list[tuple[int, str, bytes]]], status: int = 0) -> bytes:
    import struct
    body = bytearray(b"\x01\x01" + struct.pack(">H", status) + struct.pack(">I", 1))
    body.append(0x01)  # operation attributes
    for attrs in jobs:
        body.append(0x02)  # job attributes group
        for tag, name, value in attrs:
            body += _ipp_attr(tag, name, value)
    body.append(0x03)
    return bytes(body)


def test_ipp_get_jobs_request():
    """IPP Get-Jobs 请求构造：报文与 pyipp/RFC 8011 对齐。"""
    import struct
    body = printer_ipp.build_get_jobs_request("ipp://192.0.2.80:631/ipp/print", request_id=7)
    assert body[:2] == b"\x02\x00"  # IPP 2.0
    assert struct.unpack(">H", body[2:4])[0] == 0x000A  # Get-Jobs（0x0002 是 Print-Job）
    assert struct.unpack(">I", body[4:8])[0] == 7
    assert b"printer-uri" in body and b"ipp://192.0.2.80:631/ipp/print" in body
    assert b"requesting-user-name" in body
    assert b"which-jobs" in body and b"not-completed" in body
    assert b"\x48\x00\x1battributes-natural-language\x00\x05en-US" in body  # 0x48 naturalLanguage
    assert body[-1] == 0x03


def test_ipp_parse_jobs_and_format():
    """解析多作业响应并映射为中文状态；name-length=0 追加值语义正确。"""
    import struct
    attrs_job1 = [
        (0x21, "job-id", struct.pack(">I", 42)),
        (0x42, "job-name", "月度报告.pdf".encode("utf-8")),
        (0x23, "job-state", struct.pack(">I", 5)),  # processing
        (0x44, "job-state-reasons", b"job-printing"),
        (0x21, "job-media-sheets-completed", struct.pack(">I", 3)),
        (0x42, "job-originating-user-name", b"zhangsan"),
    ]
    attrs_job2 = [
        (0x21, "job-id", struct.pack(">I", 43)),
        (0x42, "job-name", b"scan.pdf"),
        (0x23, "job-state", struct.pack(">I", 3)),  # pending
    ]
    parsed = printer_ipp.parse_get_jobs_response(_ipp_response([attrs_job1, attrs_job2]))
    assert parsed["status"] == 0
    assert len(parsed["jobs"]) == 2
    j1 = printer_ipp._format_job(parsed["jobs"][0])
    assert j1["job_id"] == 42
    assert j1["name"] == "月度报告.pdf"
    assert j1["state"] == "打印中"
    assert j1["state_code"] == 5
    assert j1["user"] == "zhangsan"
    assert j1["pages"] == 3
    j2 = printer_ipp._format_job(parsed["jobs"][1])
    assert j2["state"] == "待处理"
    assert j2["pages"] is None


def test_queue_endpoint(client: TestClient, monkeypatch):
    """查看队列 API：支持时返回作业列表，不支持时返回友好提示。"""
    import struct
    headers = _auth(client)
    pid = _create_printer(client, headers, ip="192.0.2.81")
    try:
        attrs = [
            (0x21, "job-id", struct.pack(">I", 9)),
            (0x42, "job-name", b"queue-test.pdf"),
            (0x23, "job-state", struct.pack(">I", 5)),
        ]
        monkeypatch.setattr(printer_ipp, "_ipp_request",
                            lambda ip, port, path, body, timeout: _ipp_response([attrs]))
        resp = client.get(f"/api/v1/printers/{pid}/queue", headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["printer_id"] == pid
        assert data["supported"] is True
        assert len(data["jobs"]) == 1
        assert data["jobs"][0]["name"] == "queue-test.pdf"
        assert data["jobs"][0]["state"] == "打印中"
        assert data["queried_at"]

        # IPP 不可达：supported=False，jobs 为空
        def boom(*a, **k):
            raise OSError("unreachable")
        monkeypatch.setattr(printer_ipp, "_ipp_request", boom)
        resp2 = client.get(f"/api/v1/printers/{pid}/queue", headers=headers)
        assert resp2.status_code == 200
        assert resp2.json()["supported"] is False
        assert resp2.json()["jobs"] == []
    finally:
        assert client.delete(f"/api/v1/printers/{pid}", headers=headers).status_code == 200


def _ipp_response_full(status: int = 0, operation=None, printer=None, jobs=None) -> bytes:
    """构造含 operation / printer / job 组的完整 IPP 响应。"""
    import struct
    body = bytearray(b"\x01\x01" + struct.pack(">H", status) + struct.pack(">I", 1))
    for group_tag, attrs in ((0x01, operation), (0x04, printer)):
        if attrs:
            body.append(group_tag)
            for tag, name, value in attrs:
                body += _ipp_attr(tag, name, value)
    for job_attrs in (jobs or []):
        body.append(0x02)
        for tag, name, value in job_attrs:
            body += _ipp_attr(tag, name, value)
    body.append(0x03)
    return bytes(body)


def test_ipp_request_matches_pyipp_format():
    """请求格式与 pyipp 对齐：无 limit、带 requested-attributes，另有 Get-Printer-Attributes。"""
    import struct
    uri = "ipp://192.168.19.222:631/ipp/print"
    jobs_body = printer_ipp.build_get_jobs_request(uri, request_id=3)
    assert struct.unpack(">H", jobs_body[2:4])[0] == 0x000A
    assert b"limit" not in jobs_body
    assert b"requested-attributes" in jobs_body
    assert b"job-impressions-completed" in jobs_body
    assert b"which-jobs" in jobs_body and b"not-completed" in jobs_body
    assert jobs_body[-1] == 0x03

    minimal = printer_ipp.build_get_jobs_request(uri, minimal=True)
    assert b"requested-attributes" not in minimal and b"which-jobs" in minimal

    pa_body = printer_ipp.build_get_printer_attributes_request(uri, request_id=4)
    assert struct.unpack(">H", pa_body[2:4])[0] == 0x000B
    assert b"printer-state" in pa_body and b"queued-job-count" in pa_body
    assert b"printer-state-message" not in pa_body  # 部分固件不支持


def test_ipp_printer_attributes_and_fallback(monkeypatch):
    """解析 Get-Printer-Attributes 状态；带 requested-attributes 被拒时回退最简请求。"""
    import struct
    printer_attrs = [
        (0x42, "printer-name", "总部打印机".encode("utf-8")),
        (0x23, "printer-state", struct.pack(">I", 4)),
        (0x44, "printer-state-reasons", b"none"),
        (0x21, "queued-job-count", struct.pack(">I", 2)),
        (0x22, "printer-is-accepting-jobs", b"\x01"),
    ]
    pa_resp = _ipp_response_full(printer=printer_attrs)
    parsed = printer_ipp.parse_printer_attributes_response(pa_resp)
    assert parsed["status"] == 0
    info = printer_ipp._format_printer(parsed["printer"])
    assert info["printer_name"] == "总部打印机"
    assert info["printer_state"] == 4
    assert info["printer_state_text"] == "打印中"
    assert info["queued_count"] == 2
    assert info["accepting_jobs"] is True
    assert info["warnings"] == ""

    # 作业使用 job-impressions-completed 作为已打印页数
    job_attrs = [
        (0x21, "job-id", struct.pack(">I", 11)),
        (0x42, "job-name", b"report.pdf"),
        (0x23, "job-state", struct.pack(">I", 5)),
        (0x21, "job-impressions-completed", struct.pack(">I", 7)),
    ]
    jobs_resp = _ipp_response_full(jobs=[job_attrs])
    j = printer_ipp._format_job(printer_ipp.parse_get_jobs_response(jobs_resp)["jobs"][0])
    assert j["pages"] == 7 and j["state"] == "打印中"

    # 带 requested-attributes -> 0x0401 bad-request；回退最简请求成功
    calls = []

    def fake_request(ip, port, path, body, timeout):
        calls.append(body)
        if b"requested-attributes" in body and b"printer-state" not in body:
            return _ipp_response_full(status=0x0401)
        if b"printer-state" in body:
            return pa_resp
        return jobs_resp

    monkeypatch.setattr(printer_ipp, "_ipp_request", fake_request)
    result = printer_ipp.get_jobs("192.168.19.222")
    assert result["supported"] is True
    assert len(result["jobs"]) == 1
    assert result["printer"]["printer_name"] == "总部打印机"
    assert result["printer"]["queued_count"] == 2
    assert len(calls) >= 3  # Get-Printer-Attributes + 带属性 Get-Jobs + 最简 Get-Jobs
