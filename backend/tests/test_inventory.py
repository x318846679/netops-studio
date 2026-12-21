"""IT 物资出入库管理测试（内部 IT 自用轻量版）。

覆盖范围：物料分类与物料主数据 CRUD、出入库流水登记与库存推导、
最低库存拦截、低库存与超储告警、借用借出与归还、逾期识别、
流水纠错删除保护、库存总览统计与审计日志。

刻意不覆盖（已从本模块移除的企业级能力）：仓库—库位两级结构、
序列号一物一码、领用审批流转、周期盘点、ABC 分类与 ROP 再订货建议、
移动加权平均成本。
"""
from __future__ import annotations

from itertools import count

from fastapi.testclient import TestClient


_seq = count(1)


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{next(_seq)}"


def _create_material(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    payload = {
        "code": _unique("MAT").upper(),
        "name": "测试物料",
        "unit": "台",
        "unit_price": 100,
        "safety_stock": 0,
        "min_stock": 0,
        "max_stock": 0,
    }
    payload.update(overrides)
    resp = client.post("/api/v1/inventory/materials", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _inbound(client: TestClient, headers: dict[str, str], material_id: int, quantity: float,
             **extra) -> dict:
    payload = {
        "movement_type": "purchase_in",
        "material_id": material_id,
        "quantity": quantity,
    }
    payload.update(extra)
    resp = client.post("/api/v1/inventory/movements", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _stock_of(client: TestClient, headers: dict[str, str], code: str) -> dict:
    rows = client.get("/api/v1/inventory/stock", headers=headers,
                      params={"keyword": code}).json()
    assert len(rows) == 1, rows
    return rows[0]


# ---------- 物料分类 ----------

def test_material_category_crud(client: TestClient):
    headers = _auth(client)
    code = _unique("CAT").upper()
    created = client.post("/api/v1/inventory/categories", headers=headers,
                          json={"code": code, "name": "测试分类", "sort_order": 5})
    assert created.status_code == 200, created.text
    cat = created.json()
    assert cat["code"] == code
    assert cat["name"] == "测试分类"

    # 编码重复应被拒绝
    dup = client.post("/api/v1/inventory/categories", headers=headers,
                      json={"code": code, "name": "重复分类"})
    assert dup.status_code == 409, dup.text

    updated = client.put(f"/api/v1/inventory/categories/{cat['id']}", headers=headers,
                         json={"name": "测试分类改"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "测试分类改"

    listed = client.get("/api/v1/inventory/categories", headers=headers).json()
    assert any(row["id"] == cat["id"] for row in listed)

    assert client.delete(f"/api/v1/inventory/categories/{cat['id']}", headers=headers).status_code == 200


def test_category_delete_blocked_by_material(client: TestClient):
    headers = _auth(client)
    cat = client.post("/api/v1/inventory/categories", headers=headers,
                      json={"code": _unique("CAT").upper(), "name": "占用分类"}).json()
    _create_material(client, headers, category_id=cat["id"])
    resp = client.delete(f"/api/v1/inventory/categories/{cat['id']}", headers=headers)
    assert resp.status_code == 409, resp.text


def test_category_material_count_in_list(client: TestClient):
    headers = _auth(client)
    cat = client.post("/api/v1/inventory/categories", headers=headers,
                      json={"code": _unique("CAT").upper(), "name": "计数分类"}).json()
    _create_material(client, headers, category_id=cat["id"])
    rows = client.get("/api/v1/inventory/categories", headers=headers).json()
    hit = [r for r in rows if r["id"] == cat["id"]][0]
    assert hit["material_count"] == 1


# ---------- 物料主数据 ----------

def test_material_crud_and_duplicate_code(client: TestClient):
    headers = _auth(client)
    code = _unique("MAT").upper()
    material = _create_material(client, headers, code=code, name="万兆交换机",
                                spec="S5720-28X", safety_stock=3, min_stock=1)
    assert material["code"] == code
    assert material["safety_stock"] == 3
    assert material["min_stock"] == 1

    dup = client.post("/api/v1/inventory/materials", headers=headers,
                      json={"code": code, "name": "重复物料"})
    assert dup.status_code == 409, dup.text

    listed = client.get("/api/v1/inventory/materials", headers=headers,
                        params={"keyword": code}).json()
    assert len(listed) == 1
    assert listed[0]["name"] == "万兆交换机"

    updated = client.put(f"/api/v1/inventory/materials/{material['id']}", headers=headers,
                         json={"safety_stock": 9})
    assert updated.status_code == 200, updated.text
    assert updated.json()["safety_stock"] == 9


def test_material_disabled_blocks_movement(client: TestClient):
    """停用物料不可再出入库。"""
    headers = _auth(client)
    material = _create_material(client, headers)
    client.put(f"/api/v1/inventory/materials/{material['id']}", headers=headers,
               json={"enabled": False})

    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "purchase_in", "material_id": material["id"], "quantity": 1,
    })
    assert resp.status_code == 409, resp.text
    assert "停用" in resp.json()["message"]


def test_material_delete_blocked_by_stock(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 3)
    resp = client.delete(f"/api/v1/inventory/materials/{material['id']}", headers=headers)
    assert resp.status_code == 409, resp.text
    assert "库存" in resp.json()["message"]


def test_material_delete_allowed_when_empty(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    resp = client.delete(f"/api/v1/inventory/materials/{material['id']}", headers=headers)
    assert resp.status_code == 200, resp.text


# ---------- 出入库与库存推导 ----------

def test_inbound_creates_stock_from_ledger(client: TestClient):
    """入库后库存 = Σ入 − Σ出，且按物料聚合为一行。"""
    headers = _auth(client)
    material = _create_material(client, headers, unit_price=100)

    movement = _inbound(client, headers, material["id"], 10)
    assert movement["direction"] == "in"
    assert movement["movement_type"] == "purchase_in"
    assert movement["doc_no"].startswith("IN")
    assert movement["quantity"] == 10
    assert movement["amount"] == 1000

    stock = _stock_of(client, headers, material["code"])
    assert stock["quantity"] == 10
    assert stock["total_value"] == 1000
    assert stock["status_label"] == "正常"


def test_outbound_reduces_stock(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 10)

    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "issue_out", "material_id": material["id"], "quantity": 4,
        "receiver": "李四", "department": "网络部",
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["direction"] == "out"
    assert resp.json()["receiver"] == "李四"

    stock = _stock_of(client, headers, material["code"])
    assert stock["quantity"] == 6


def test_return_inbound_increases_stock(client: TestClient):
    """退料入库同样计入库存。"""
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 10)
    _inbound(client, headers, material["id"], 5, movement_type="return_in")

    stock = _stock_of(client, headers, material["code"])
    assert stock["quantity"] == 15


def test_outbound_blocked_when_insufficient(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 3)

    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "issue_out", "material_id": material["id"], "quantity": 5,
    })
    assert resp.status_code == 409, resp.text
    assert "库存不足" in resp.json()["message"]


def test_outbound_blocked_by_min_stock(client: TestClient):
    """低于最低库存时应拦截出库（对齐 WMS 的 min stock 控制）。"""
    headers = _auth(client)
    material = _create_material(client, headers, min_stock=5)
    _inbound(client, headers, material["id"], 6)

    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "issue_out", "material_id": material["id"], "quantity": 2,
    })
    assert resp.status_code == 409, resp.text
    assert "最低库存" in resp.json()["message"]


def test_scrap_out_allowed_within_stock(client: TestClient):
    """报废出库同样受库存校验。"""
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 4)

    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "scrap_out", "material_id": material["id"], "quantity": 1,
        "remark": "电源风扇损坏",
    })
    assert resp.status_code == 200, resp.text
    assert _stock_of(client, headers, material["code"])["quantity"] == 3


def test_movement_quantity_must_be_positive(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "purchase_in", "material_id": material["id"], "quantity": 0,
    })
    assert resp.status_code == 422, resp.text


def test_unknown_movement_type_rejected(client: TestClient):
    """已移除的盘点调整 / 调拨类型不应能通过接口登记。"""
    headers = _auth(client)
    material = _create_material(client, headers)
    resp = client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "adjust", "material_id": material["id"], "quantity": 1,
    })
    assert resp.status_code == 422, resp.text


# ---------- 库存告警 ----------

def test_low_stock_flag(client: TestClient):
    """低于安全库存时标记 low。"""
    headers = _auth(client)
    material = _create_material(client, headers, safety_stock=5)
    _inbound(client, headers, material["id"], 2)

    stock = _stock_of(client, headers, material["code"])
    assert stock["stock_status"] == "low"
    assert stock["status_label"] == "低于安全库存"


def test_below_min_stock_flag(client: TestClient):
    """低于最低库存时标记 below_min（优先级高于低库存）。"""
    headers = _auth(client)
    material = _create_material(client, headers, safety_stock=5, min_stock=3)
    _inbound(client, headers, material["id"], 1)

    stock = _stock_of(client, headers, material["code"])
    assert stock["stock_status"] == "below_min"
    assert stock["status_label"] == "低于最低库存"


def test_over_stock_flag(client: TestClient):
    """超过最大库存时标记 over。"""
    headers = _auth(client)
    material = _create_material(client, headers, max_stock=5)
    _inbound(client, headers, material["id"], 8)

    stock = _stock_of(client, headers, material["code"])
    assert stock["stock_status"] == "over"
    assert stock["status_label"] == "超出最大库存"


def test_stock_filter_by_status(client: TestClient):
    headers = _auth(client)
    low = _create_material(client, headers, safety_stock=5)
    _inbound(client, headers, low["id"], 1)
    normal = _create_material(client, headers)
    _inbound(client, headers, normal["id"], 3)

    rows = client.get("/api/v1/inventory/stock", headers=headers,
                      params={"stock_status": "low"}).json()
    codes = {row["material_code"] for row in rows}
    assert low["code"] in codes
    assert normal["code"] not in codes


# ---------- 借用与归还 ----------

def test_loan_and_return(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 3)

    loan = client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 1, "borrower": "赵六",
        "department": "运维部", "notes": "外出维修",
    })
    assert loan.status_code == 200, loan.text
    row = loan.json()
    assert row["status"] == "active"
    assert row["doc_no"].startswith("LN")
    assert row["material_code"] == material["code"]

    # 借出即扣库存
    assert _stock_of(client, headers, material["code"])["quantity"] == 2

    # 借用应留下 loan_out 流水
    moves = client.get("/api/v1/inventory/movements", headers=headers,
                       params={"material_id": material["id"]}).json()
    assert any(m["movement_type"] == "loan_out" for m in moves)

    returned = client.post(f"/api/v1/inventory/loans/{row['id']}/return", headers=headers,
                           json={"remark": "已归还"})
    assert returned.status_code == 200, returned.text
    assert returned.json()["status"] == "returned"

    # 归还回冲入库，库存恢复
    assert _stock_of(client, headers, material["code"])["quantity"] == 3
    moves = client.get("/api/v1/inventory/movements", headers=headers,
                       params={"material_id": material["id"]}).json()
    assert any(m["movement_type"] == "loan_return" for m in moves)


def test_loan_blocked_when_insufficient(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 1)

    resp = client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 3, "borrower": "赵六",
    })
    assert resp.status_code == 409, resp.text
    assert "库存不足" in resp.json()["message"]


def test_loan_overdue_detected(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 5)

    resp = client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 1, "borrower": "赵六",
        "due_at": "2020-01-01T00:00:00",
    })
    assert resp.status_code == 200, resp.text
    loan_id = resp.json()["id"]

    listed = client.get("/api/v1/inventory/loans", headers=headers).json()
    overdue = [row for row in listed if row["id"] == loan_id][0]
    assert overdue["status"] == "overdue"
    assert overdue["overdue_days"] > 0


def test_loan_return_blocked_when_already_returned(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 5)

    loan = client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 1, "borrower": "赵六",
    }).json()
    client.post(f"/api/v1/inventory/loans/{loan['id']}/return", headers=headers, json={})
    resp = client.post(f"/api/v1/inventory/loans/{loan['id']}/return", headers=headers, json={})
    assert resp.status_code == 409, resp.text


def test_loan_filter_by_status(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 5)
    loan = client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 1, "borrower": "周八",
    }).json()

    active = client.get("/api/v1/inventory/loans", headers=headers,
                        params={"status": "active"}).json()
    assert any(row["id"] == loan["id"] for row in active)

    returned = client.get("/api/v1/inventory/loans", headers=headers,
                          params={"status": "returned"}).json()
    assert all(row["id"] != loan["id"] for row in returned)


# ---------- 流水纠错 ----------

def test_movement_delete_restores_stock(client: TestClient):
    """删除误登记的入库流水后，库存应相应回退。"""
    headers = _auth(client)
    material = _create_material(client, headers)
    movement = _inbound(client, headers, material["id"], 5)
    assert _stock_of(client, headers, material["code"])["quantity"] == 5

    resp = client.delete(f"/api/v1/inventory/movements/{movement['id']}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert _stock_of(client, headers, material["code"])["quantity"] == 0


def test_loan_movement_cannot_be_deleted(client: TestClient):
    """借用产生的流水不允许单独删除（应通过归还处理）。"""
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 5)
    client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 1, "borrower": "赵六",
    })

    moves = client.get("/api/v1/inventory/movements", headers=headers,
                       params={"material_id": material["id"]}).json()
    loan_move = [m for m in moves if m["movement_type"] == "loan_out"][0]
    resp = client.delete(f"/api/v1/inventory/movements/{loan_move['id']}", headers=headers)
    assert resp.status_code == 409, resp.text
    assert "借用" in resp.json()["message"]


def test_movement_list_filters(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 5)
    client.post("/api/v1/inventory/movements", headers=headers, json={
        "movement_type": "issue_out", "material_id": material["id"], "quantity": 1,
    })

    inbound = client.get("/api/v1/inventory/movements", headers=headers,
                         params={"direction": "in"}).json()
    assert all(m["direction"] == "in" for m in inbound)
    assert any(m["material_id"] == material["id"] for m in inbound)

    outbound = client.get("/api/v1/inventory/movements", headers=headers,
                          params={"direction": "out"}).json()
    assert all(m["direction"] == "out" for m in outbound)


# ---------- 库存总览 ----------

def test_summary_counts(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers, unit_price=200)
    _inbound(client, headers, material["id"], 5, unit_price=200)

    summary = client.get("/api/v1/inventory/summary", headers=headers).json()
    assert summary["material_count"] >= 1
    assert summary["total_value"] > 0
    assert summary["inbound_count_30d"] >= 5
    assert summary["outbound_count_30d"] >= 0


def test_summary_counts_loans(client: TestClient):
    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 5)
    client.post("/api/v1/inventory/loans", headers=headers, json={
        "material_id": material["id"], "quantity": 1, "borrower": "孙七",
    })

    summary = client.get("/api/v1/inventory/summary", headers=headers).json()
    assert summary["active_loan_count"] >= 1
    assert summary["overdue_loan_count"] >= 0


# ---------- 权限与审计 ----------

def test_inventory_requires_auth(client: TestClient):
    resp = client.get("/api/v1/inventory/summary")
    assert resp.status_code == 401, resp.text


def test_movement_writes_audit_log(client: TestClient, db_session):
    from sqlalchemy import select

    from app.models.network import AuditLog

    headers = _auth(client)
    material = _create_material(client, headers)
    _inbound(client, headers, material["id"], 1)

    entries = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "inventory.movement.create")
    ).all()
    assert entries, "出入库应写入审计日志"
    assert entries[-1].target_type == "stock_movement"


# ---------- AI 辅助 ----------

def test_ai_parse_movement_falls_back_to_rule(client: TestClient):
    headers = _auth(client)
    resp = client.post(
        "/api/v1/inventory/ai/parse-movement",
        headers=headers,
        json={"text": "采购 3 个测试物料，单价 12.5", "direction": "in"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "rule"
    assert data["movement_type"] in ("purchase_in", "return_in")
    assert data["quantity"] == 3
    assert data["unit_price"] == 12.5


def test_ai_parse_movement_uses_model_when_enabled(client: TestClient, monkeypatch):
    import json

    from app.services import ai_service

    headers = _auth(client)
    material = _create_material(client, headers, name="AI解析交换机")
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
                "movement_type": "purchase_in",
                "material_id": material["id"],
                "quantity": 7,
                "unit_price": 88.5,
                "handler": "张三",
                "confidence": 0.9,
                "explanation": "识别到采购入库",
            }),
            None,
        ),
    )

    resp = client.post(
        "/api/v1/inventory/ai/parse-movement",
        headers=headers,
        json={"text": "张三采购 7 台 AI解析交换机，单价 88.5", "direction": "in"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "ai"
    assert data["material_id"] == material["id"]
    assert data["quantity"] == 7
    assert data["unit_price"] == 88.5
    assert data["handler"] == "张三"


def test_ai_parse_movement_suggests_new_material(client: TestClient, monkeypatch):
    """物料清单没有匹配时，解析结果可携带新物料编码/名称供用户确认新建。"""
    import json

    from app.services import ai_service

    headers = _auth(client)
    code = _unique("AI-NEW").upper()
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
                "movement_type": "purchase_in",
                "material_id": None,
                "material_code": code,
                "material_name": "AI新物料交换机",
                "quantity": 2,
                "unit_price": 66,
                "confidence": 0.8,
                "explanation": "未匹配已有物料，建议新建",
            }),
            None,
        ),
    )

    resp = client.post(
        "/api/v1/inventory/ai/parse-movement",
        headers=headers,
        json={"text": "采购 2 台 AI新物料交换机，单价 66", "direction": "in"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["source"] == "ai"
    assert data["material_id"] is None
    assert data["material_code"] == code
    assert data["material_name"] == "AI新物料交换机"
    assert data["quantity"] == 2


def test_bulk_manifest_parser_handles_spaces_and_blank_spec():
    """兼容制表符、连续空格、空规格与末尾单位/标点。"""
    from app.services import inventory_service

    text = (
        "粉盒\t惠普M455，红\t3\n"
        "投屏器\t\t1\n"
        "电话机  品牌步步高，型号HCD159，黑色 5\n"
        "USB延长线 绿联；20厘米；公对母； 2\n"
    )
    rows = inventory_service._parse_bulk_rows(text)
    assert len(rows) == 4
    assert rows[0][:3] == ("粉盒", "惠普M455，红", 3)
    assert rows[1][:3] == ("投屏器", None, 1)
    assert rows[2][:3] == ("电话机", "品牌步步高，型号HCD159，黑色", 5)
    assert rows[3][:3] == ("USB延长线", "绿联；20厘米；公对母；", 2)


def test_inventory_bulk_inbound_merges_rows_and_keeps_zero_stock_material(client: TestClient):
    """批量清单：重复名称+规格合并数量，0 数量只建物料不生成流水。"""
    headers = _auth(client)
    suffix = _unique("BULK")
    text = (
        "请新建物料和入库：\n"
        f"粉盒\t惠普M455 红 {suffix}\t3\n"
        f"粉盒\t惠普M455 红 {suffix}\t2\n"
        f"交换机\tS1730S {suffix}\t1\n"
        f"网线\t六类 {suffix}\t0\n"
    )
    items: list[dict] = []
    try:
        resp = client.post(
            "/api/v1/inventory/ai/bulk-inbound", headers=headers, json={"text": text}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        items = data["items"]
        assert data["rows"] == 4
        assert data["materials_created"] == 3
        assert data["movements_created"] == 2
        assert data["total_quantity"] == 6
        assert data["skipped"] == 0

        first = next(item for item in items if item["material_name"] == "粉盒")
        assert first["quantity"] == 5
        assert first["movement_id"] is not None
        zero = next(item for item in items if item["material_name"] == "网线")
        assert zero["quantity"] == 0
        assert zero["movement_id"] is None

        stock = client.get(
            "/api/v1/inventory/stock", headers=headers, params={"keyword": suffix}
        )
        assert stock.status_code == 200, stock.text
        quantities = {row["material_id"]: row["quantity"] for row in stock.json()}
        assert quantities[first["material_id"]] == 5
        assert quantities[zero["material_id"]] == 0
    finally:
        for item in items:
            if item["movement_id"]:
                client.delete(
                    f"/api/v1/inventory/movements/{item['movement_id']}", headers=headers
                )
            client.delete(
                f"/api/v1/inventory/materials/{item['material_id']}", headers=headers
            )


def test_ai_chat_bulk_manifest_uses_local_fast_path(client: TestClient):
    """AI 对话收到多行物资清单时绕过模型，直接执行批量建账入库。"""
    headers = _auth(client)
    suffix = _unique("BULKAI")
    text = (
        "请新建物料和入库：\n"
        f"内存条\t金士顿 DDR4 16G {suffix}\t2\n"
        f"固态硬盘\t致钛 500G {suffix}\t1\n"
        f"HDMI线\t绿联 2米 {suffix}\t0\n"
    )
    try:
        resp = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={"question": text, "module": "inventory", "allow_write": True},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["model"] == "rule-bulk"
        assert "批量登记完成" in data["answer"]
        assert data["operations"][0]["tool"] == "inventory_bulk_inbound"
        assert data["operations"][0]["status"] == "success"
    finally:
        materials = client.get(
            "/api/v1/inventory/materials", headers=headers, params={"keyword": suffix}
        ).json()
        for material in materials:
            movements = client.get(
                "/api/v1/inventory/movements",
                headers=headers,
                params={"material_id": material["id"]},
            ).json()
            for movement in movements:
                client.delete(
                    f"/api/v1/inventory/movements/{movement['id']}", headers=headers
                )
            client.delete(
                f"/api/v1/inventory/materials/{material['id']}", headers=headers
            )
