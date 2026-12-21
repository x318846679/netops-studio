"""轻量 Telnet 客户端（基于 socket，不依赖 Python 3.13 已移除的 telnetlib）。

网络设备（华为 / 华三 / Cisco）的 Telnet 与 SSH 有两个关键差异：

1. **登录是交互式的**：连上后设备先发 ``Username:`` / ``login:``，再发
   ``Password:``，需要自动应答；SSH 则在握手阶段完成认证。
2. **没有独立的 exec 通道**：命令只能在交互 shell 里发送，再一直读到
   提示符重新出现才算结束；长输出还会停在 ``---- More ----`` 等按键。

本模块把这两点封装成与 paramiko 相似的接口，让上层 ``remote_service``
可以按凭据协议统一分派，而不必到处写 if/else。

与采集通道的关系：采集的**只读白名单**在上层 ``collector_service`` 完成，
本模块只负责传输，不区分命令语义——因此 telnet 采集同样受白名单约束。
"""
from __future__ import annotations

import re
import socket
import time
from typing import Any

# Telnet 协议基本常量
_IAC = 255  # Interpret As Command
_DONT, _DO, _WONT, _WILL = 254, 253, 252, 251
_SB, _SE = 250, 240  # 子协商开始 / 结束

# 登录提示（设备厂商拼写各异）
_LOGIN_RE = re.compile(rb"(?i)(?:login|username|user)\s*[:>]")
_PASSWORD_RE = re.compile(rb"(?i)password\s*[:>]")

# 命令提示符：华为/华三 <HOST> / [HOST]，Cisco HOST# / HOST>
_PROMPT_RE = re.compile(
    rb"(?:<[^<>\r\n]{1,64}>|\[[^\[\]\r\n]{1,64}\]|[A-Za-z][\w.\-]{0,31}[>#])"
)
_PAGE_MARKER_RE = re.compile(rb"----\s*More\s*----", re.IGNORECASE)
_PAGE_MARKER_STR_RE = re.compile(r"----\s*More\s*----", re.IGNORECASE)

# 设备输出编码候选（与 remote_service 保持一致）
_OUTPUT_ENCODINGS = ("utf-8", "gbk", "gb18030", "latin-1")


def decode_device_output(data: bytes) -> str:
    """按候选编码依次尝试解码设备输出，兼容中文设备的 GBK。"""
    for encoding in _OUTPUT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class TelnetConnection:
    """一条 telnet 连接，提供与 paramiko client/channel 兼容的最小接口。"""

    def __init__(self, sock: socket.socket, host: str, port: int, timeout: float = 10.0) -> None:
        self._sock = sock
        self._host = host
        self._port = port
        self._timeout = timeout
        self._pending = b""  # 跨 recv 块残留的未完成 IAC 序列
        self._channel: TelnetConnection | None = None  # invoke_shell 返回自身

    # ---------- 连接与登录 ----------

    @classmethod
    def connect(
        cls, host: str, port: int, username: str, password: str, timeout: float = 10.0
    ) -> "TelnetConnection":
        """建立 telnet 连接并完成交互式登录。"""
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise ConnectionError(f"telnet 连接失败：{exc}") from exc
        conn = cls(sock, host, port, timeout=timeout)
        try:
            conn.login(username, password, timeout)
        except Exception:
            conn.close()
            raise
        return conn

    def login(self, username: str, password: str, timeout: float = 10.0) -> None:
        """自动应答 login/username 与 password 提示。"""
        self._read_until(_LOGIN_RE, timeout)
        self._send_line(username)
        self._read_until(_PASSWORD_RE, timeout)
        self._send_line(password)
        # 登录后吞掉 banner/首屏，等到提示符出现；失败不阻断（后续命令会重新同步）
        try:
            self._read_until(_PROMPT_RE, min(timeout, 5.0))
        except (TimeoutError, ConnectionError):
            pass

    # ---------- IAC 协商 ----------

    def _reply_to_option(self, command: int, option: int) -> None:
        """对服务端的选项协商一律婉拒，避免开启我们不支持的模式。"""
        if command == _DO:
            reply = bytes((_IAC, _WONT, option))
        elif command == _DONT:
            reply = bytes((_IAC, _WONT, option))
        elif command == _WILL:
            reply = bytes((_IAC, _DONT, option))
        elif command == _WONT:
            reply = bytes((_IAC, _DONT, option))
        else:
            return
        try:
            self._sock.sendall(reply)
        except OSError:
            pass

    def _strip_iac(self, data: bytes) -> bytes:
        """剔除 IAC 协商序列并自动应答，返回纯净的设备数据。"""
        if self._pending:
            data = self._pending + data
            self._pending = b""
        out = bytearray()
        i = 0
        n = len(data)
        while i < n:
            byte = data[i]
            if byte != _IAC:
                out.append(byte)
                i += 1
                continue
            if i + 1 >= n:
                self._pending = data[i:]
                break
            command = data[i + 1]
            i += 2
            if command == _IAC:
                out.append(_IAC)  # IAC IAC 表示数据字节 255
            elif command in (_WILL, _WONT, _DO, _DONT):
                if i >= n:
                    self._pending = data[i - 2:]
                    break
                option = data[i]
                i += 1
                self._reply_to_option(command, option)
            elif command == _SB:
                # 跳过子协商直到 SE
                while i < n:
                    if data[i] == _IAC and i + 1 < n and data[i + 1] == _SE:
                        i += 2
                        break
                    i += 1
            # 其它控制码（NOP/GA/EOR 等）直接忽略
        return bytes(out)

    # ---------- 读写 ----------

    def _raw_recv(self, size: int, timeout: float) -> tuple[bytes, bool]:
        """底层读取，返回 ``(数据, 是否超时)``。

        必须区分「空闲超时」和「连接真正关闭（EOF）」：交互终端把空数据当
        连接结束，若超时也返回空字节，telnet 会话一建立就会立刻断开。
        """
        self._sock.settimeout(max(0.05, timeout))
        try:
            return self._sock.recv(size), False
        except socket.timeout:
            return b"", True
        except OSError as exc:
            raise ConnectionError(f"telnet 读取失败：{exc}") from exc

    def _send_line(self, text: str) -> None:
        try:
            self._sock.sendall(text.encode("utf-8") + b"\r\n")
        except OSError as exc:
            raise ConnectionError(f"telnet 发送失败：{exc}") from exc

    def send(self, data: bytes) -> None:
        """供交互终端原样写入（xterm 的按键字节）。"""
        try:
            self._sock.sendall(data)
        except OSError as exc:
            raise ConnectionError(f"telnet 发送失败：{exc}") from exc

    def recv(self, size: int = 4096) -> bytes:
        """供交互终端读取；返回过滤 IAC 后的设备数据。

        telnet 设备在用户登录后通常是**静默**的（等用户输入），socket read
        会空闲超时。交互终端把「空数据」当作连接结束（与 SSH Channel.recv
        的 EOF 语义一致），所以这里超时必须继续等待，只有连接真正关闭才
        返回空字节——否则终端一建立就立刻断开。
        """
        while True:
            data, timed_out = self._raw_recv(size, max(1.0, self._timeout))
            if timed_out:
                continue  # 空闲：继续阻塞等待，绝不返回空
            if not data:
                return b""  # 真正的 EOF
            clean = self._strip_iac(data)
            if clean:
                return clean
            # 数据全是 IAC 协商，无有效内容：继续读
            continue

    def _read_until(self, pattern: re.Pattern[bytes], timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        buffer = b""
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            chunk, _timed_out = self._raw_recv(4096, min(remaining, 0.5))
            if not chunk:
                continue
            buffer += self._strip_iac(chunk)
            if pattern.search(buffer):
                return buffer
        raise TimeoutError(f"telnet 等待 {pattern.pattern!r} 超时")

    # ---------- 命令执行 ----------

    def exec_command(
        self, command: str, idle_timeout: float = 20.0, total_timeout: float = 70.0
    ) -> tuple[str, str, int]:
        """在交互 shell 里执行命令并读回完整输出（自动应答分页）。

        返回 ``(stdout, stderr, exit_code)``。telnet 没有独立通道与退出码，
        因此 stderr 恒为空、exit_code 恒为 0；命令是否在时限内返回由超时保证。
        """
        self._send_line(command)
        start = time.monotonic()
        last_data = start
        buffer = b""
        command_echoed = False

        while True:
            chunk, _timed_out = self._raw_recv(65536, 0.2)
            if chunk:
                clean = self._strip_iac(chunk)
                buffer += clean
                last_data = time.monotonic()
                # 长输出分页：回送空格继续下一页
                if _PAGE_MARKER_RE.search(clean):
                    try:
                        self._sock.sendall(b" ")
                    except OSError:
                        pass
            else:
                # 命令回显出现后，尾部再次出现提示符即视为命令结束
                text = decode_device_output(buffer)
                lines = [line for line in text.splitlines() if line.strip()]
                if any(command.strip() in line for line in lines):
                    command_echoed = True
                tail = lines[-1].encode("utf-8") if lines else b""
                if command_echoed and _PROMPT_RE.search(tail):
                    break

            now = time.monotonic()
            if now - last_data > idle_timeout:
                raise TimeoutError(
                    f"telnet 读取超时：设备在 {int(idle_timeout)} 秒内未返回新数据"
                )
            if now - start > total_timeout:
                raise TimeoutError(f"telnet 读取超时：超过总时限 {int(total_timeout)} 秒")

        text = decode_device_output(buffer)
        return _clean_command_output(text, command), "", 0

    # ---------- 兼容 paramiko 的接口 ----------

    def invoke_shell(self, width: int | None = None, height: int | None = None) -> Any:
        """telnet 本身即交互 shell，直接返回自身作为 channel。"""
        self._channel = self
        return self

    def resize_pty(self, width: int, height: int) -> None:
        """telnet 不协商窗口尺寸，忽略即可（不影响终端使用）。"""
        return None

    def exit_status_ready(self) -> bool:
        return True

    def recv_ready(self) -> bool:
        return False

    def recv_stderr_ready(self) -> bool:
        return False

    def recv_stderr(self, size: int = 4096) -> bytes:
        return b""

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def _clean_command_output(text: str, command: str) -> str:
    """剔除命令回显、分页提示符、尾部提示符与登录 banner。

    分页提示符（``---- More ----``）后面可能紧跟下一页数据、没有换行，
    因此只移除提示符**片段**，不能丢掉整行，否则会误删紧接着的内容。
    """
    # 只删片段，保留同一行上的其余内容
    text = _PAGE_MARKER_STR_RE.sub("", text)
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.fullmatch(r"(?:<[^<>]+>|\[[^\[\]]+\]|[A-Za-z][\w.\-]{0,31}[>#])", stripped):
            continue  # 独占一行的提示符
        if command.strip() in stripped and len(stripped) <= len(command) + 8:
            continue  # 命令回显行
        lines.append(line.rstrip())
    return "\n".join(lines)
