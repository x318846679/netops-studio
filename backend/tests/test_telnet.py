"""Telnet 远程运维测试。

覆盖：凭据协议字段与端口联动、telnet 会话建立与协议记录、
交互式登录（Username/Password）、命令执行（提示符判定、分页应答、
中文 GBK 解码）、IAC 协商过滤、终端读写接口。

用假 socket 驱动 TelnetConnection，无需真实 telnet 设备。
"""
from __future__ import annotations

import re
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import app
from app.models.assets import DeviceCredential, DeviceSession
from app.services import remote_service
from app.services.telnet_client import TelnetConnection, decode_device_output


class _FakeTelnetSocket:
    """模拟 telnet 设备：按脚本吐出数据，并回显收到的命令。"""

    def __init__(self, script: list[tuple[str, bytes]], idle_times_out: bool = False) -> None:
        self.script = list(script)
        self.sent: list[bytes] = []
        self.closed = False
        self._timeout: float | None = None
        self.idle_times_out = idle_times_out

    def settimeout(self, value: float | None) -> None:
        self._timeout = value

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, size: int) -> bytes:
        if not self.script:
            if self.idle_times_out:
                # 真实 telnet 设备空闲时 socket 超时（不返回 b""）
                raise socket.timeout("timed out")
            time.sleep(0.01)  # 模拟空闲，等待上层判定
            return b""
        delay, payload = self.script.pop(0)
        if delay:
            time.sleep(delay)
        return payload

    def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# TelnetConnection 底层
# ---------------------------------------------------------------------------


def test_iac_negotiation_is_stripped_and_answered():
    """服务端的 WILL/DO 协商应被过滤，并自动回复 DONT/WONT。"""
    sock = _FakeTelnetSocket([
        (0, b"user"), bytes((255, 251, 1)), b"name: ",  # WILL ECHO 夹在提示里
    ])
    conn = TelnetConnection(sock, "192.0.2.90", 23)
    clean = conn._strip_iac(b"user" + bytes((255, 251, 1)) + b"name: ")
    assert clean == b"username: "
    # WILL(251) → DONT(254)
    assert bytes((255, 254, 1)) in sock.sent


def test_login_sends_username_and_password():
    sock = _FakeTelnetSocket([
        (0, b"\r\nUsername: "),
        (0, b"\r\nPassword: "),
        (0, b"\r\n<SW1>"),
    ])
    conn = TelnetConnection(sock, "192.0.2.90", 23)
    conn.login("admin", "Pass@123", timeout=2.0)
    joined = b"".join(sock.sent)
    assert b"admin\r\n" in joined
    assert b"Pass@123\r\n" in joined


def test_login_password_prompt_with_login_spelling():
    """Cisco 的 login: 拼写也应识别。"""
    sock = _FakeTelnetSocket([
        (0, b"\r\nlogin: "),
        (0, b"\r\nPassword: "),
        (0, b"\r\nSW1>"),
    ])
    conn = TelnetConnection(sock, "192.0.2.90", 23)
    conn.login("cisco", "secret", timeout=2.0)
    assert b"cisco\r\n" in b"".join(sock.sent)


def test_exec_command_parses_prompt_and_paging():
    """命令回显 + 分页提示符 + 尾部提示符：应回送空格并产出干净输出。"""
    sock = _FakeTelnetSocket([
        (0, b"display interface\r\n"),
        (0, b"GigabitEthernet0/0/1 up\r\n"),
        (0, b"  ---- More ----\r\n"),
        (0, b"GigabitEthernet0/0/2 down\r\n"),
        (0, b"<SW1>"),
        (0.05, b""),
    ])
    conn = TelnetConnection(sock, "192.0.2.90", 23)
    # 先让命令回显标记生效
    output, stderr, code = conn.exec_command("display interface", idle_timeout=1.0, total_timeout=3.0)
    assert "GigabitEthernet0/0/1 up" in output
    assert "GigabitEthernet0/0/2 down" in output
    assert "---- More ----" not in output
    assert "<SW1>" not in output
    assert stderr == "" and code == 0
    # 检测到分页时回送了空格
    assert b" " in sock.sent


def test_terminal_recv_waits_through_idle_timeout():
    """回归：telnet 空闲超时不能返回空字节，否则交互终端一连接就断开。

    模拟真实场景：设备登录后静默（socket 持续超时），3 次超时后才有输出。
    """
    class _IdleThenDataSocket(_FakeTelnetSocket):
        def __init__(self):
            super().__init__([], idle_times_out=True)
            self.idle_count = 0

        def recv(self, size):
            self.idle_count += 1
            if self.idle_count <= 3:
                raise socket.timeout("timed out")
            return b"<SW1>display version\r\n"

    sock = _IdleThenDataSocket()
    conn = TelnetConnection(sock, "192.0.2.90", 23, timeout=0.05)
    # 阻塞读取：应跨越 3 次超时，最终拿到数据，而不是返回空
    data = conn.recv(1024)
    assert data == b"<SW1>display version\r\n"
    assert sock.idle_count == 4


def test_decode_device_output_gbk():
    """中文设备 GBK 输出应正确解码。"""
    assert decode_device_output("上网".encode("gbk")) == "上网"


def test_terminal_read_write_interface():
    conn = TelnetConnection(_FakeTelnetSocket([(0, b"hello\r\n")]), "192.0.2.90", 23)
    conn.send(b"display version\r")
    assert b"display version\r" in conn._sock.sent
    assert conn.recv(1024) == b"hello\r\n"
    # invoke_shell 返回自身，resize 空操作
    assert conn.invoke_shell(120, 32) is conn
    conn.resize_pty(80, 24)
    conn.close()
    assert conn._sock.closed


# ---------------------------------------------------------------------------
# API 层：凭据协议与会话
# ---------------------------------------------------------------------------


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict[str, str], name: str) -> int:
    resp = client.post(
        "/api/v1/assets/devices", headers=headers,
        json={"name": name, "device_type": "switch", "management_ip": "192.0.2.91"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_telnet_credential_defaults_to_port_23(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "telnet 凭据设备")
    resp = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={
            "device_id": device_id, "name": "telnet 账号",
            "username": "admin", "secret": "Pass@123", "protocol": "telnet",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["protocol"] == "telnet"
    assert resp.json()["port"] == 23

    ssh = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "ssh 账号", "username": "admin", "secret": "Pass@123"},
    )
    assert ssh.json()["protocol"] == "ssh"
    assert ssh.json()["port"] == 22


def test_credential_protocol_validation_rejects_unknown(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "协议校验设备")
    resp = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={
            "device_id": device_id, "name": "非法协议",
            "username": "admin", "secret": "x", "protocol": "http",
        },
    )
    assert resp.status_code == 422


def test_telnet_session_records_protocol(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """telnet 凭据建立会话后，会话记录 protocol 应为 telnet。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "telnet 会话设备")

    fake_conn = TelnetConnection(_FakeTelnetSocket([]), "192.0.2.91", 23)
    monkeypatch.setattr(remote_service, "connect_by_protocol", lambda *a, **k: fake_conn)

    cred = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={
            "device_id": device_id, "name": "telnet 会话账号",
            "username": "admin", "secret": "Pass@123", "protocol": "telnet",
        },
    ).json()

    opened = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": cred["id"]},
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["protocol"] == "telnet"

    db = next(app.dependency_overrides[get_db]())
    try:
        row = db.get(DeviceSession, opened.json()["id"])
        assert row.protocol == "telnet"
    finally:
        fake_conn.close()
        db.close()


def test_connect_by_protocol_dispatches(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """分派函数应按协议选择 SSH / telnet 连接。"""
    calls: list[str] = []

    def fake_ssh(*args, **kwargs):
        calls.append("ssh")
        return object()

    def fake_telnet(*args, **kwargs):
        calls.append("telnet")
        return object()

    monkeypatch.setattr(remote_service, "_ssh_connect", fake_ssh)
    monkeypatch.setattr(remote_service.TelnetConnection, "connect", fake_telnet)

    remote_service.connect_by_protocol("192.0.2.91", "ssh", 22, "u", "p")
    remote_service.connect_by_protocol("192.0.2.91", "telnet", 23, "u", "p")
    assert calls == ["ssh", "telnet"]


def test_config_collection_uses_telnet_for_telnet_credential(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """配置备份采集必须按凭据协议连接——telnet 凭据不能再用 SSH 连。

    回归：此前采集通道硬编码 _ssh_connect，telnet 设备返回 0xff（IAC），
    paramiko 报 "Error reading SSH protocol banner"，三台设备全部失败。
    """
    from app.services import collector_service

    headers = _auth(client)
    device_id = _create_device(client, headers, "telnet 采集设备")

    cred = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={
            "device_id": device_id, "name": "telnet 采集账号",
            "username": "admin", "secret": "Pass@123", "protocol": "telnet",
        },
    ).json()

    captured: dict[str, object] = {}

    def fake_connect(host, protocol, port, username, secret, timeout=10):
        captured["protocol"] = protocol
        captured["port"] = port
        # 返回一个 telnet 客户端，其 exec_command 走 telnet 分支
        return TelnetConnection(_FakeTelnetSocket([
            (0, b"display current-configuration\r\n"),
            (0, b"#\r\nhostname SW1\r\n"),
            (0, b"<SW1>"),
            (0.01, b""),
        ]), host, port)

    monkeypatch.setattr(remote_service, "connect_by_protocol", fake_connect)

    # 直接调用底层采集函数（不经 API 的备份去重），验证连接分派
    db = next(app.dependency_overrides[get_db]())
    try:
        output = collector_service._ssh_execute(
            db, device_id, cred["id"], "display current-configuration"
        )
    finally:
        db.close()

    assert captured["protocol"] == "telnet"
    assert captured["port"] == 23
    assert "hostname SW1" in output


def test_batch_collection_uses_telnet_with_multiple_commands(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """批量采集（多命令串行）也必须按 telnet 协议连接并自动登录。"""
    from app.services import collector_service

    headers = _auth(client)
    device_id = _create_device(client, headers, "telnet 批量采集设备")
    cred = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={
            "device_id": device_id, "name": "telnet 批量账号",
            "username": "admin", "secret": "Pass@123", "protocol": "telnet",
        },
    ).json()

    login_calls: list[str] = []

    def fake_connect(host, protocol, port, username, secret, timeout=10):
        login_calls.append(protocol)
        sock = _FakeTelnetSocket([
            (0, b"display current-configuration\r\n#\r\nhostname SW1\r\n<SW1>"),
            (0.01, b""),
            (0, b"display interface\r\nGE0/0/1 up\r\n<SW1>"),
            (0.01, b""),
        ])
        return TelnetConnection(sock, host, port)

    monkeypatch.setattr(remote_service, "connect_by_protocol", fake_connect)

    db = next(app.dependency_overrides[get_db]())
    try:
        outputs = collector_service._ssh_execute_many(
            db, device_id, cred["id"],
            ["display current-configuration", "display interface"],
        )
    finally:
        db.close()

    assert login_calls and all(p == "telnet" for p in login_calls)
    assert "hostname SW1" in outputs["display current-configuration"]
    assert "GE0/0/1 up" in outputs["display interface"]
