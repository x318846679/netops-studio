"""设备批量导入测试（设备 / 登录地址 / 凭据）。

覆盖范围：
- CSV 模板生成与表头解析（中文列名、英文列名、空行剔除、编码兼容）
- 行级字段校验（设备类型、协议、端口、状态、管理 IP、凭据完整性）
- 导入行为：新建设备、更新已有设备、重复跳过、行级失败隔离
- 登录地址写入（管理 IP）与凭据创建（协议 / 端口 / 优先级）
- 凭据密码加密入库且不返回明文
- 站点 / 机房 / 型号按名匹配与自动创建
- API：模板下载、预览、导入
"""
from __future__ import annotations

import io

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models.assets import Device, DeviceCredential, DeviceModel, Room, Site
from app.services import device_import_service
from app.security import credential_vault


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"}
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _csv(*rows: str) -> bytes:
    """把若干行拼成 CSV 字节流（带 UTF-8 BOM，模拟 Excel 另存）。"""
    return ("﻿" + "\n".join(rows)).encode("utf-8")


HEADER = (
    "设备名称,设备类型,资产编号,厂商,设备型号,管理IP,MAC地址,序列号,"
    "软件版本,站点,机房,位置,设备状态,凭据名称,协议,端口,用户名,密码,凭据优先级,备注"
)

# 表头共 20 列，下面的行数据必须严格按同一顺序填充，
# 否则字段会错位（例如端口列拿到「管理员」）。此处用列表拼装以免手数列数出错。
_ROW_FIELDS = (
    "设备名称", "设备类型", "资产编号", "厂商", "设备型号", "管理IP", "MAC地址", "序列号",
    "软件版本", "站点", "机房", "位置", "设备状态", "凭据名称", "协议", "端口", "用户名",
    "密码", "凭据优先级", "备注",
)


def _row(**values: str) -> str:
    """按表头顺序生成一行 CSV 数据；未指定的列留空。"""
    unknown = set(values) - set(_ROW_FIELDS)
    assert not unknown, f"未知列名：{unknown}"
    return ",".join(values.get(name, "") for name in _ROW_FIELDS)


# ---------- 模板与解析 ----------

def test_build_template_has_all_columns():
    text = device_import_service.build_template()
    header, _sample = text.splitlines()[0], text.splitlines()[1]
    assert "设备名称" in header
    assert "管理IP" in header
    assert "用户名" in header
    assert "密码" in header
    # 每列说明都有对应说明文本
    for _cn, _key, desc, _req in device_import_service.COLUMNS:
        assert desc


def test_parse_rows_chinese_headers():
    rows, errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(
            设备名称="大连核心交换机", 设备类型="switch", 资产编号="ASSET-001",
            厂商="华为", 设备型号="S5720-28X", 管理IP="192.168.210.2",
            站点="总部机房", 凭据名称="管理员", 协议="ssh", 端口="22",
            用户名="admin", 密码="pwd123", 凭据优先级="100", 备注="备注",
        ),
    ))
    assert errors == []
    assert len(rows) == 1
    row = rows[0]
    assert row["name"] == "大连核心交换机"
    assert row["device_type"] == "switch"
    assert row["management_ip"] == "192.168.210.2"
    assert row["site"] == "总部机房"
    assert row["protocol"] == "ssh"
    assert row["username"] == "admin"
    assert row["password"] == "pwd123"
    assert row["_line"] == 2


def test_parse_rows_english_headers():
    rows, errors = device_import_service.parse_rows(_csv(
        "name,device_type,management_ip,username,password",
        "SW1,switch,10.0.0.1,admin,secret",
    ))
    assert errors == []
    assert rows[0]["name"] == "SW1"
    assert rows[0]["management_ip"] == "10.0.0.1"
    assert rows[0]["password"] == "secret"


def test_parse_rows_skips_blank_lines():
    rows, _errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(设备名称="SW1", 设备类型="switch"),
        "",
        _row(设备名称="SW2", 设备类型="switch"),
    ))
    assert len(rows) == 2


def test_parse_rows_missing_required_column():
    rows, errors = device_import_service.parse_rows(_csv(
        "设备名称,管理IP",
        "SW1,10.0.0.1",
    ))
    assert rows == []
    assert any("设备类型" in e for e in errors)


def test_parse_rows_gbk_encoding():
    """Excel 另存为 GBK 的中文表头也应能解析。"""
    raw = (HEADER + "\n大连核心交换机,switch,,,,,,,,,,,,,,,,").encode("gbk")
    rows, errors = device_import_service.parse_rows(raw)
    assert errors == []
    assert rows[0]["name"] == "大连核心交换机"


# ---------- 行校验 ----------

def test_validate_row_errors():
    assert device_import_service.validate_row({"name": "", "device_type": "switch"})
    assert device_import_service.validate_row({"name": "SW", "device_type": "交换机"}) == []
    assert device_import_service.validate_row({"name": "SW", "device_type": "不存在的类型"})
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "protocol": "ftp"}
    )
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "port": "abc"}
    )
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "port": "70000"}
    )
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "status": "broken"}
    )
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "management_ip": "999.1.1.1"}
    )
    # 用户名与密码必须同时填写
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "username": "admin"}
    )
    assert device_import_service.validate_row(
        {"name": "SW", "device_type": "switch", "password": "x"}
    )
    # 全部合法
    assert device_import_service.validate_row({
        "name": "SW", "device_type": "switch", "management_ip": "10.0.0.1",
        "protocol": "ssh", "port": "22", "status": "online",
        "username": "admin", "password": "pwd",
    }) == []


# ---------- 导入行为 ----------

def test_import_creates_device_with_address_and_credential(db_session):
    rows, _errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(
            设备名称="导入交换机A", 设备类型="switch", 资产编号="IMP-001",
            厂商="华为", 设备型号="S5720-28X", 管理IP="192.168.210.10",
            MAC地址="00:11:22:33:44:55", 序列号="SN001", 软件版本="V200R021",
            站点="导入站点", 机房="导入机房", 位置="A栋3层", 设备状态="online",
            凭据名称="管理员", 协议="ssh", 端口="22", 用户名="admin",
            密码="pwd123", 凭据优先级="50", 备注="备注",
        ),
    ))
    result = device_import_service.import_devices(db_session, rows)
    db_session.commit()

    assert result["total"] == 1
    assert result["created"] == 1
    assert result["failed"] == 0
    assert result["credentials_created"] == 1
    assert result["rows"][0]["action"] == "created"

    device = db_session.scalar(select(Device).where(Device.asset_no == "IMP-001"))
    assert device is not None
    assert device.name == "导入交换机A"
    # 登录地址
    assert device.management_ip == "192.168.210.10"
    # 站点与机房自动创建
    site = db_session.scalar(select(Site).where(Site.name == "导入站点"))
    assert site is not None
    assert device.site_id == site.id
    room = db_session.scalar(select(Room).where(Room.site_id == site.id))
    assert room is not None and room.name == "导入机房"
    # 型号自动创建
    model = db_session.scalar(
        select(DeviceModel).where(DeviceModel.vendor == "华为", DeviceModel.model == "S5720-28X")
    )
    assert model is not None and device.model_id == model.id

    # 凭据：密码必须加密入库，且能解开
    credential = db_session.scalar(
        select(DeviceCredential).where(DeviceCredential.device_id == device.id)
    )
    assert credential is not None
    assert credential.protocol == "ssh"
    assert credential.port == 22
    assert credential.priority == 50
    assert credential.username == "admin"
    assert "pwd123" not in credential.secret_ciphertext
    plain = credential_vault.decrypt_secret(
        credential.secret_ciphertext, credential.secret_nonce, credential.key_source
    )
    assert plain == "pwd123"


def test_import_telnet_default_port(client: TestClient):
    """Telnet 未填端口时应默认 23。"""
    headers = _auth(client)
    resp = client.post(
        "/api/v1/assets/devices/import",
        headers=headers,
        files={"file": ("devices.csv", _csv(
            HEADER,
            _row(
                设备名称="Telnet设备", 设备类型="switch", 凭据名称="管理员",
                协议="telnet", 用户名="admin", 密码="pwd", 凭据优先级="100",
            ),
        ), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 1
    assert body["credentials_created"] == 1

    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        device = db.scalar(select(Device).where(Device.name == "Telnet设备"))
        credential = db.scalar(
            select(DeviceCredential).where(DeviceCredential.device_id == device.id)
        )
        assert credential.protocol == "telnet"
        assert credential.port == 23
    finally:
        db.close()


def test_import_skips_duplicate_and_updates_with_flag(db_session):
    # 用独立资产编号，避免与其它测试创建的同名设备/资产编号冲突
    rows, _errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(设备名称="导入重复测试设备", 设备类型="switch", 资产编号="IMPORT-DUP-UNIQUE-001", 管理IP="10.0.0.1"),
    ))
    first = device_import_service.import_devices(db_session, rows)
    db_session.commit()
    assert first["created"] == 1

    # 再次导入：默认跳过
    second = device_import_service.import_devices(db_session, rows)
    db_session.commit()
    assert second["skipped"] == 1
    assert second["created"] == 0
    assert "已存在" in second["rows"][0]["message"]

    # 开启更新：改为更新
    third = device_import_service.import_devices(db_session, rows, update_existing=True)
    db_session.commit()
    assert third["updated"] == 1
    assert third["skipped"] == 0


def test_import_row_failure_isolated(db_session):
    """一行失败不影响其它行。"""
    rows, _errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(设备名称="正常设备", 设备类型="switch", 资产编号="OK-001", 管理IP="10.0.0.1"),
        _row(设备名称="错误设备", 设备类型="不存在的类型", 资产编号="BAD-001", 管理IP="10.0.0.2"),
        _row(设备名称="另一正常设备", 设备类型="switch", 资产编号="OK-002", 管理IP="10.0.0.3"),
    ))
    result = device_import_service.import_devices(db_session, rows)
    db_session.commit()

    assert result["total"] == 3
    assert result["created"] == 2
    assert result["failed"] == 1
    failed_rows = [r for r in result["rows"] if r["action"] == "failed"]
    assert len(failed_rows) == 1
    assert failed_rows[0]["line"] == 3
    assert "设备类型" in failed_rows[0]["message"]


def test_import_without_credentials_flag(db_session):
    """关闭凭据导入时不应创建凭据。"""
    rows, _errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(
            设备名称="无凭据设备", 设备类型="switch", 资产编号="NOC-001", 管理IP="10.0.0.1",
            凭据名称="管理员", 协议="ssh", 端口="22", 用户名="admin", 密码="pwd", 凭据优先级="100",
        ),
    ))
    result = device_import_service.import_devices(db_session, rows, import_credentials=False)
    db_session.commit()
    assert result["created"] == 1
    assert result["credentials_created"] == 0

    device = db_session.scalar(select(Device).where(Device.asset_no == "NOC-001"))
    creds = list(db_session.scalars(
        select(DeviceCredential).where(DeviceCredential.device_id == device.id)
    ))
    assert creds == []


def test_import_result_never_exposes_password(db_session):
    rows, _errors = device_import_service.parse_rows(_csv(
        HEADER,
        _row(
            设备名称="密码设备", 设备类型="switch", 资产编号="PWD-001", 管理IP="10.0.0.1",
            凭据名称="管理员", 协议="ssh", 端口="22", 用户名="admin",
            密码="SuperSecret", 凭据优先级="100",
        ),
    ))
    result = device_import_service.import_devices(db_session, rows)
    db_session.commit()
    assert "SuperSecret" not in str(result)


# ---------- API ----------

def test_import_template_api(client: TestClient):
    headers = _auth(client)
    resp = client.get("/api/v1/assets/devices/import/template", headers=headers)
    assert resp.status_code == 200, resp.text
    assert "text/csv" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]
    assert "设备名称" in resp.text

    schema = client.get("/api/v1/assets/devices/import/schema", headers=headers)
    assert schema.status_code == 200
    body = schema.json()
    assert body["max_rows"] == device_import_service.MAX_IMPORT_ROWS
    assert "switch" in body["device_types"]
    assert "telnet" in body["protocols"]


def test_import_preview_api(client: TestClient):
    headers = _auth(client)
    resp = client.post(
        "/api/v1/assets/devices/import/preview",
        headers=headers,
        files={"file": ("devices.csv", _csv(
            HEADER,
            _row(
                设备名称="预览设备A", 设备类型="switch", 管理IP="192.168.10.1",
                凭据名称="管理员", 协议="ssh", 端口="22", 用户名="admin", 密码="pwd", 凭据优先级="100",
            ),
            _row(设备名称="预览设备B", 设备类型="错误类型", 管理IP="192.168.10.2"),
        ), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert body["valid_count"] == 1
    assert body["invalid_count"] == 1
    valid = [r for r in body["rows"] if r["valid"]]
    assert valid[0]["name"] == "预览设备A"
    assert valid[0]["credential"] is True
    invalid = [r for r in body["rows"] if not r["valid"]]
    assert invalid[0]["name"] == "预览设备B"
    assert invalid[0]["errors"]


def test_import_api_requires_write_permission(client: TestClient):
    """只读用户不能执行导入（应 403）。"""
    from app.core.database import SessionLocal
    from app.models.auth import Role, User
    from app.security.jwt import create_access_token

    db = SessionLocal()
    try:
        role = db.scalar(select(Role).where(Role.code == "read_only"))
        assert role is not None, "内置只读角色应已创建"
        user = db.scalar(select(User).where(User.username == "import_viewer"))
        if user is None:
            user = User(
                username="import_viewer",
                display_name="导入只读用户",
                password_hash="x",
                is_active=True,
                is_superuser=False,
            )
            user.roles.append(role)
            db.add(user)
            db.commit()
        token, _expire = create_access_token(user.id, {"username": user.username})
    finally:
        db.close()

    resp = client.post(
        "/api/v1/assets/devices/import",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("devices.csv", _csv(
            HEADER, _row(设备名称="X", 设备类型="switch")
        ), "text/csv")},
    )
    assert resp.status_code == 403, resp.text
