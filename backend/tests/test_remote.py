"""第七阶段：SSH 远程运维测试。"""
from __future__ import annotations

import socket
import threading
import time
from urllib.parse import quote

import paramiko
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import get_db
from app.core.errors import ConflictError
from app.main import app
from app.models.assets import DeviceCredential, DeviceSession
from app.services import legacy_ssh, remote_service


def _auth(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _login_token(client: TestClient) -> str:
    return client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "Admin@12345"}
    ).json()["access_token"]


def _create_device(client: TestClient, headers: dict[str, str], name: str, ip: str | None) -> int:
    payload = {"name": name, "device_type": "switch"}
    if ip:
        payload["management_ip"] = ip
    resp = client.post("/api/v1/assets/devices", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _create_credential(client: TestClient, headers: dict[str, str], device_id: int, name: str, secret: str = "S3cret!"):
    resp = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": name, "username": "admin", "secret": secret},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


class _FakeChannelStatus:
    """模拟 paramiko 的 exec 通道：一次性吐出固定输出后正常结束。"""

    def __init__(self, payload: bytes = b"") -> None:
        self._buffer = payload
        self._eof = False

    def recv_ready(self) -> bool:
        return bool(self._buffer)

    def recv(self, nbytes: int) -> bytes:
        data, self._buffer = self._buffer[:nbytes], self._buffer[nbytes:]
        if not self._buffer:
            self._eof = True
        return data

    def recv_stderr_ready(self) -> bool:
        return False

    def recv_stderr(self, nbytes: int) -> bytes:
        return b""

    def send(self, data: bytes) -> None:
        pass

    def exit_status_ready(self) -> bool:
        return self._eof and not self._buffer

    def recv_exit_status(self) -> int:
        return 0


class _FakePagingChannel:
    """模拟会分页的设备通道。

    真实华为 / 华三设备在 exec 通道下输出长文本时会分页，停在 ``---- More ----``
    等待按键继续；只有收到空格应答才会输出下一页。这里按同样的行为驱动，
    用于验证后端会自动应答分页并读完整份输出。

    ``chunk_size`` 用于模拟网络分片——同一页的输出可能被拆成多个数据块，
    分页提示符因此可能横跨两个块。
    """

    def __init__(self, pages: list[str], chunk_size: int = 4096) -> None:
        self._pages = list(pages)
        self._chunk_size = chunk_size
        self._buffer = ""
        self._offset = 0
        self.sent: list[bytes] = []
        self._load_page()

    def _load_page(self) -> None:
        if self._pages:
            self._buffer = self._pages.pop(0)
        else:
            self._buffer = ""
        self._offset = 0

    def recv_ready(self) -> bool:
        return bool(self._buffer)

    def recv(self, nbytes: int) -> bytes:
        size = min(self._chunk_size, nbytes)
        data = self._buffer[self._offset:self._offset + size]
        self._offset += len(data)
        if self._offset >= len(self._buffer):
            self._buffer = ""
        return data.encode("utf-8")

    def recv_stderr_ready(self) -> bool:
        return False

    def recv_stderr(self, nbytes: int) -> bytes:
        return b""

    def send(self, data: bytes) -> None:
        self.sent.append(data)
        # 应答后继续输出下一页；本页未读完的残留内容不能丢
        remainder = self._buffer[self._offset:]
        if self._pages:
            self._buffer = remainder + self._pages.pop(0)
            self._offset = 0
        else:
            self._buffer = remainder

    def exit_status_ready(self) -> bool:
        return not self._pages and not self._buffer

    def recv_exit_status(self) -> int:
        return 0


class _StuckChannel:
    """模拟设备挂起：既不输出数据也不结束通道。"""

    def recv_ready(self) -> bool:
        return False

    def recv(self, nbytes: int) -> bytes:
        return b""

    def recv_stderr_ready(self) -> bool:
        return False

    def recv_stderr(self, nbytes: int) -> bytes:
        return b""

    def exit_status_ready(self) -> bool:
        return False


def test_exec_channel_strips_device_banner_prompt_and_echo():
    """设备的登录 banner、命令提示符、命令回显与日志时间戳都不是配置内容，必须剔除。

    banner 里含登录时间、输出行带时间戳，留着会让每次采集都产生虚假的版本差异。
    """
    channel = _FakeChannelStatus(
        b"\r\n"
        b"*************************************************************************\r\n"
        b"*         Copyright (C) 2014-2023 Huawei Technologies Co., Ltd.         *\r\n"
        b"*************************************************************************\r\n"
        b"\r\n"
        b"Info: The max number of VTY users is 10, and the number\r\n"
        b"      of current VTY users on line is 1.\r\n"
        b"      The current login time is 2026-12-02 21:47:44+00:00.\r\n"
        b"<DALFW01>display current-configuration\r\n"
        b"2026-12-02 21:47:44.500 \r\n"
        b"!Software Version V600R007C20SPC605\r\n"
        b"#\r\n"
        b"sysname CORE\r\n"
        b"return\r\n"
        b"<DALFW01>"
    )
    output, _error = remote_service.read_exec_channel(
        channel, command="display current-configuration", idle_timeout=1.0, total_timeout=5.0
    )

    assert output == "!Software Version V600R007C20SPC605\r\n#\r\nsysname CORE\r\nreturn\r\n"
    assert "DALFW01" not in output
    assert "login time" not in output
    assert "2026-12-02" not in output


def test_exec_channel_preserves_trailing_newline():
    """采集到的配置要保留原始换行结构，不能在清洗过程中丢字符。"""
    channel = _FakeChannelStatus(b"hostname SW1\nvlan 10\n")
    output, _error = remote_service.read_exec_channel(channel, idle_timeout=1.0, total_timeout=5.0)

    assert output == "hostname SW1\nvlan 10\n"


def test_exec_channel_answers_device_paging_prompt():
    """设备分页时必须自动回送按键继续，否则通道不会关闭、读取必然超时。"""
    channel = _FakePagingChannel([
        "hostname SW1\n  ---- More ----\n",
        "vlan 10\ninterface GE1/0/1\n",
    ])
    output, error = remote_service.read_exec_channel(channel, idle_timeout=1.0, total_timeout=5.0)

    assert channel.sent == [b" "]
    assert error == ""
    assert "hostname SW1" in output
    assert "vlan 10" in output
    # 分页提示符是交互噪音，不能留在采集到的配置文本里
    assert "---- More ----" not in output


def test_exec_channel_paging_prompt_split_across_chunks():
    """分页提示符被拆到两个数据块里也要能识别并应答（网络分片场景）。"""
    channel = _FakePagingChannel(
        ["sysname CORE\n---- More ----\n", "interface Vlanif10\n"],
        chunk_size=8,
    )
    output, _error = remote_service.read_exec_channel(channel, idle_timeout=1.0, total_timeout=5.0)

    assert channel.sent == [b" "]
    assert "interface Vlanif10" in output
    assert "---- More ----" not in output


def test_exec_channel_idle_timeout_raises_business_error():
    """设备无输出也不结束时，抛业务异常而不是让 paramiko 的 timeout 冒泡成 500。"""
    with pytest.raises(ConflictError) as exc:
        remote_service.read_exec_channel(_StuckChannel(), idle_timeout=0.2, total_timeout=5.0)
    assert "超时" in exc.value.message


def test_exec_command_read_wraps_ssh_timeout():
    """paramiko 的 socket.timeout 必须被转换成可读的 ConflictError。"""
    class _TimeoutClient:
        def exec_command(self, command, timeout=None):
            raise socket.timeout()

    with pytest.raises(ConflictError) as exc:
        remote_service.exec_command_read(_TimeoutClient(), "display current-configuration")
    assert "超时" in exc.value.message


def test_exec_command_read_wraps_ssh_exception():
    class _BrokenClient:
        def exec_command(self, command, timeout=None):
            raise paramiko.SSHException("Channel closed.")

    with pytest.raises(ConflictError) as exc:
        remote_service.exec_command_read(_BrokenClient(), "display current-configuration")
    assert "SSH 执行失败" in exc.value.message


def test_connect_by_protocol_retries_transient_reset(monkeypatch: pytest.MonkeyPatch):
    """设备偶发 TCP RST（10054）时短退避重试一次，避免整批采集误判失败。"""
    calls: list[int] = []
    sleeps: list[float] = []

    def _unstable_connect(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("[WinError 10054] 远程主机强迫关闭了一个现有的连接。")
        return "connected"

    monkeypatch.setattr(remote_service, "_ssh_connect", _unstable_connect)
    monkeypatch.setattr(remote_service.time, "sleep", lambda seconds: sleeps.append(seconds))

    assert remote_service.connect_by_protocol("192.0.2.1", "ssh", 22, "admin", "secret") == "connected"
    assert len(calls) == 2
    assert sleeps == [1.0]


def test_no_valid_connections_error_explains_network_cause(monkeypatch: pytest.MonkeyPatch):
    """NoValidConnectionsError 的 errno 为 None，必须展开底层拒绝原因。"""
    underlying = ConnectionRefusedError(10061, "由于目标计算机积极拒绝，无法连接")
    exc = paramiko.ssh_exception.NoValidConnectionsError({("172.16.111.21", 22): underlying})
    message = remote_service.format_connection_error("ssh", exc)

    assert "SSH 连接失败" in message
    assert "用户名/密码尚未参与验证" in message
    assert "172.16.111.21:22" in message
    assert "目标计算机积极拒绝" in message
    assert remote_service.is_transient_connection_error(exc) is True


def test_connect_by_protocol_retries_no_valid_connections(monkeypatch: pytest.MonkeyPatch):
    """网络瞬断导致的连接失败应短退避重试，但仍不重试认证失败。"""
    calls: list[int] = []
    sleeps: list[float] = []

    def _unstable_connect(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            underlying = ConnectionRefusedError(10061, "由于目标计算机积极拒绝，无法连接")
            raise paramiko.ssh_exception.NoValidConnectionsError({("192.0.2.3", 22): underlying})
        return "connected"

    monkeypatch.setattr(remote_service, "_ssh_connect", _unstable_connect)
    monkeypatch.setattr(remote_service.time, "sleep", lambda seconds: sleeps.append(seconds))

    assert remote_service.connect_by_protocol("192.0.2.3", "ssh", 22, "admin", "secret") == "connected"
    assert len(calls) == 2
    assert sleeps == [1.0]


def test_connect_by_protocol_does_not_retry_auth_failure(monkeypatch: pytest.MonkeyPatch):
    """认证失败不是瞬时网络抖动，不能盲目重试以免触发设备锁定。"""
    calls: list[int] = []

    def _bad_auth(*args, **kwargs):
        calls.append(1)
        raise paramiko.AuthenticationException("认证失败")

    monkeypatch.setattr(remote_service, "_ssh_connect", _bad_auth)
    with pytest.raises(paramiko.AuthenticationException):
        remote_service.connect_by_protocol("192.0.2.2", "ssh", 22, "admin", "wrong")

    assert len(calls) == 1


class _FakeStream:
    def __init__(self, value: str) -> None:
        self._value = value.encode("utf-8")
        self.channel = _FakeChannelStatus(self._value)

    def read(self) -> bytes:
        return self._value


class _FakeSshClient:
    def exec_command(self, command: str, timeout: int | None = None):
        return None, _FakeStream("command ok\n"), _FakeStream("")

    def invoke_shell(self, width=None, height=None):
        return object()

    def close(self) -> None:
        pass


def test_credential_crud_encryption(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "远程设备A", "192.0.2.10")

    created = _create_credential(client, headers, device_id, "主账号")
    assert created["has_secret"] is True
    assert "secret" not in created
    assert created["key_source"] in {"dpapi", "keyfile"}

    duplicate = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "主账号", "username": "admin", "secret": "x"},
    )
    assert duplicate.status_code == 409

    db = next(app.dependency_overrides[get_db]())
    try:
        row = db.get(DeviceCredential, created["id"])
        assert row is not None
        assert "S3cret!" not in row.secret_ciphertext
        assert row.secret_nonce
    finally:
        db.close()

    updated = client.put(
        f"/api/v1/remote/credentials/{created['id']}", headers=headers,
        json={"username": "netops", "secret": "Changed@123"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["username"] == "netops"

    listed = client.get("/api/v1/remote/credentials", headers=headers, params={"device_id": device_id})
    assert len(listed.json()) == 1

    deleted = client.delete(f"/api/v1/remote/credentials/{created['id']}", headers=headers)
    assert deleted.status_code == 200
    assert client.get("/api/v1/remote/credentials", headers=headers, params={"device_id": device_id}).json() == []


def test_session_lifecycle_and_command(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = _auth(client)
    monkeypatch.setattr(remote_service, "_ssh_connect", lambda *args, **kwargs: _FakeSshClient())
    device_id = _create_device(client, headers, "远程设备B", "192.0.2.11")
    credential = _create_credential(client, headers, device_id, "会话账号")

    opened = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": credential["id"]},
    )
    assert opened.status_code == 200, opened.text
    session_id = opened.json()["id"]
    assert opened.json()["status"] == "active"
    assert opened.json()["remote_addr"] == "192.0.2.11"

    result = client.post(
        f"/api/v1/remote/sessions/{session_id}/commands", headers=headers,
        json={"command": "show version", "timeout": 5},
    )
    assert result.status_code == 200
    assert result.json()["stdout"] == "command ok\n"
    assert result.json()["exit_code"] == 0

    sessions = client.get("/api/v1/remote/sessions", headers=headers).json()
    assert any(s["id"] == session_id for s in sessions)

    closed = client.delete(f"/api/v1/remote/sessions/{session_id}", headers=headers)
    assert closed.status_code == 200
    after = client.get("/api/v1/remote/sessions", headers=headers).json()
    assert next(s for s in after if s["id"] == session_id)["status"] == "disconnected"

    retry = client.post(
        f"/api/v1/remote/sessions/{session_id}/commands", headers=headers,
        json={"command": "show version"},
    )
    assert retry.status_code == 409


def test_session_requires_address_and_handles_failure(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = _auth(client)
    no_ip = _create_device(client, headers, "无地址设备", None)
    credential = _create_credential(client, headers, no_ip, "无地址账号")
    resp = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": credential["id"]},
    )
    assert resp.status_code == 409
    assert "管理地址" in resp.json()["message"]

    device_id = _create_device(client, headers, "连接失败设备", "192.0.2.12")
    failed_cred = _create_credential(client, headers, device_id, "失败账号")

    def _fail(*args, **kwargs):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(remote_service, "_ssh_connect", _fail)
    failed = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": failed_cred["id"]},
    )
    assert failed.status_code == 409
    assert "SSH 连接失败" in failed.json()["message"]

    db = next(app.dependency_overrides[get_db]())
    try:
        count = db.scalar(select(DeviceSession).where(DeviceSession.device_id == device_id))
        assert count is None
    finally:
        db.close()


def test_device_delete_check_includes_remote_objects(client: TestClient):
    headers = _auth(client)
    device_id = _create_device(client, headers, "删除保护设备", "192.0.2.13")
    _create_credential(client, headers, device_id, "保护账号")
    check = client.get(f"/api/v1/assets/devices/{device_id}/delete-check", headers=headers)
    assert check.status_code == 200
    assert check.json()["can_delete"] is False
    assert any("SSH 凭据" in reason for reason in check.json()["reasons"])


def test_websocket_terminal(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    headers = _auth(client)
    monkeypatch.setattr(remote_service, "_ssh_connect", lambda *args, **kwargs: _FakeSshClient())
    device_id = _create_device(client, headers, "终端设备", "192.0.2.14")
    credential = _create_credential(client, headers, device_id, "终端账号")
    opened = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": credential["id"]},
    )
    session_id = opened.json()["id"]

    monkeypatch.setattr(remote_service, "open_shell", lambda db, sid, **kwargs: object())
    monkeypatch.setattr(remote_service, "write_shell", lambda sid, data: None)
    delivered = False

    def _read_shell(_channel):
        nonlocal delivered
        if not delivered:
            delivered = True
            return b"$ pwd\n/home/admin\n"
        return b""

    monkeypatch.setattr(remote_service, "read_shell", _read_shell)
    token = quote(_login_token(client))
    with client.websocket_connect(f"/api/v1/remote/ws/sessions/{session_id}?token={token}") as ws:
        ws.send_text("pwd\n")
        assert "$ pwd" in ws.receive_text()


def test_websocket_terminal_passes_raw_bytes_to_device(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """终端仿真（xterm.js）把用户按键原样透传：Tab、Ctrl+C、方向键、ANSI 转义
    都必须原样写入设备 shell，后端不得追加换行或做字符加工。"""
    headers = _auth(client)
    monkeypatch.setattr(remote_service, "_ssh_connect", lambda *args, **kwargs: _FakeSshClient())
    device_id = _create_device(client, headers, "补全设备", "192.0.2.15")
    credential = _create_credential(client, headers, device_id, "补全账号")
    opened = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": credential["id"]},
    )
    session_id = opened.json()["id"]

    monkeypatch.setattr(remote_service, "open_shell", lambda db, sid, **kwargs: object())
    written: list[str] = []
    monkeypatch.setattr(remote_service, "write_shell", lambda sid, data: written.append(data))

    # read_shell 阻塞直到测试放行，确保接收循环处理完所有消息后再结束
    release = threading.Event()

    def _read_shell(_channel):
        release.wait(timeout=5)
        return b""

    monkeypatch.setattr(remote_service, "read_shell", _read_shell)
    token = quote(_login_token(client))
    with client.websocket_connect(f"/api/v1/remote/ws/sessions/{session_id}?token={token}") as ws:
        ws.send_text("\t")                 # Tab 补全
        ws.send_text("\x03")               # Ctrl+C 中断
        ws.send_text("\x1b[D")             # 方向键左
        ws.send_text("display version")    # 普通命令（xterm 会自行补 \\r）
        for _ in range(60):
            if len(written) >= 4:
                break
            time.sleep(0.05)
        release.set()

    assert "\t" in written
    assert "\x03" in written
    assert "\x1b[D" in written
    assert "display version" in written
    # 所有内容原样透传，后端不得追加换行
    assert "\t\n" not in written
    assert "\x03\n" not in written
    assert "display version\n" not in written


def test_websocket_terminal_control_frame_resizes_device(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """以 \\x00 开头的 JSON 控制帧（resize）不得写入设备 shell，
    而应转成对设备终端尺寸的调整。"""
    headers = _auth(client)
    monkeypatch.setattr(remote_service, "_ssh_connect", lambda *args, **kwargs: _FakeSshClient())
    device_id = _create_device(client, headers, "尺寸设备", "192.0.2.16")
    credential = _create_credential(client, headers, device_id, "尺寸账号")
    opened = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": credential["id"]},
    )
    session_id = opened.json()["id"]

    monkeypatch.setattr(remote_service, "open_shell", lambda db, sid, **kwargs: object())
    written: list[str] = []
    monkeypatch.setattr(remote_service, "write_shell", lambda sid, data: written.append(data))
    resized: list[tuple[int, int]] = []
    monkeypatch.setattr(
        remote_service, "resize_shell", lambda sid, w, h: resized.append((w, h))
    )

    release = threading.Event()

    def _read_shell(_channel):
        release.wait(timeout=5)
        return b""

    monkeypatch.setattr(remote_service, "read_shell", _read_shell)
    token = quote(_login_token(client))
    with client.websocket_connect(f"/api/v1/remote/ws/sessions/{session_id}?token={token}") as ws:
        ws.send_text('\x00{"type":"resize","cols":100,"rows":40}')
        ws.send_text("display version")
        for _ in range(60):
            if resized and written:
                break
            time.sleep(0.05)
        release.set()

    assert (100, 40) in resized
    # 控制帧本身不得写入设备 shell
    assert not any("resize" in item for item in written)
    assert "display version" in written


def test_open_shell_requests_pty_with_size(monkeypatch: pytest.MonkeyPatch):
    """真实网络设备要求 PTY；invoke_shell 必须带尺寸参数。"""
    captured: dict[str, object] = {}

    class _ShellClient:
        def invoke_shell(self, width=None, height=None):
            captured["width"] = width
            captured["height"] = height
            return object()

    handle = remote_service.SshSessionHandle(
        client=_ShellClient(), host="192.0.2.20", port=22, username="admin", credential_id=1
    )
    with remote_service._SESSION_LOCK:
        remote_service._SESSION_HANDLES[7] = handle

    class _Session:
        id = 7
        status = "active"

    monkeypatch.setattr(remote_service, "get_session", lambda db, sid: _Session())
    try:
        remote_service.open_shell(None, 7, width=100, height=40)
        assert captured["width"] == 100
        assert captured["height"] == 40
    finally:
        with remote_service._SESSION_LOCK:
            remote_service._SESSION_HANDLES.pop(7, None)


#: 真实设备（华为 USG6000E）输出里的 GBK 字节——``上网`` 的 GBK 编码。
#: 采集到的配置里中文显示成 ``ip address-set  type object`` 就是因为
#: 这些字节被按 UTF-8 解码了。
GBK_ADDRESS_SET = b"ip address-set \xc9\xcf\xcd\xf8 type object\r\n"


def test_decode_device_output_reads_gbk_chinese():
    """GBK 编码的中文必须解出「上网」，不能变成替换字符。

    这是中文网络设备（华为 / 华三）最常见的编码：设备用 GBK 输出中文，
    后端若固定按 UTF-8 解码，配置里的中文就会整段变成 ``�``。
    """
    text = remote_service.decode_device_output(GBK_ADDRESS_SET)

    assert text == "ip address-set 上网 type object\r\n"
    assert "�" not in text


def test_decode_device_output_keeps_utf8_unchanged():
    """UTF-8 设备（Linux 跳板机等）的输出不能被改动。"""
    text = remote_service.decode_device_output("设备配置已保存\r\nhostname SW1\r\n".encode("utf-8"))

    assert text == "设备配置已保存\r\nhostname SW1\r\n"
    assert "�" not in text


def test_decode_device_output_pure_ascii():
    """纯 ASCII 输出在两种编码下都一致，不能引入任何变化。"""
    assert remote_service.decode_device_output(b"hostname SW1\r\n") == "hostname SW1\r\n"


def test_decode_device_output_empty():
    assert remote_service.decode_device_output(b"") == ""


def test_exec_channel_decodes_gbk_chinese():
    """采集通道拿到 GBK 中文时，输出里必须是「上网」而不是乱码。

    这条路径直接决定备份到数据库的配置文本——乱码会固化进备份版本。
    """
    channel = _FakeChannelStatus(
        b"sysname CORE\r\n"
        + GBK_ADDRESS_SET
        + b"interface Vlanif10\r\n"
    )
    output, _error = remote_service.read_exec_channel(channel, idle_timeout=1.0, total_timeout=5.0)

    assert "ip address-set 上网 type object" in output
    assert "�" not in output


def test_device_stream_decoder_handles_gbk_chinese():
    """流式解码器必须能识别 GBK 并解出中文。"""
    decoder = remote_service.DeviceStreamDecoder()

    text = decoder.decode(GBK_ADDRESS_SET)

    assert "上网" in text
    assert "�" not in text
    assert decoder.encoding == "gb18030"


def test_device_stream_decoder_splits_gbk_across_chunks():
    """汉字被网络分片切在两块之间时不能产生替换字符。

    GBK 的一个汉字占 2 字节，切在两块之间是真实会发生的场景。
    """
    decoder = remote_service.DeviceStreamDecoder()
    payload = GBK_ADDRESS_SET

    pieces = []
    for index in range(0, len(payload), 3):
        pieces.append(decoder.decode(payload[index:index + 3]))
    pieces.append(decoder.flush())

    text = "".join(pieces)
    assert "ip address-set 上网 type object" in text
    assert "�" not in text


def test_device_stream_decoder_splits_utf8_across_chunks():
    """UTF-8 汉字（3 字节）被切在多块之间时同样不能丢字。"""
    decoder = remote_service.DeviceStreamDecoder()
    payload = "设备配置已保存".encode("utf-8")

    pieces = []
    for index in range(0, len(payload), 2):
        pieces.append(decoder.decode(payload[index:index + 2]))
    pieces.append(decoder.flush())

    text = "".join(pieces)
    assert "设备配置已保存" in text
    assert "�" not in text


def test_device_stream_decoder_emits_ascii_without_waiting():
    """纯 ASCII 内容立即输出——终端提示符不能等下一块数据才显示。"""
    decoder = remote_service.DeviceStreamDecoder()

    assert decoder.decode(b"<CORE>display version\r\n") == "<CORE>display version\r\n"


def test_device_stream_decoder_flushes_incomplete_tail():
    """通道关闭时残留的半个字符要输出，不能静默丢弃。

    纯 ASCII 内容在编码判定前就已输出，因此这里用「汉字被切断一半」的场景：
    编码已判定为 GBK，但末尾只剩半个字，flush 要把它按替换字符吐出来。
    """
    decoder = remote_service.DeviceStreamDecoder()
    decoder.decode(GBK_ADDRESS_SET)
    # 「上」的 GBK 两字节只送来第一个字节
    pending = decoder.decode(b"\xc9")

    assert pending == ""
    assert decoder.flush() == "�"


def test_websocket_terminal_decodes_gbk_chinese(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """在线 CLI 终端收到 GBK 中文时，前端拿到的必须是「上网」而不是乱码。"""
    headers = _auth(client)
    monkeypatch.setattr(remote_service, "_ssh_connect", lambda *args, **kwargs: _FakeSshClient())
    device_id = _create_device(client, headers, "编码设备", "192.0.2.17")
    credential = _create_credential(client, headers, device_id, "编码账号")
    opened = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": credential["id"]},
    )
    session_id = opened.json()["id"]

    monkeypatch.setattr(remote_service, "open_shell", lambda db, sid, **kwargs: object())
    monkeypatch.setattr(remote_service, "write_shell", lambda sid, data: None)

    def _read_shell(_channel):
        return GBK_ADDRESS_SET

    monkeypatch.setattr(remote_service, "read_shell", _read_shell)
    token = quote(_login_token(client))
    with client.websocket_connect(f"/api/v1/remote/ws/sessions/{session_id}?token={token}") as ws:
        received = ws.receive_text()

    assert "上网" in received
    assert "�" not in received

# ---------- 遗留 SSH 算法（老旧设备）兼容 ----------

class _LegacyOnlyServer(paramiko.ServerInterface):
    """只提供老算法的"老旧设备"SSH 服务端，验证客户端可协商成功。"""

    def check_auth_password(self, username: str, password: str) -> int:
        if username == "legacy" and password == "secret":
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username: str) -> str:
        return "password"

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_SUCCEEDED


def _start_legacy_ssh_server(tmp_path) -> tuple[int, threading.Thread]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    # 服务端缺少 moduli 素数包时，paramiko 会主动放弃 group-exchange 算法；
    # 这里注入一个包含 2048 位素数的临时 moduli 文件，保证服务端不会丢算法。
    group14_hex = hex(paramiko.RSAKey.generate(2048).public_numbers.n)[2:]
    moduli = tmp_path / "moduli"
    moduli.write_text(
        f"20000101000000 2 6 100 2048 2 {group14_hex}\n", encoding="utf-8"
    )
    paramiko.Transport.load_server_moduli(str(moduli))

    def run() -> None:
        try:
            conn, _addr = listener.accept()
            transport = paramiko.Transport(conn)
            # 服务端用 ssh-rsa（SHA-1）签名：换用兼容实现，否则新 paramiko 无法签名
            host_key = paramiko.RSAKey.generate(2048)
            host_key.__class__ = legacy_ssh.SSHRSAHostKey
            transport.add_server_key(host_key)
            # 模拟老旧设备：只提供 group-exchange-sha1 / group1-sha1 与 ssh-rsa 主机密钥
            transport._preferred_kex = (
                "diffie-hellman-group-exchange-sha1",
                "diffie-hellman-group1-sha1",
            )
            transport._preferred_keys = ("ssh-rsa",)
            transport.start_server(server=_LegacyOnlyServer())
            while transport.is_active():
                time.sleep(0.1)
        except Exception:
            pass
        finally:
            listener.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return port, thread


def test_ssh_negotiates_legacy_kex_and_ssh_rsa_host_key(tmp_path):
    from app.services import legacy_ssh

    legacy_ssh.register_legacy_ssh_algorithms()
    for name in legacy_ssh.LEGACY_KEX_ALGORITHMS:
        assert name in paramiko.Transport._preferred_kex
    assert "ssh-rsa" in paramiko.Transport._preferred_keys

    port, _thread = _start_legacy_ssh_server(tmp_path)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            "127.0.0.1", port=port, username="legacy", password="secret",
            timeout=10, allow_agent=False, look_for_keys=False,
        )
        # 服务端只提供老算法：握手成功本身就证明客户端协商并验证了遗留 KEX 与 ssh-rsa
        assert client.get_transport().is_active()
    finally:
        client.close()


def test_open_remote_session_rejects_rdp_credential(client: TestClient):
    """RDP 凭据不能走 SSH/Telnet 会话，应给出明确提示而不是尝试 SSH 连接。"""
    headers = _auth(client)
    device_id = _create_device(client, headers, "RDP协议测试设备", "127.0.0.1")
    saved = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session", headers=headers,
        json={"username": "administrator", "password": "Rdp@12345", "save_credentials": True},
    )
    assert saved.status_code == 200, saved.text
    creds = client.get(
        "/api/v1/remote/credentials", headers=headers, params={"device_id": device_id}
    ).json()
    rdp_cred = next(item for item in creds if item["protocol"] == "rdp")
    resp = client.post(
        "/api/v1/remote/sessions", headers=headers,
        json={"credential_id": rdp_cred["id"]},
    )
    assert resp.status_code == 409, resp.text
    message = resp.json()["message"]
    assert "RDP" in message
    assert "SSH" in message
    assert "WinError" not in message


def _decode_graphical_token(token: str, key_file) -> dict:
    import base64
    import json

    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    envelope = json.loads(base64.b64decode(token))
    key = base64.b64decode(key_file.read_text(encoding="ascii"))
    decryptor = Cipher(algorithms.AES(key), modes.CBC(base64.b64decode(envelope["iv"]))).decryptor()
    padded = decryptor.update(base64.b64decode(envelope["value"])) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return json.loads((unpadder.update(padded) + unpadder.finalize()).decode("ascii"))


def test_graphical_rdp_vnc_credentials_and_session(client: TestClient, monkeypatch, tmp_path):
    """RDP/VNC 凭据统一在远程运维模块管理，并可签发对应 type 的 H5 图形会话。"""
    from app.services import rdp_gateway_service

    key_file = tmp_path / "rdp_gateway.key"
    monkeypatch.setattr(rdp_gateway_service, "KEY_FILE", key_file)
    headers = _auth(client)
    device_id = _create_device(client, headers, "图形会话测试设备", "192.168.20.30")

    # 协议默认端口与校验规则
    for protocol, port in (("rdp", 3389), ("vnc", 5900)):
        resp = client.post(
            "/api/v1/remote/credentials", headers=headers,
            json={"device_id": device_id, "name": f"{protocol.upper()}凭据",
                  "username": "ops", "secret": f"{protocol}Pass!", "protocol": protocol},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["port"] == port
        assert resp.json()["protocol"] == protocol
    # VNC 可留空用户名，但必须填写密码
    vnc_only = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "VNC仅密码凭据", "protocol": "vnc", "secret": "vncOnly!"},
    )
    assert vnc_only.status_code == 200, vnc_only.text
    assert vnc_only.json()["username"] == ""
    assert vnc_only.json()["has_secret"] is True
    assert vnc_only.json()["port"] == 5900
    # VNC 缺密码、SSH 缺密码均拒绝
    bad_vnc = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "缺密码VNC", "protocol": "vnc", "port": 5901},
    )
    assert bad_vnc.status_code == 422
    bad = client.post(
        "/api/v1/remote/credentials", headers=headers,
        json={"device_id": device_id, "name": "缺密码SSH", "protocol": "ssh", "username": "admin"},
    )
    assert bad.status_code == 422

    creds = client.get(
        "/api/v1/remote/credentials", headers=headers, params={"device_id": device_id}
    ).json()
    assert {c["protocol"] for c in creds} >= {"rdp", "vnc"}
    assert all("secret" not in c and "password" not in c for c in creds)

    # 从远程运维模块签发 RDP 图形会话
    rdp_cred = next(c for c in creds if c["protocol"] == "rdp")
    rdp_session = client.post(
        "/api/v1/remote/graphical-session", headers=headers,
        json={"credential_id": rdp_cred["id"]},
    )
    assert rdp_session.status_code == 200, rdp_session.text
    assert rdp_session.json()["protocol"] == "rdp"
    rdp_conn = _decode_graphical_token(rdp_session.json()["token"], key_file)["connection"]
    assert rdp_conn["type"] == "rdp"
    # guacamole-lite 只从 settings 逐项取 connect 参数，type 必须同时存在于 settings 中
    assert rdp_conn["settings"]["type"] == "rdp"
    assert rdp_conn["settings"]["hostname"] == "192.168.20.30"
    assert rdp_conn["settings"]["port"] == "3389"
    assert rdp_conn["settings"]["username"] == "ops"
    assert rdp_conn["settings"]["password"] == "rdpPass!"
    assert rdp_conn["settings"]["session_id"] == f"device-{device_id}-rdp"

    # 从设备侧旧入口签发 VNC 图形会话（指定凭据）
    vnc_cred = next(c for c in creds if c["protocol"] == "vnc" and c["username"] == "ops")
    vnc_session = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session", headers=headers,
        json={"protocol": "vnc", "credential_id": vnc_cred["id"]},
    )
    assert vnc_session.status_code == 200, vnc_session.text
    assert vnc_session.json()["protocol"] == "vnc"
    assert vnc_session.json()["target"] == "192.168.20.30:5900"
    vnc_conn = _decode_graphical_token(vnc_session.json()["token"], key_file)["connection"]
    assert vnc_conn["type"] == "vnc"
    assert vnc_conn["settings"]["type"] == "vnc"
    assert vnc_conn["settings"]["port"] == "5900"
    assert vnc_conn["settings"]["password"] == "vncPass!"
    assert vnc_conn["settings"]["session_id"] == f"device-{device_id}-vnc"

    # VNC 仅密码凭据（无用户名）可签发
    vnc_only_session = client.post(
        "/api/v1/remote/graphical-session", headers=headers,
        json={"credential_id": vnc_only.json()["id"]},
    )
    assert vnc_only_session.status_code == 200, vnc_only_session.text
    only_settings = _decode_graphical_token(vnc_only_session.json()["token"], key_file)["connection"]["settings"]
    assert only_settings["username"] == ""
    assert only_settings["password"] == "vncOnly!"

    # VNC 临时登录：只填密码不填用户名即可签发，并支持自定义端口 5901
    vnc_temp = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session", headers=headers,
        json={"protocol": "vnc", "password": "TempVnc!", "port": 5901, "save_credentials": False},
    )
    assert vnc_temp.status_code == 200, vnc_temp.text
    assert vnc_temp.json()["target"] == "192.168.20.30:5901"
    temp_settings = _decode_graphical_token(vnc_temp.json()["token"], key_file)["connection"]["settings"]
    assert temp_settings["username"] == ""
    assert temp_settings["password"] == "TempVnc!"
    assert temp_settings["port"] == "5901"

    # 无已保存凭据的 VNC 设备：不填密码时明确提示必填密码
    bare_device_id = _create_device(client, headers, "VNC无凭据设备", "192.168.20.31")
    vnc_no_pass = client.post(
        f"/api/v1/assets/devices/{bare_device_id}/rdp-session", headers=headers,
        json={"protocol": "vnc", "save_credentials": False},
    )
    assert vnc_no_pass.status_code == 409
    assert "VNC 密码" in vnc_no_pass.json()["message"]
    # RDP 仍要求用户名
    rdp_no_user = client.post(
        f"/api/v1/assets/devices/{device_id}/rdp-session", headers=headers,
        json={"protocol": "rdp", "password": "RdpPass!", "save_credentials": False},
    )
    assert rdp_no_user.status_code == 409
    assert "用户名" in rdp_no_user.json()["message"]

    # SSH 凭据不能用于 H5 图形会话
    ssh_cred = _create_credential(client, headers, device_id, "普通SSH")
    unsupported = client.post(
        "/api/v1/remote/graphical-session", headers=headers,
        json={"credential_id": ssh_cred["id"]},
    )
    assert unsupported.status_code == 409

    # 查询设备已保存凭据信息按协议区分，并返回端口
    rdp_info = client.get(
        f"/api/v1/assets/devices/{device_id}/rdp-credential", headers=headers,
        params={"protocol": "vnc"},
    ).json()
    assert rdp_info["credential_id"] in {vnc_cred["id"], vnc_only.json()["id"]}
    assert rdp_info["credential_id"] != rdp_cred["id"]
    assert rdp_info["port"] == 5900
