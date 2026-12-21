"""ARP 表 IP 在线探测测试。

覆盖范围：
- ARP 表输出解析（多厂商格式、去重、无效行剔除）
- 在线 / 离线 / 未知的判定边界（同网段才判离线，跨网段保持未知）
- IP 台账在线状态回写与探测明细记录
- 自动分配避开「在线但台账空闲」的地址
- 只读白名单约束（写命令不得下发）
- 配置 CRUD、立即执行、调度器到期判定
"""
from __future__ import annotations

import ipaddress
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import get_db
from app.main import app
from app.models.assets import Device, DeviceCredential, DeviceModel
from app.models.network import ArpProbeConfig, ArpProbeRecord, IpAddress, IpPrefix
from app.services import arp_probe_service, collector_service


# ---------- 真实设备 ARP 表输出样本 ----------

# 华为 VRP display arp
HUAWEI_ARP_OUTPUT = """\
IP ADDRESS      MAC ADDRESS    EXPIRE(M) TYPE  INTERFACE   VPN-INSTANCE
                                          D-0    GE0/0/1
192.168.10.1    00e0-fc12-3456  20        D-0    GE0/0/1
192.168.10.11   00e0-fc12-3457  18        D-0    GE0/0/2
192.168.10.12   00e0-fc12-3458  15        D-0    GE0/0/3
192.168.20.1    00e0-fc12-3459  30        D-0    Vlanif20
"""

# 华三 display arp
H3C_ARP_OUTPUT = """\
Type: IPv4
IP address      MAC address    VLAN ID     Interface      Aging
192.168.10.1    00e0fc123456  10          GE1/0/1        20
192.168.10.20   00e0fcabcdef  10          GE1/0/2        18
"""

# Cisco show ip arp
CISCO_ARP_OUTPUT = """\
Protocol  Address          Age (min)  Hardware Addr   Type   Interface
Internet  192.168.10.1            6   00e0.fc12.3456  ARPA   Vlan10
Internet  192.168.10.30           -   0050.56a1.2b3c  ARPA   Vlan10
"""


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"}
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ---------- 解析测试 ----------

def test_parse_huawei_arp():
    entries = arp_probe_service.parse_arp_entries(HUAWEI_ARP_OUTPUT)
    addresses = [e["ip"] for e in entries]
    assert addresses == ["192.168.10.1", "192.168.10.11", "192.168.10.12", "192.168.20.1"]
    macs = {e["ip"]: e["mac"] for e in entries}
    assert macs["192.168.10.1"] == "00:e0:fc:12:34:56"
    # 无 MAC 的表头行不应被解析成条目
    assert len(entries) == 4


def test_parse_h3c_arp():
    entries = arp_probe_service.parse_arp_entries(H3C_ARP_OUTPUT)
    assert [e["ip"] for e in entries] == ["192.168.10.1", "192.168.10.20"]
    assert entries[0]["mac"] == "00:e0:fc:12:34:56"


def test_parse_cisco_arp():
    entries = arp_probe_service.parse_arp_entries(CISCO_ARP_OUTPUT)
    assert [e["ip"] for e in entries] == ["192.168.10.1", "192.168.10.30"]
    assert entries[1]["mac"] == "00:50:56:a1:2b:3c"


def test_parse_arp_dedup_and_invalid():
    output = "192.168.1.1  aa-bb-cc-dd-ee-ff\n192.168.1.1  aa-bb-cc-dd-ee-ff\n999.1.1.1  aa-bb-cc-dd-ee-ff\n"
    entries = arp_probe_service.parse_arp_entries(output)
    assert len(entries) == 1
    assert entries[0]["ip"] == "192.168.1.1"


# ---------- 判定与落库测试 ----------

@pytest.fixture
def probe_env(client: TestClient, monkeypatch):
    """准备一台探测设备 + 凭据 + 网段与 IP 台账。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        model = db.scalar(select(DeviceModel).where(DeviceModel.cli_type == "huawei"))
        device = Device(
            name="ARP探测测试交换机",
            device_type="switch",
            management_ip="192.168.10.1",
            model_id=model.id if model else None,
        )
        db.add(device)
        db.flush()
        credential = DeviceCredential(
            device_id=device.id,
            name="探测凭据",
            username="admin",
            secret_ciphertext="x",
            secret_nonce="y",
            key_source="keyfile",
            port=22,
            enabled=True,
        )
        db.add(credential)
        db.flush()

        prefix = IpPrefix(
            cidr="192.168.10.0/24",
            gateway="192.168.10.254",
            site_id=None,
            vrf_id=None,
            vlan_id=None,
        )
        db.add(prefix)
        db.flush()

        online_ip = IpAddress(
            prefix_id=prefix.id, address="192.168.10.1", version=4,
            status="allocated", device_id=device.id,
        )
        offline_ip = IpAddress(
            prefix_id=prefix.id, address="192.168.10.50", version=4, status="allocated",
        )
        free_ip = IpAddress(
            prefix_id=prefix.id, address="192.168.10.60", version=4, status="available",
        )
        db.add_all([online_ip, offline_ip, free_ip])
        db.commit()

        env = {
            "device_id": device.id,
            "credential_id": credential.id,
            "prefix_id": prefix.id,
            "online_ip_id": online_ip.id,
            "offline_ip_id": offline_ip.id,
            "free_ip_id": free_ip.id,
        }
        yield env
    finally:
        # 自动登记的地址与探测状态不能污染后续用例。
        for row in db.scalars(select(IpAddress).where(IpAddress.purpose == "ARP 探测发现")):
            db.delete(row)
        for address_id in (
            env["online_ip_id"], env["offline_ip_id"], env["free_ip_id"],
        ):
            row = db.get(IpAddress, address_id)
            if row:
                row.online_status = "unknown"
                row.last_probe_at = None
                row.last_probe_mac = None
        db.commit()
        db.close()


def test_run_probe_marks_online_offline_and_unknown(monkeypatch, probe_env):
    """同网段内被观测到 → online；同网段未观测到 → offline；跨网段保持 unknown。"""
    from app.core.database import SessionLocal

    def fake_execute(db, device_id, credential_id, command, timeout=30):
        assert command == "display arp"
        return HUAWEI_ARP_OUTPUT

    monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)

    db = SessionLocal()
    try:
        config = ArpProbeConfig(
            name="测试探测",
            device_id=probe_env["device_id"],
            credential_id=probe_env["credential_id"],
            interval_minutes=10,
            enabled=True,
        )
        db.add(config)
        db.flush()

        # 增加一个跨网段的 IP：探测设备学不到它的 ARP 项，应保持 unknown
        remote = IpAddress(
            prefix_id=None, address="172.16.0.5", version=4, status="allocated",
        )
        db.add(remote)
        db.flush()

        result = arp_probe_service.run_probe(db, config)
        assert result["total"] == 4
        assert result["online"] == 1
        # 同网段内未被观测到的台账地址（.50 与 .60）都判为离线
        assert result["offline"] == 2
        assert result["unknown"] >= 1

        online_row = db.get(IpAddress, probe_env["online_ip_id"])
        assert online_row.online_status == "online"
        assert online_row.last_probe_mac == "00:e0:fc:12:34:56"
        assert online_row.last_probe_at

        offline_row = db.get(IpAddress, probe_env["offline_ip_id"])
        assert offline_row.online_status == "offline"

        assert remote.online_status == "unknown"

        records = list(db.scalars(select(ArpProbeRecord).where(ArpProbeRecord.config_id == config.id)))
        assert len(records) == 4
        assert all(r.online_status == "online" for r in records)

        assert config.last_status == "success"
        assert config.last_online_count == 1
    finally:
        db.close()


def test_run_probe_all_devices_isolates_failures_and_aggregates_online(monkeypatch, probe_env):
    """全量设备：单台失败不影响其它设备，且后探测设备的 ONLINE 不被前一台 OFFLINE 覆盖。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        secondary = Device(
            name="ARP全量探测第二台", device_type="switch", management_ip="192.168.10.2"
        )
        db.add(secondary)
        db.flush()
        secondary_credential = DeviceCredential(
            device_id=secondary.id,
            name="第二台凭据",
            username="admin",
            secret_ciphertext="x",
            secret_nonce="y",
            key_source="keyfile",
            port=22,
            enabled=True,
        )
        db.add(secondary_credential)
        db.flush()
        shared_ip = IpAddress(
            prefix_id=probe_env["prefix_id"], address="192.168.10.77", version=4,
            status="allocated",
        )
        db.add(shared_ip)
        db.flush()
        config = ArpProbeConfig(
            name="全量探测配置",
            scope="all",
            device_id=None,
            interval_minutes=10,
            enabled=True,
        )
        db.add(config)
        db.flush()
        db.commit()

        def fake_execute(db, device_id, credential_id, command, timeout=30):
            if device_id == probe_env["device_id"]:
                # 第一台同网段但未学到 .11，只能给出离线投票
                return ""
            if device_id == secondary.id:
                return "192.168.10.77    00e0-fc12-3477  20        D-0    GE0/0/1\n"
            raise RuntimeError("模拟设备不可达")

        monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)
        result = arp_probe_service.run_probe(db, config)

        assert result["scope"] == "all"
        assert result["devices_total"] >= 2
        assert result["devices_succeeded"] == 2
        assert result["devices_failed"] >= 0
        assert result["total"] >= 1

        row = db.get(IpAddress, shared_ip.id)
        assert row.online_status == "online"
        assert row.last_probe_mac == "00:e0:fc:12:34:77"

        records = list(db.scalars(select(ArpProbeRecord).where(ArpProbeRecord.config_id == config.id)))
        assert any(
            r.device_id == secondary.id and r.address == "192.168.10.77"
            for r in records
        )
        assert config.device_id is None
        assert config.last_status == "success"
    finally:
        # 测试数据不能污染后续共用同一测试库的用例。
        config_id = config.id if "config" in locals() else None
        if config_id:
            for record in db.scalars(select(ArpProbeRecord).where(ArpProbeRecord.config_id == config_id)):
                db.delete(record)
            db.flush()
            db.delete(config)
        if "shared_ip" in locals():
            db.delete(shared_ip)
        if "secondary" in locals():
            # 凭据随设备外键级联删除，不再单独 delete，避免重复删除告警。
            db.delete(secondary)
        db.commit()
        db.close()


def test_run_probe_deduplicates_by_address_and_merges_sources(monkeypatch, probe_env):
    """同一 IP 被多台设备观测只保留一条记录；重复探测不重复插入。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    config = None
    secondary = None
    try:
        secondary = Device(
            name="ARP去重第二采集源", device_type="switch", management_ip="192.168.10.3"
        )
        db.add(secondary)
        db.flush()
        db.add(DeviceCredential(
            device_id=secondary.id,
            name="去重第二凭据",
            username="admin",
            secret_ciphertext="x",
            secret_nonce="y",
            key_source="keyfile",
            port=22,
            enabled=True,
        ))
        config = ArpProbeConfig(
            name="ARP去重配置", scope="all", device_id=None,
            interval_minutes=10, enabled=True,
        )
        db.add(config)
        db.flush()
        db.commit()

        output = "192.168.10.88  00e0-fc12-3488  20  D-0  GE0/0/1\n"

        def fake_execute(db, device_id, credential_id, command, timeout=30):
            if device_id in (probe_env["device_id"], secondary.id):
                return output
            raise RuntimeError("模拟其它设备不可达")

        monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)

        first = arp_probe_service.run_probe(db, config)
        records = list(db.scalars(
            select(ArpProbeRecord).where(ArpProbeRecord.config_id == config.id)
        ))
        assert len(records) == 1
        assert first["total"] == 1
        assert records[0].address == "192.168.10.88"
        expected_sources = sorted([probe_env["device_id"], secondary.id])
        assert json.loads(records[0].source_device_ids) == expected_sources
        assert records[0].device_id == expected_sources[0]

        second = arp_probe_service.run_probe(db, config)
        records_again = list(db.scalars(
            select(ArpProbeRecord).where(ArpProbeRecord.config_id == config.id)
        ))
        assert len(records_again) == 1
        assert second["total"] == 1
    finally:
        if config is not None:
            db.delete(config)
        if secondary is not None:
            db.delete(secondary)
        db.commit()
        db.close()


def test_run_probe_all_devices_all_fail_marks_failed(monkeypatch, probe_env):
    """全量设备全部失败时仍要记录失败状态，而不是假装成功。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        config = ArpProbeConfig(
            name="全量失败配置", scope="all", device_id=None,
            interval_minutes=10, enabled=True,
        )
        db.add(config)
        db.flush()
        db.commit()

        def fake_execute(db, device_id, credential_id, command, timeout=30):
            raise RuntimeError("模拟全部设备不可达")

        monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)
        with pytest.raises(Exception) as excinfo:
            arp_probe_service.run_probe(db, config)
        assert "全量" in str(excinfo.value)
        assert config.last_status == "failed"
    finally:
        if "config" in locals():
            db.delete(config)
            db.commit()
        db.close()


def test_run_probe_rejects_write_command(monkeypatch, probe_env):
    """只读白名单：改写设备的命令不得下发到设备。"""
    from app.core.database import SessionLocal

    called = {"count": 0}

    def fake_execute(db, device_id, credential_id, command, timeout=30):
        called["count"] += 1
        return ""

    monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)

    db = SessionLocal()
    try:
        config = ArpProbeConfig(
            name="越权探测",
            device_id=probe_env["device_id"],
            credential_id=probe_env["credential_id"],
            command="reset arp",
            interval_minutes=10,
            enabled=True,
        )
        db.add(config)
        db.flush()

        with pytest.raises(Exception) as excinfo:
            arp_probe_service.run_probe(db, config)
        assert "只读" in str(excinfo.value) or "不允许" in str(excinfo.value)
        assert called["count"] == 0
    finally:
        db.close()


def test_auto_allocate_skips_occupied_address(monkeypatch, probe_env):
    """自动分配要避开「在线但台账空闲」的地址。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        # 独立的小网段：可用主机从 .2 开始，便于精确验证分配顺序
        prefix = IpPrefix(
            cidr="10.10.10.0/29",
            gateway="10.10.10.1",
            site_id=None,
            vrf_id=None,
            vlan_id=None,
        )
        db.add(prefix)
        db.flush()
        occupied = IpAddress(
            prefix_id=prefix.id, address="10.10.10.2", version=4, status="available",
        )
        db.add(occupied)
        db.flush()
        # ARP 探测判定该地址在线，但台账仍是空闲 → 实际已被占用
        occupied.online_status = "online"
        occupied.last_probe_mac = "aa:bb:cc:dd:ee:ff"
        db.commit()

        from app.schemas.ipam import AutoAllocateRequest
        from app.services import ipam_service

        allocated = ipam_service.auto_allocate(
            db,
            AutoAllocateRequest(prefix_id=prefix.id, count=1, skip_occupied=True),
        )
        db.commit()
        assert len(allocated) == 1
        assert allocated[0].address == "10.10.10.3"

        # 关闭开关后则允许分配该地址
        allocated2 = ipam_service.auto_allocate(
            db,
            AutoAllocateRequest(prefix_id=prefix.id, count=1, skip_occupied=False),
        )
        db.commit()
        assert any(a.address == "10.10.10.2" for a in allocated2)
    finally:
        db.close()


def test_allocation_hints_reports_occupied(monkeypatch, probe_env):
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        free = db.get(IpAddress, probe_env["free_ip_id"])
        free.online_status = "online"
        db.commit()

        hints = arp_probe_service.allocation_hints(db, probe_env["prefix_id"])
        assert hints["counts"]["online"] == 1
        assert any(item["address"] == "192.168.10.60" for item in hints["occupied_but_available"])
    finally:
        db.close()


def test_due_configs_respects_interval():
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        never = ArpProbeConfig(name="未执行", device_id=1, interval_minutes=10, enabled=True)
        recent = ArpProbeConfig(
            name="刚执行", device_id=1, interval_minutes=10, enabled=True,
            last_run_at=datetime.now(timezone.utc).isoformat(),
        )
        stale = ArpProbeConfig(
            name="已过期", device_id=1, interval_minutes=10, enabled=True,
            last_run_at=(datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(),
        )
        disabled = ArpProbeConfig(
            name="已禁用", device_id=1, interval_minutes=10, enabled=False,
            last_run_at=(datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(),
        )
        db.add_all([never, recent, stale, disabled])
        db.commit()

        due = arp_probe_service.due_configs(db)
        names = {c.name for c in due}
        assert "未执行" in names
        assert "已过期" in names
        assert "刚执行" not in names
        assert "已禁用" not in names
    finally:
        db.close()


def test_run_probe_applies_unregistered_addresses_to_ipam(monkeypatch, probe_env):
    """真实执行探测时，未登记且命中已有网段的地址自动进入 IPAM。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    config = None
    try:
        config = ArpProbeConfig(
            name="自动登记探测", device_id=probe_env["device_id"],
            credential_id=probe_env["credential_id"], interval_minutes=10, enabled=True,
        )
        db.add(config)
        db.flush()
        db.commit()

        def fake_execute(db, device_id, credential_id, command, timeout=30):
            return HUAWEI_ARP_OUTPUT

        monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)
        result = arp_probe_service.run_probe(db, config, apply_to_ipam=True)

        assert result["unregistered"] == 3
        assert result["ipam_created"] == 2
        assert result["ipam_skipped_no_prefix"] == 1
        assert result["online"] == 3

        created = db.scalar(select(IpAddress).where(IpAddress.address == "192.168.10.11"))
        assert created is not None
        assert created.prefix_id is not None
        prefix = db.get(IpPrefix, created.prefix_id)
        assert prefix is not None
        assert ipaddress.ip_address("192.168.10.11") in ipaddress.ip_network(
            prefix.cidr, strict=False
        )
        assert created.status == "used"
        assert created.purpose == "ARP 探测发现"
        assert created.online_status == "online"
        assert created.last_probe_mac == "00:e0:fc:12:34:57"

        linked = db.scalar(
            select(ArpProbeRecord).where(ArpProbeRecord.address == "192.168.10.11")
        )
        assert linked.ip_address_id == created.id
        skipped = db.scalar(
            select(ArpProbeRecord).where(ArpProbeRecord.address == "192.168.20.1")
        )
        assert skipped.ip_address_id is None
    finally:
        if config is not None:
            db.delete(config)
        db.commit()
        db.close()


def test_apply_probe_records_is_idempotent(monkeypatch, probe_env):
    """历史明细补登记可重复执行，不会为同一地址建两条台账。"""
    from app.core.database import SessionLocal

    db = SessionLocal()
    config = None
    try:
        config = ArpProbeConfig(
            name="补登记探测", device_id=probe_env["device_id"],
            credential_id=probe_env["credential_id"], interval_minutes=10, enabled=True,
        )
        db.add(config)
        db.flush()
        db.commit()

        output = (
            "192.168.10.88  00e0-fc12-3488  20  D-0  GE0/0/1\n"
            "192.168.30.9   00e0-fc12-3009  20  D-0  GE0/0/2\n"
        )

        def fake_execute(db, device_id, credential_id, command, timeout=30):
            return output

        monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)
        arp_probe_service.run_probe(db, config)
        records = arp_probe_service.records_for_config(db, config.id)

        first = arp_probe_service.apply_probe_records(db, records)
        assert first["total"] == 2
        assert first["created"] == 1
        assert first["skipped_no_prefix"] == 1

        second = arp_probe_service.apply_probe_records(
            db, arp_probe_service.records_for_config(db, config.id)
        )
        assert second["created"] == 0
        assert second["updated"] == 0
        assert second["linked"] == 1

        matches = list(db.scalars(
            select(IpAddress).where(IpAddress.address == "192.168.10.88")
        ))
        assert len(matches) == 1
    finally:
        if config is not None:
            db.delete(config)
        db.commit()
        db.close()


# ---------- API 测试 ----------

def test_arp_probe_api_all_devices_config(client: TestClient, probe_env):
    """全量设备配置不需要（也不应保留）单设备凭据。"""
    headers = _auth(client)

    created = client.post(
        "/api/v1/ipam/arp-probes",
        headers=headers,
        json={
            "name": "API 全量探测配置",
            "scope": "all",
            "device_id": None,
            "credential_id": probe_env["credential_id"],
            "interval_minutes": 5,
            "site_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    config = created.json()
    assert config["scope"] == "all"
    assert config["device_id"] is None
    assert config["credential_id"] is None

    switched = client.put(
        f"/api/v1/ipam/arp-probes/{config['id']}",
        headers=headers,
        json={"scope": "device", "device_id": probe_env["device_id"]},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["scope"] == "device"
    assert switched.json()["device_id"] == probe_env["device_id"]

    invalid = client.put(
        f"/api/v1/ipam/arp-probes/{config['id']}",
        headers=headers,
        json={"scope": "device", "device_id": None},
    )
    assert invalid.status_code == 409

    deleted = client.delete(f"/api/v1/ipam/arp-probes/{config['id']}", headers=headers)
    assert deleted.status_code == 200


def test_arp_probe_api_crud_and_run(client: TestClient, monkeypatch, probe_env):
    headers = _auth(client)

    created = client.post(
        "/api/v1/ipam/arp-probes",
        headers=headers,
        json={
            "name": "API 探测配置",
            "device_id": probe_env["device_id"],
            "credential_id": probe_env["credential_id"],
            "interval_minutes": 15,
            "site_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    config = created.json()
    assert config["name"] == "API 探测配置"
    assert config["interval_minutes"] == 15

    listed = client.get("/api/v1/ipam/arp-probes", headers=headers)
    assert listed.status_code == 200
    assert any(c["id"] == config["id"] for c in listed.json())

    updated = client.put(
        f"/api/v1/ipam/arp-probes/{config['id']}",
        headers=headers,
        json={"interval_minutes": 30, "enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["interval_minutes"] == 30
    assert updated.json()["enabled"] is False

    def fake_execute(db, device_id, credential_id, command, timeout=30):
        return HUAWEI_ARP_OUTPUT

    monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)

    ran = client.post(f"/api/v1/ipam/arp-probes/{config['id']}/run", headers=headers)
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["total"] == 4
    # .1 原已登记；.11/.12 自动补登；.20.1 无匹配网段跳过。
    assert body["online"] == 3
    assert body["unregistered"] == 3
    assert body["ipam_created"] == 2
    assert body["ipam_skipped_no_prefix"] == 1

    records = client.get(
        f"/api/v1/ipam/arp-probes/{config['id']}/records", headers=headers
    )
    assert records.status_code == 200
    record_page = records.json()
    assert record_page["total"] == 4
    assert record_page["page"] == 1
    assert record_page["page_size"] == 20
    assert len(record_page["items"]) == 4
    assert all(
        item["source_device_ids"] == [probe_env["device_id"]]
        for item in record_page["items"]
    )

    paged = client.get(
        f"/api/v1/ipam/arp-probes/{config['id']}/records",
        headers=headers,
        params={"page": 2, "page_size": 2},
    )
    assert paged.status_code == 200
    assert paged.json()["total"] == 4
    assert paged.json()["page"] == 2
    assert len(paged.json()["items"]) == 2

    searched = client.get(
        f"/api/v1/ipam/arp-probes/{config['id']}/records",
        headers=headers,
        params={"keyword": "192.168.10.11"},
    )
    assert searched.status_code == 200
    assert searched.json()["total"] == 1
    assert searched.json()["items"][0]["address"] == "192.168.10.11"

    no_match = client.get(
        f"/api/v1/ipam/arp-probes/{config['id']}/records",
        headers=headers,
        params={"keyword": "no-such-mac"},
    )
    assert no_match.status_code == 200
    assert no_match.json()["total"] == 0

    hints = client.get(
        "/api/v1/ipam/allocation-hints",
        headers=headers,
        params={"prefix_id": probe_env["prefix_id"]},
    )
    assert hints.status_code == 200
    assert hints.json()["total"] >= 3

    status = client.get("/api/v1/ipam/arp-probe-scheduler", headers=headers)
    assert status.status_code == 200
    assert "running" in status.json()

    cleared = client.delete(
        f"/api/v1/ipam/arp-probes/{config['id']}/records", headers=headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["removed"] == 4

    deleted = client.delete(f"/api/v1/ipam/arp-probes/{config['id']}", headers=headers)
    assert deleted.status_code == 200


def test_arp_probe_api_apply_historical_records(client: TestClient, monkeypatch, probe_env):
    """历史明细可通过 apply 接口补登记，重复调用不会新增重复地址。"""
    headers = _auth(client)
    created = client.post(
        "/api/v1/ipam/arp-probes",
        headers=headers,
        json={
            "name": "API 补登记配置",
            "device_id": probe_env["device_id"],
            "credential_id": probe_env["credential_id"],
            "interval_minutes": 10,
            "site_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    config = created.json()

    def fake_execute(db, device_id, credential_id, command, timeout=30):
        return (
            "192.168.10.88  00e0-fc12-3488  20  D-0  GE0/0/1\n"
            "192.168.30.9   00e0-fc12-3009  20  D-0  GE0/0/2\n"
        )

    monkeypatch.setattr(collector_service, "_ssh_execute", fake_execute)
    ran = client.post(f"/api/v1/ipam/arp-probes/{config['id']}/run", headers=headers)
    assert ran.status_code == 200, ran.text
    assert ran.json()["ipam_created"] == 1
    assert ran.json()["ipam_skipped_no_prefix"] == 1

    applied = client.post(f"/api/v1/ipam/arp-probes/{config['id']}/apply", headers=headers)
    assert applied.status_code == 200, applied.text
    assert applied.json()["total"] == 2
    assert applied.json()["created"] == 0
    assert applied.json()["linked"] == 1
    assert applied.json()["skipped_no_prefix"] == 1

    addresses = client.get(
        "/api/v1/ipam/addresses", headers=headers, params={"keyword": "192.168.10.88"}
    )
    assert addresses.status_code == 200
    assert addresses.json()["total"] == 1
    assert addresses.json()["items"][0]["purpose"] == "ARP 探测发现"

    deleted = client.delete(f"/api/v1/ipam/arp-probes/{config['id']}", headers=headers)
    assert deleted.status_code == 200
