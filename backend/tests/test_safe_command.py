"""采集命令只读白名单测试。

核心诉求：采集通道**只能**下发 ``display`` / ``show`` 开头的只读查询命令，
绝不能通过自定义命令改写设备状态；同时要防住命令拼接等绕过手法。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.errors import ConflictError
from app.main import app
from app.services import collector_service, safe_command


# ---------------------------------------------------------------------------
# 单元：白名单允许
# ---------------------------------------------------------------------------

ALLOWED_COMMANDS = [
    "display current-configuration",
    "display interface",
    "display interface brief",
    "display ip interface brief",
    "display arp",
    "display ip routing-table",
    "display lldp neighbor-information list",
    "display lldp neighbor brief",
    "show running-config",
    "show ip arp",
    "show ip route",
    "show interfaces status",
    "show lldp neighbors",
    # 带输出过滤语法
    "display interface | include shutdown",
    "display current-configuration | include sysname",
    "display ip routing-table | begin 0.0.0.0",
    "show run | section interface",
    # 首尾空白应当被容忍
    "  display interface  ",
]


@pytest.mark.parametrize("command", ALLOWED_COMMANDS)
def test_read_only_commands_are_allowed(command: str):
    assert safe_command.is_read_only_command(command) is True
    assert safe_command.ensure_read_only_command(command) == command.strip()


# ---------------------------------------------------------------------------
# 单元：白名单拒绝
# ---------------------------------------------------------------------------

DENIED_COMMANDS = [
    # 配置类
    "system-view",
    "sys",
    "configure terminal",
    "conf t",
    # 保存 / 拷贝类
    "save",
    "save force",
    "write memory",
    "copy running-config startup.cfg",
    "commit",
    "rollback",
    # 删除 / 复位类
    "delete flash:/config.zip",
    "reset counters",
    "erase startup",
    "undo shutdown",
    "clear arp",
    # 重启类
    "reboot",
    "restart",
    "reload",
    # 升级 / 导入导出类
    "upgrade",
    "install",
    "import",
    "export",
    # 其它变更类
    "set",
    "default",
    "factory-reset",
    "format",
    "download",
    "upload",
    "shutdown",
]


@pytest.mark.parametrize("command", DENIED_COMMANDS)
def test_mutating_commands_are_denied(command: str):
    assert safe_command.is_read_only_command(command) is False
    with pytest.raises(ConflictError):
        safe_command.ensure_read_only_command(command)


# ---------------------------------------------------------------------------
# 单元：命令拼接 / 注入防御
# ---------------------------------------------------------------------------

INJECTION_COMMANDS = [
    "display current-configuration; system-view",
    "display current-configuration\nsystem-view",
    "display current-configuration\r\nsystem-view",
    "display current-configuration && save",
    "display current-configuration & save",
    "display current-configuration | system-view",
    "display current-configuration | include shutdown | system-view",
    "display current-configuration > /tmp/out",
    "display current-configuration >> /tmp/out",
    "display `id`",
    "display $(id)",
    "display interface;delete flash:/x",
    # 自造命令：前缀相似但不在白名单内
    "displaysomething",
    "displaycurrent-configuration",
    "showrun",
    "dis",
    "d",
]


@pytest.mark.parametrize("command", INJECTION_COMMANDS)
def test_injection_and_fake_commands_are_denied(command: str):
    assert safe_command.is_read_only_command(command) is False
    with pytest.raises(ConflictError):
        safe_command.ensure_read_only_command(command)


def test_pipe_only_allows_output_filter_syntax():
    """管道后必须紧跟过滤词——逐段校验，杜绝"一次合法 + 一次夹带"。"""
    assert safe_command.is_read_only_command("display interface | include shutdown") is True
    assert safe_command.is_read_only_command("display interface | system-view") is False


def test_mutation_keyword_matching_uses_word_boundary():
    """关键字按词边界匹配：合法查询不被误杀，真正的变更动作仍被拦截。"""
    # 合法：saved-configuration 里 "save" 不是独立词
    assert safe_command.is_read_only_command("display saved-configuration") is True
    # 过滤条件里的 "save" 不在命令段内，不影响放行
    assert safe_command.is_read_only_command("display current-configuration | include save") is True
    # 真正夹带的变更动作仍然被拦
    assert safe_command.is_read_only_command("display interface reset counters") is False


def test_empty_command_handling():
    assert safe_command.ensure_read_only_command(None) is None
    assert safe_command.ensure_read_only_command("") is None
    assert safe_command.ensure_read_only_command("   ") is None
    with pytest.raises(ConflictError):
        safe_command.ensure_read_only_command("", allow_empty=False)
    with pytest.raises(ConflictError):
        safe_command.ensure_read_only_command(None, allow_empty=False)


def test_builtin_collect_commands_all_pass_whitelist():
    """内置采集命令必须全部落在白名单内（否则守卫会把正常采集拦死）。"""
    builtins = (
        list(collector_service._COMMAND_BY_CLI.values())
        + list(collector_service._ARP_COMMAND_BY_CLI.values())
        + list(collector_service._LLDP_COMMAND_BY_CLI.values())
        + list(collector_service._ROUTE_COMMAND_BY_CLI.values())
    )
    from app.services import status_collector

    builtins += list(status_collector.STATUS_COMMAND_BY_CLI.values())
    builtins += list(status_collector.FALLBACK_STATUS_COMMANDS)
    for command in builtins:
        assert safe_command.is_read_only_command(command) is True, command


# ---------------------------------------------------------------------------
# API 层：拒绝的命令不得落库、不得下发
# ---------------------------------------------------------------------------


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str, ip: str) -> int:
    resp = client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch", "management_ip": ip},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _create_credential(client: TestClient, headers: dict[str, str], device_id: int) -> int:
    resp = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "采集账号", "username": "admin", "secret": "Collect@123"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_collection_task_rejects_mutating_command_and_creates_nothing(client: TestClient):
    """创建采集任务时传入变更类命令 → 409，且任务**未创建**。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "白名单设备A", "192.0.2.61")
    credential_id = _create_credential(client, headers, device_id)
    before = client.get("/api/v1/collection/tasks", headers=headers).json()

    resp = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={
            "name": "越权采集任务", "task_type": "config",
            "device_id": device_id, "credential_id": credential_id,
            "command": "system-view",
        },
    )
    assert resp.status_code == 409, resp.text
    assert "只读" in resp.json()["message"]

    after = client.get("/api/v1/collection/tasks", headers=headers).json()
    assert len(after) == len(before)


def test_collection_task_rejects_command_injection(client: TestClient):
    """命令拼接同样在创建任务阶段被拦截。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "白名单设备B", "192.0.2.62")
    credential_id = _create_credential(client, headers, device_id)

    resp = client.post(
        "/api/v1/collection/tasks", headers=headers,
        json={
            "name": "拼接采集任务", "task_type": "config",
            "device_id": device_id, "credential_id": credential_id,
            "command": "display current-configuration; system-view",
        },
    )
    assert resp.status_code == 409, resp.text


def test_backup_collect_rejects_mutating_command_and_creates_no_backup(client: TestClient):
    """SSH 采集备份传入变更类命令 → 409，且**未产生任何备份**。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "白名单设备C", "192.0.2.63")
    credential_id = _create_credential(client, headers, device_id)

    resp = client.post(
        "/api/v1/backups/collect", headers=headers,
        json={
            "device_id": device_id, "credential_id": credential_id,
            "command": "delete flash:/config.zip",
        },
    )
    assert resp.status_code == 409, resp.text
    assert "只读" in resp.json()["message"]

    backups = client.get("/api/v1/backups", headers=headers, params={"device_id": device_id}).json()
    assert backups == []


def test_backup_collect_accepts_read_only_command(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """合法只读命令仍能正常采集（守卫不能误伤正常业务）。"""
    headers = _auth(client)
    seen: list[str] = []
    monkeypatch.setattr(
        collector_service, "_ssh_execute",
        lambda _db, _device_id, _credential_id, command: seen.append(command) or "hostname SW1\n",
    )
    device_id = _create_device(client, headers, "白名单设备D", "192.0.2.64")
    credential_id = _create_credential(client, headers, device_id)

    resp = client.post(
        "/api/v1/backups/collect", headers=headers,
        json={
            "device_id": device_id, "credential_id": credential_id,
            "command": "  display current-configuration  ",
        },
    )
    assert resp.status_code == 200, resp.text
    assert seen == ["display current-configuration"]
    assert resp.json()["source"] == "ssh"


def test_ssh_execute_guard_blocks_before_connecting(client: TestClient):
    """底层下发函数本身也带守卫：非法命令不会走到 SSH 连接。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "白名单设备E", "192.0.2.65")
    credential_id = _create_credential(client, headers, device_id)

    from app.core.database import get_db

    db = next(app.dependency_overrides[get_db]())
    try:
        with pytest.raises(ConflictError):
            collector_service._ssh_execute(db, device_id, credential_id, "system-view")
        with pytest.raises(ConflictError):
            collector_service._ssh_execute_many(
                db, device_id, credential_id, ["display interface", "save"]
            )
    finally:
        db.rollback()
        db.close()
