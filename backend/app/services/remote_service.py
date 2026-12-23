"""SSH 远程运维业务逻辑：凭据、会话、命令执行与 Web 终端。"""
from __future__ import annotations

import codecs
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import paramiko
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, is_sqlite_busy_error
from app.models.assets import Device, DeviceCredential, DeviceSession
from app.models.auth import User
from app.schemas.remote import (
    CommandCreate, CommandOut, CredentialCreate, CredentialOut, CredentialUpdate,
    SessionCreate, SessionOut,
)
from app.security import credential_vault
from app.services import legacy_ssh
from app.services.telnet_client import TelnetConnection

# 注册遗留 SSH 算法（group1-sha1 / group-exchange-sha1 / ssh-rsa 主机密钥），
# 让只提供老算法的老旧设备也能连接；导入即注册，幂等。
legacy_ssh.register_legacy_ssh_algorithms()


@dataclass
class SshSessionHandle:
    client: Any
    host: str
    port: int
    username: str
    credential_id: int
    channel: Any | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)


_SESSION_HANDLES: dict[int, SshSessionHandle] = {}
_SESSION_LOCK = threading.RLock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _credential_to_out(db: Session, credential: DeviceCredential) -> CredentialOut:
    device = db.get(Device, credential.device_id)
    return CredentialOut(
        id=credential.id,
        device_id=credential.device_id,
        device_name=device.name if device else None,
        name=credential.name,
        username=credential.username,
        auth_type=credential.auth_type,
        protocol=credential.protocol,
        port=credential.port,
        priority=credential.priority,
        enabled=credential.enabled,
        key_source=credential.key_source,
        has_secret=bool(credential.secret_ciphertext),
        created_at=credential.created_at,
        updated_at=credential.updated_at,
    )


def list_credentials(db: Session, device_id: int | None = None) -> list[CredentialOut]:
    query = select(DeviceCredential)
    if device_id is not None:
        query = query.where(DeviceCredential.device_id == device_id)
    credentials = db.scalars(query.order_by(
        DeviceCredential.priority.desc(), DeviceCredential.id
    ))
    return [_credential_to_out(db, credential) for credential in credentials]


def create_credential(db: Session, payload: CredentialCreate) -> DeviceCredential:
    if db.get(Device, payload.device_id) is None:
        raise NotFoundError("设备不存在")
    exists = db.scalar(
        select(DeviceCredential).where(
            DeviceCredential.device_id == payload.device_id,
            DeviceCredential.name == payload.name,
        )
    )
    if exists:
        raise ConflictError(f"凭据名称已存在：{payload.name}")
    try:
        # RDP / VNC 允许空密码，仍然加密存储（密文非空），避免明文与数据库非空约束冲突
        ciphertext, nonce, key_source = credential_vault.encrypt_secret(payload.secret or "")
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(str(exc)) from exc
    data = payload.model_dump(exclude={"secret"})
    credential = DeviceCredential(
        **data,
        secret_ciphertext=ciphertext,
        secret_nonce=nonce,
        key_source=key_source,
    )
    db.add(credential)
    db.flush()
    return credential


def update_credential(db: Session, credential_id: int, payload: CredentialUpdate) -> DeviceCredential:
    credential = db.get(DeviceCredential, credential_id)
    if credential is None:
        raise NotFoundError("SSH 凭据不存在")
    data = payload.model_dump(exclude_unset=True)
    if data.get("name") and data["name"] != credential.name:
        exists = db.scalar(
            select(DeviceCredential).where(
                DeviceCredential.device_id == credential.device_id,
                DeviceCredential.name == data["name"],
                DeviceCredential.id != credential_id,
            )
        )
        if exists:
            raise ConflictError(f"凭据名称已存在：{data['name']}")
    if "secret" in data:
        secret = data.pop("secret")
        if secret is not None:
            try:
                ciphertext, nonce, key_source = credential_vault.encrypt_secret(secret)
            except credential_vault.CredentialVaultError as exc:
                raise ConflictError(str(exc)) from exc
            credential.secret_ciphertext = ciphertext
            credential.secret_nonce = nonce
            credential.key_source = key_source
    for key, value in data.items():
        setattr(credential, key, value)
    db.flush()
    return credential


def get_credential_for_audit(db: Session, credential_id: int) -> DeviceCredential:
    credential = db.get(DeviceCredential, credential_id)
    if credential is None:
        raise NotFoundError("SSH 凭据不存在")
    return credential


def delete_credential(db: Session, credential_id: int) -> None:
    credential = get_credential_for_audit(db, credential_id)
    db.delete(credential)
    db.flush()


def _ssh_connect(host: str, port: int, username: str, secret: str, timeout: int = 10) -> Any:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=host,
        port=port,
        username=username,
        password=secret,
        timeout=timeout,
        allow_agent=False,
        look_for_keys=False,
    )
    return client


#: 设备侧瞬时断开（并发限制、刚关闭上一会话、网络抖动）的典型特征。
#: 只对这些错误重试，避免把「协议/端口填错」「密码错误」也盲目重试。
_TRANSIENT_CONNECTION_MARKERS = (
    "10054",
    "connection reset by peer",
    "an existing connection was forcibly closed",
    "connection forcibly closed",
    "unable to connect to port",
    "no valid connections",
    "远程主机强迫关闭了一个现有的连接",
    "远程主机强迫关闭",
)


def is_transient_connection_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _TRANSIENT_CONNECTION_MARKERS)


def format_connection_error(protocol: str, exc: Exception) -> str:
    """把底层连接异常转成可定位原因的中文提示。

    paramiko 的 ``NoValidConnectionsError`` 会把 errno 置为 None，界面上只显示
    ``[Errno None] Unable to connect to port ...``，容易被误认为凭据错误。
    实际这一阶段尚未进行认证，展开 ``errors`` 后才能看到拒绝/超时等真实原因。
    """
    prefix = f"{protocol.upper()} 连接失败"
    if isinstance(exc, paramiko.ssh_exception.NoValidConnectionsError):
        details: list[str] = []
        for address, error in sorted(exc.errors.items(), key=lambda item: str(item[0])):
            if isinstance(address, (tuple, list)) and len(address) >= 2:
                target = f"{address[0]}:{address[1]}"
            else:
                target = str(address)
            details.append(f"{target} → {error}")
        hint = "无法建立 TCP 连接（用户名/密码尚未参与验证），请检查设备在线状态、SSH 服务与端口、路由/ACL/防火墙"
        reason = "；".join(details) if details else str(exc)
        return f"{prefix}：{hint}；底层原因：{reason}"
    return f"{prefix}：{exc}"


def connect_by_protocol(
    host: str,
    protocol: str,
    port: int,
    username: str,
    secret: str,
    timeout: int = 10,
    *,
    retries: int = 2,
    retry_delay: float = 1.0,
) -> Any:
    """按凭据协议建立连接：``ssh`` 走 paramiko，``telnet`` 走轻量 telnet 客户端。

    集中在此分派，避免 ``open_session`` / 采集通道各自判断协议。真实网络设备
    在连续登录时偶发 TCP RST（Windows 10054），这里只对这类瞬时错误做短退避
    重试；认证失败、协议不匹配等错误立即原样抛出。
    """
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            if protocol == "telnet":
                return TelnetConnection.connect(host, port, username, secret, timeout=timeout)
            return _ssh_connect(host, port, username, secret, timeout=timeout)
        except Exception as exc:
            last_error = exc
            if attempt >= retries or not is_transient_connection_error(exc):
                raise
            time.sleep(retry_delay * (attempt + 1))
    assert last_error is not None  # 仅用于类型收窄，正常不会走到这里
    raise last_error


#: 设备分页提示符。华为 / 华三设备在 exec（非交互）通道下执行长输出命令
#: （如 ``display current-configuration``）时会分页，停在提示符处等待按键继续；
#: 若不回送按键，设备不会关闭通道，``stdout.read()`` 只会一直阻塞到超时。
_PAGE_MARKER_RE = re.compile(rb"----\s*More\s*----", re.IGNORECASE)

#: 检测分页提示符前先剥离 ANSI 控制序列——华为会在提示符前后插入光标定位码
_ANSI_RE = re.compile(rb"\x1b\[[0-9;?]*[a-zA-Z]")

#: 分页应答键——空格在华为 / 华三设备上表示「显示下一页」
_PAGE_ANSWER = b" "

#: 判定分页提示符所需保留的尾部窗口长度（覆盖最长的提示符）
_PAGE_WINDOW = 40


#: 设备给输出行加的日志时间戳前缀（如 ``2026-12-02 21:47:44.500 ``）。
#: 它每次采集都不同，留着会造成虚假的配置版本差异。
_LOG_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?\s+")

#: 设备命令提示符——exec 通道下设备会打印提示符（华为/华三为 ``<HOSTNAME>``，
#: Cisco 为 ``HOSTNAME#``），并把命令原样回显在提示符之后。
_PROMPT_PREFIX_RE = re.compile(
    r"^\s*(?:<[^<>\r\n]{1,64}>|\[[^\[\]\r\n]{1,64}\]|[A-Za-z][\w.\-]{0,31}[>#])\s*"
)

#: 独占一行的设备提示符（命令结束后设备会再打印一次）
_PROMPT_LINE_RE = re.compile(
    r"^\s*(?:<[^<>\r\n]{1,64}>|\[[^\[\]\r\n]{1,64}\]|[A-Za-z][\w.\-]{0,31}[>#])\s*$"
)

#: 设备输出的候选编码，按优先级排列。
#:
#: UTF-8 排在前面：绝大多数设备（Linux 跳板机、现代网络设备）用 UTF-8。
#: 国内网络设备（华为 / 华三等）的中文输出则常用 GBK 系列——GBK 是 GB18030
#: 的子集，用 GB18030 解码可同时兼容 GBK / GB2312。
_DEVICE_ENCODINGS = ("utf-8", "gb18030")

#: 解码错误原因——表示「数据末尾的字符还没收全」，需要等下一块数据。
#:
#: Python 严格解码在两种编码下的措辞不同：UTF-8 报 ``unexpected end of data``，
#: GB18030 报 ``incomplete multibyte sequence``。其余原因（如
#: ``invalid continuation byte``）都代表真正的非法字节——这正是区分
#: 「网络分片切断了一个汉字」与「设备根本不是 UTF-8」的关键依据。
_INCOMPLETE_REASONS = frozenset({"unexpected end of data", "incomplete multibyte sequence"})


def _is_incomplete_tail(exc: UnicodeDecodeError) -> bool:
    """判断解码失败是否只是因为末尾字符还没收全（而非真正的非法字节）。"""
    return exc.reason in _INCOMPLETE_REASONS


def _decoded_replacement_score(text: str) -> int:
    """统计文本里的替换字符数量——用于比较两种编码的解码质量。"""
    return text.count("�")


def decode_device_output(data: bytes) -> str:
    """按设备实际编码解码整段输出字节。

    中文网络设备（华为 / 华三）的中文输出通常是 GBK 编码，若固定按 UTF-8
    解码，中文会被替换成 ``�``（配置里表现为 ``ip address-set  type object``
    这类缺字）。这里按优先级尝试候选编码：先严格试 UTF-8（现代设备），失败
    再严格试 GB18030（兼容 GBK / GB2312）；若两种都不成立，则取替换字符更少
    的那种结果，保证无论如何都不会整段变成乱码。
    """
    if not data:
        return ""
    for encoding in _DEVICE_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    best_text = ""
    best_score: int | None = None
    for encoding in _DEVICE_ENCODINGS:
        text = data.decode(encoding, errors="replace")
        score = _decoded_replacement_score(text)
        if best_score is None or score < best_score:
            best_text = text
            best_score = score
    return best_text


class DeviceStreamDecoder:
    """设备输出的流式解码器——按块解码，自动适配设备编码。

    在线 CLI 终端是按块收到设备数据的，一个中文字符（UTF-8 三字节 /
    GBK 两字节）很可能被网络分片切在两个块之间。若逐块独立解码，切断的
    字符会变成 ``�``。这里在块之间保留「尚未收全」的尾字节，等下一块到达
    后再一起解码。

    编码判定沿用 :func:`decode_device_output` 的优先级（UTF-8 → GB18030），
    并处理两件额外的事：

    1. **判定完成前只输出 ASCII 前缀。** 流中第一个 ≥ 0x80 的字节必然是某个
       多字节字符的首字节，它之前的 ASCII 在两种编码下完全一致，可以立即
       输出——终端提示符、命令回显不会被拖慢；而多字节部分必须等判定完成，
       否则按错误编码误解的汉字无法回退。
    2. **尾部不完整不算非法。** 严格解码报「末尾字符还没收全」时保留缓冲等
       下一块；只有出现真正的非法字节才说明设备不是 UTF-8，此时改用
       GB18030 重新判定。

    编码一旦判定，后续字节交给该编码的容错增量解码器——它同样会缓冲跨块的
    不完整字符，因此既不会丢字也不会抛异常。
    """

    def __init__(self) -> None:
        self._buffer = b""            # 已收到但尚未解码的原始字节
        self._encoding: str | None = None   # 判定出的设备编码
        self._decoder: codecs.IncrementalDecoder | None = None

    @property
    def encoding(self) -> str | None:
        """当前判定的设备编码；尚未判定时为 ``None``。"""
        return self._encoding

    def decode(self, data: bytes, final: bool = False) -> str:
        """解码一个数据块，返回可安全输出的文本。

        ``final=True`` 表示后续不会再有数据，此时残留的未完整字节按替换
        字符输出，不丢内容。
        """
        self._buffer += data
        if self._encoding is None:
            return self._detect(final)
        return self._consume(final)

    def _detect(self, final: bool) -> str:
        """编码尚未判定时：先输出 ASCII 前缀，再尝试判定编码。"""
        head_len = 0
        for index, byte in enumerate(self._buffer):
            if byte >= 0x80:
                break
            head_len = index + 1
        head = self._buffer[:head_len]
        self._buffer = self._buffer[head_len:]
        text = head.decode("ascii")
        if not self._buffer:
            return text

        for encoding in _DEVICE_ENCODINGS:
            try:
                self._buffer.decode(encoding)
            except UnicodeDecodeError as exc:
                if not final and _is_incomplete_tail(exc):
                    # 只是末尾字符没收全，等下一块再判定
                    return text
                continue
            # 该编码能严格解出整段 → 判定成功
            self._commit(encoding)
            return text + self._consume(final)

        # 两种编码都不成立（真正的非法字节）：取替换字符更少的一种兜底
        best = min(
            _DEVICE_ENCODINGS,
            key=lambda enc: _decoded_replacement_score(
                self._buffer.decode(enc, errors="replace")
            ),
        )
        self._commit(best)
        return text + self._consume(final)

    def _commit(self, encoding: str) -> None:
        """锁定设备编码。"""
        self._encoding = encoding
        # 容错增量解码器同样会缓冲跨块的不完整字符，因此不会丢字、不会抛异常
        self._decoder = codecs.getincrementaldecoder(encoding)(errors="replace")

    def _consume(self, final: bool) -> str:
        """按已锁定的编码解码剩余字节。"""
        assert self._decoder is not None
        data = self._buffer
        self._buffer = b""
        try:
            return self._decoder.decode(data, final)
        except UnicodeDecodeError:
            # 容错解码器理论上不会抛异常；真出现也不能让终端整条挂掉
            return data.decode(self._encoding or "utf-8", errors="replace")

    def flush(self) -> str:
        """输出残留的、未完整的尾部字节（通道关闭时调用）。

        编码判定后，未完整的字节由增量解码器内部缓冲，需要用 ``final=True``
        向它索取最终结果，否则会被静默丢弃。
        """
        text = ""
        if self._decoder is not None:
            try:
                text += self._decoder.decode(b"", True)
            except UnicodeDecodeError:
                pass
        if self._buffer:
            text += self._buffer.decode(self._encoding or "utf-8", errors="replace")
            self._buffer = b""
        return text


def _strip_paging_lines(text: str) -> str:
    """剔除输出中的分页提示符行——它是交互噪音，不属于真实命令输出，
    留在配置文本里会污染备份版本对比。"""
    kept = [
        line for line in text.splitlines(keepends=True)
        if not _PAGE_MARKER_RE.search(_ANSI_RE.sub(b"", line.encode("utf-8", errors="replace")))
    ]
    return "".join(kept)


def _strip_device_banner_and_echo(text: str, command: str) -> str:
    """剔除设备在命令输出前的登录 banner、命令提示符与命令回显。

    设备在 exec 通道下的实际输出形如::

        <登录 banner，含登录时间等动态信息>
        <HOSTNAME>display current-configuration
        <真正的命令输出>

    banner 与提示符都不是配置内容，且 banner 里的登录时间每次都不同——留着它
    会让每次采集都产生虚假的版本差异，因此整段剔除。命令回显则按传入的
    ``command`` 精确匹配剔除，不做猜测。
    """
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        match = _PROMPT_PREFIX_RE.match(line)
        if match is None:
            continue
        rest = line[match.end():]
        if command and command in rest:
            # 提示符 + 命令回显在同一行：只剔除到命令结束为止
            end = rest.index(command) + len(command)
            rest = rest[end:]
        else:
            rest = ""
        # 提示符及其之前的内容（banner）全部丢弃
        lines = lines[index + 1:]
        if rest.strip():
            lines.insert(0, rest)
        return "".join(lines)
    return text


def _strip_trailing_prompt(text: str) -> str:
    """剔除命令结束后设备在末尾打印的提示符行。"""
    lines = text.splitlines(keepends=True)
    for index in range(len(lines) - 1, -1, -1):
        if not lines[index].strip():
            continue
        if _PROMPT_LINE_RE.match(lines[index].rstrip("\r\n")):
            del lines[index]
        break
    return "".join(lines)


def _strip_log_timestamps(text: str) -> str:
    """剔除设备给输出行加的日志时间戳前缀。"""
    kept = []
    for line in text.splitlines(keepends=True):
        stripped = _LOG_TIMESTAMP_RE.sub("", line)
        if stripped.strip():
            kept.append(stripped)
    return "".join(kept)


def read_exec_channel(
    channel: Any,
    command: str = "",
    idle_timeout: float = 20.0,
    total_timeout: float = 70.0,
) -> tuple[str, str]:
    """读取 exec 通道的完整输出，并自动应答设备分页提示符。

    真实网络设备（华为 / 华三）在 exec 通道下输出长文本时会分页，停在
    ``---- More ----`` 等待按键继续。这里检测到分页提示符就回送空格，
    让设备继续输出，直到通道正常结束——否则读取必然超时。

    超时采用两级判定：**空闲超时**（一段时间内没有新数据即视为卡死）与
    **总时限**（整体上限），以兼顾大配置长时间传输与真正卡死的区分。

    返回 ``(stdout, stderr)``，stdout 已剔除分页提示符行、设备登录 banner
    与命令回显。
    """
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    pending = b""  # 跨数据块检测分页提示符的残留窗口
    start = time.monotonic()
    last_data = start
    stdout_done = False
    stderr_done = False

    while True:
        moved = False
        if not stdout_done and channel.recv_ready():
            data = channel.recv(65536)
            if not data:
                stdout_done = True  # 通道 EOF
            else:
                out_chunks.append(data)
                moved = True
                # 检测新增数据中的分页提示符并应答
                scan = pending + _ANSI_RE.sub(b"", data)
                while True:
                    match = _PAGE_MARKER_RE.search(scan)
                    if match is None:
                        break
                    try:
                        channel.send(_PAGE_ANSWER)
                    except Exception:
                        # 设备不接受 stdin 时忽略——后续会由空闲超时给出明确错误
                        pass
                    scan = scan[match.end():]
                pending = scan[-_PAGE_WINDOW:]

        if not stderr_done and channel.recv_stderr_ready():
            data = channel.recv_stderr(65536)
            if data:
                err_chunks.append(data)
                moved = True
            else:
                stderr_done = True

        now = time.monotonic()
        if moved:
            last_data = now
            continue
        if stdout_done and stderr_done:
            break
        if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
            break
        if now - last_data > idle_timeout:
            raise ConflictError(
                f"SSH 读取超时：设备在 {int(idle_timeout)} 秒内未返回新数据"
                "（设备可能需要交互确认、命令挂起或网络中断）"
            )
        if now - start > total_timeout:
            raise ConflictError(f"SSH 读取超时：超过总时限 {int(total_timeout)} 秒")
        time.sleep(0.05)

    stdout_text = decode_device_output(b"".join(out_chunks))
    stderr_text = decode_device_output(b"".join(err_chunks))
    cleaned = _strip_paging_lines(stdout_text)
    cleaned = _strip_device_banner_and_echo(cleaned, command)
    cleaned = _strip_trailing_prompt(cleaned)
    cleaned = _strip_log_timestamps(cleaned)
    return cleaned, stderr_text


def _wait_exit_status(channel: Any, timeout: float = 5.0) -> int:
    """等待通道退出码就绪。

    退出码可能滞后于最后一段输出到达（设备发完配置才回收通道），此时直接读取
    会拿到「未就绪」。这里短暂等待其就绪，超时则返回 -1 表示未知。
    """
    deadline = time.monotonic() + timeout
    while not channel.exit_status_ready():
        if time.monotonic() >= deadline:
            return -1
        time.sleep(0.05)
    try:
        return int(channel.recv_exit_status())
    except Exception:
        return -1


def exec_command_read(
    client: Any,
    command: str,
    idle_timeout: float = 20.0,
    total_timeout: float = 70.0,
) -> tuple[str, str, int]:
    """在客户端上执行命令并读回完整输出（自动应答分页）。

    支持 SSH（paramiko exec 通道）与 Telnet（交互 shell + 等提示符）两种
    客户端，按类型自动分派。返回 ``(stdout, stderr, exit_code)``。把底层异常
    统一转换成 :class:`ConflictError`——否则 ``socket.timeout`` 会冒泡成 500
    「服务器内部错误」，用户看不到任何可操作的原因。
    """
    # Telnet 客户端：命令在交互 shell 里执行，telnet_client 已做分页应答与清洗
    if isinstance(client, TelnetConnection):
        try:
            return client.exec_command(
                command, idle_timeout=idle_timeout, total_timeout=total_timeout
            )
        except TimeoutError as exc:
            raise ConflictError(str(exc) or "telnet 执行超时") from exc
        except ConnectionError as exc:
            raise ConflictError(str(exc) or "telnet 连接异常") from exc

    try:
        _stdin, stdout, _stderr = client.exec_command(command, timeout=int(total_timeout))
        output, error = read_exec_channel(
            stdout.channel, command=command, idle_timeout=idle_timeout, total_timeout=total_timeout
        )
        exit_code = _wait_exit_status(stdout.channel)
        if exit_code < 0 and not error:
            # 部分设备（华为 / 华三）在 exec 通道输出结束后并不回收通道，
            # 退出码不可得；此时无 stderr 即视为执行成功。
            exit_code = 0
        return output, error, exit_code
    except ConflictError:
        raise
    except socket.timeout as exc:
        raise ConflictError(f"SSH 执行超时：{exc or '设备未在时限内返回'}") from exc
    except TimeoutError as exc:
        raise ConflictError(f"SSH 执行超时：{exc or '设备未在时限内返回'}") from exc
    except paramiko.SSHException as exc:
        raise ConflictError(f"SSH 执行失败：{exc}") from exc
    except OSError as exc:
        raise ConflictError(f"SSH 网络异常：{exc}") from exc


def _session_to_out(db: Session, session: DeviceSession) -> SessionOut:
    device = db.get(Device, session.device_id)
    user = db.get(User, session.user_id)
    status = session.status
    if status == "active":
        with _SESSION_LOCK:
            if session.id not in _SESSION_HANDLES:
                status = "stale"
    return SessionOut(
        id=session.id,
        device_id=session.device_id,
        device_name=device.name if device else None,
        user_id=session.user_id,
        username=user.username if user else None,
        protocol=session.protocol,
        status=status,
        remote_addr=session.remote_addr,
        connected_at=session.connected_at,
        disconnected_at=session.disconnected_at,
        created_at=session.created_at,
    )


def list_sessions(db: Session, status: str | None = None) -> list[SessionOut]:
    query = select(DeviceSession)
    if status:
        query = query.where(DeviceSession.status == status)
    sessions = db.scalars(query.order_by(DeviceSession.id.desc()))
    return [_session_to_out(db, session) for session in sessions]


def get_session(db: Session, session_id: int) -> DeviceSession:
    session = db.get(DeviceSession, session_id)
    if session is None:
        raise NotFoundError("SSH 会话不存在")
    return session


def open_session(db: Session, user_id: int, payload: SessionCreate) -> DeviceSession:
    credential = db.get(DeviceCredential, payload.credential_id)
    if credential is None:
        raise NotFoundError("SSH 凭据不存在")
    if not credential.enabled:
        raise ConflictError("该 SSH 凭据已禁用")
    device = db.get(Device, credential.device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    host = (payload.host or device.management_ip or "").strip()
    if not host:
        raise ConflictError("设备未配置管理地址，且未指定连接主机")
    try:
        secret = credential_vault.decrypt_secret(
            credential.secret_ciphertext, credential.secret_nonce, credential.key_source
        )
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(str(exc)) from exc
    protocol = (credential.protocol or "ssh").lower()
    if protocol not in ("ssh", "telnet"):
        raise ConflictError(
            f"该凭据协议为 {protocol.upper()}，不能建立 SSH/Telnet 终端会话；请使用网页内 RDP/VNC（H5）连接"
        )
    try:
        client = connect_by_protocol(host, protocol, credential.port, credential.username, secret)
    except Exception as exc:
        raise ConflictError(format_connection_error(protocol, exc)) from exc

    session = DeviceSession(
        device_id=device.id,
        user_id=user_id,
        protocol=protocol,
        status="active",
        remote_addr=host,
        connected_at=_now(),
    )
    db.add(session)
    try:
        db.flush()
    except Exception as exc:
        client.close()
        # 会话记录写不进去时不能留下未完成事务占着 SQLite 写锁；
        # 同时把「database is locked」转成用户能看懂、能处理的 409。
        db.rollback()
        if is_sqlite_busy_error(exc):
            raise ConflictError(
                "数据库正忙，会话创建失败，请稍后重试；如持续出现，请关闭占用数据库的终端或采集任务"
            ) from exc
        raise
    handle = SshSessionHandle(
        client=client,
        host=host,
        port=credential.port,
        username=credential.username,
        credential_id=credential.id,
    )
    with _SESSION_LOCK:
        _SESSION_HANDLES[session.id] = handle
    return session


def _active_handle(session_id: int) -> SshSessionHandle:
    with _SESSION_LOCK:
        handle = _SESSION_HANDLES.get(session_id)
    if handle is None:
        raise ConflictError("SSH 会话已断开或服务已重启，请重新连接")
    return handle


def close_session(db: Session, session_id: int) -> None:
    session = get_session(db, session_id)
    with _SESSION_LOCK:
        handle = _SESSION_HANDLES.pop(session_id, None)
    if handle is not None:
        try:
            if handle.channel is not None:
                handle.channel.close()
            handle.client.close()
        except Exception:
            pass
    if session.status != "disconnected":
        session.status = "disconnected"
        session.disconnected_at = _now()
        db.flush()


def delete_session(db: Session, session_id: int) -> None:
    """**永久删除**一条 SSH 会话记录。

    与 :func:`close_session`（仅断开连接、保留记录）不同，这里会把记录从
    数据库移除——历史会话记录会一直在列表里累积，还会阻止设备删除
    （``asset_service.delete_device_check`` 中的「存在 N 条远程会话记录」）。
    删除前先断开连接，避免留下仍在运行的 SSH 通道。
    """
    session = get_session(db, session_id)
    # 先断开活跃连接（会关闭 channel / client 并从 _SESSION_HANDLES 移除）
    close_session(db, session_id)
    db.delete(session)
    db.flush()


def delete_sessions_bulk(
    db: Session,
    *,
    device_id: int | None = None,
    only_disconnected: bool = False,
) -> int:
    """**批量清理** SSH 会话记录，返回删除的条数。

    - ``device_id`` 指定时只清理该设备的会话，否则清理全部；
    - ``only_disconnected=True`` 时只清理**没有真实 SSH 连接**的历史记录，
      仍在使用的会话保留（避免误删）。注意 ``stale`` 状态是服务重启后内存
      句柄丢失的旧会话——数据库里仍是 active，但连接早已不存在，列表里也
      显示为 stale，因此同样属于可清理的历史记录。

    每条记录删除前都会先断开其 SSH 连接，再删除数据库记录。
    """
    query = select(DeviceSession)
    if device_id is not None:
        query = query.where(DeviceSession.device_id == device_id)
    sessions = list(db.scalars(query))
    if only_disconnected:
        # 只有真正持有 SSH 句柄的会话才算"正在使用"，stale 也要清理
        with _SESSION_LOCK:
            live_ids = set(_SESSION_HANDLES)
        sessions = [s for s in sessions if s.status != "active" or s.id not in live_ids]
    for session in sessions:
        close_session(db, session.id)
        db.delete(session)
    if sessions:
        db.flush()
    return len(sessions)


def execute_command(db: Session, session_id: int, payload: CommandCreate) -> CommandOut:
    session = get_session(db, session_id)
    if session.status != "active":
        raise ConflictError("SSH 会话不可用，请重新连接")
    handle = _active_handle(session_id)
    command = payload.command.strip()
    if not command:
        raise ConflictError("命令不能为空")
    started = time.monotonic()
    with handle.lock:
        output, error, exit_code = exec_command_read(
            handle.client,
            command,
            idle_timeout=float(payload.timeout),
            total_timeout=max(float(payload.timeout) * 2.0, 60.0),
        )
    return CommandOut(
        stdout=output,
        stderr=error,
        exit_code=exit_code,
        duration_ms=max(0, int((time.monotonic() - started) * 1000)),
    )


def open_shell(db: Session, session_id: int, width: int = 120, height: int = 32) -> Any:
    """打开交互式 shell。

    ``invoke_shell`` 会先申请 PTY——真实网络设备（华为/H3C/Cisco）都要求 PTY，
    否则通道会被设备直接关闭。终端尺寸同时下发给设备，保证分页与对齐正确。
    """
    session = get_session(db, session_id)
    if session.status != "active":
        raise ConflictError("SSH 会话不可用，请重新连接")
    handle = _active_handle(session_id)
    with handle.lock:
        if handle.channel is None:
            handle.channel = handle.client.invoke_shell(width=width, height=height)
        return handle.channel


def resize_shell(session_id: int, width: int, height: int) -> None:
    """调整设备侧终端尺寸（浏览器窗口变化时调用）。"""
    handle = _active_handle(session_id)
    with handle.lock:
        channel = handle.channel
        if channel is None:
            return
        try:
            channel.resize_pty(width=width, height=height)
        except Exception:
            # 设备不支持动态调整尺寸时忽略，不影响终端使用
            pass


def write_shell(session_id: int, data: str) -> None:
    handle = _active_handle(session_id)
    with handle.lock:
        if handle.channel is None:
            raise ConflictError("Web 终端尚未打开")
        handle.channel.send(data.encode("utf-8"))


def read_shell(channel: Any) -> bytes:
    return channel.recv(4096)


def close_shell(session_id: int) -> None:
    with _SESSION_LOCK:
        handle = _SESSION_HANDLES.get(session_id)
    if handle is None or handle.channel is None:
        return
    with handle.lock:
        try:
            handle.channel.close()
        finally:
            handle.channel = None


def active_session_ids() -> list[int]:
    with _SESSION_LOCK:
        return list(_SESSION_HANDLES)
