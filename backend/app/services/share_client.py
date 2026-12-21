"""共享目录访问封装。

Windows 下可通过站点配置的用户名/密码临时映射一个网络驱动器，复制完成后
立即断开；不持久化映射，也不影响用户已有的网络驱动器。未配置凭据时按进程
身份直接访问 UNC 路径。非 Windows 环境支持访问已挂载的本地目录。
"""
from __future__ import annotations

import os
import string
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.core.errors import ConflictError

_NET_TIMEOUT = 30
# Windows 中文系统的 net 命令输出是 GBK/MBCS，强制 UTF-8 会在读取线程里抛
# UnicodeDecodeError，导致真实认证错误被吞掉并误报“未知错误”。
_NET_OUTPUT_ENCODING = "mbcs" if os.name == "nt" else "utf-8"


def validate_share_path(path: str | None) -> str:
    """校验共享目录路径，只允许绝对路径或 Windows UNC 路径。"""
    value = (path or "").strip()
    if not value:
        raise ConflictError("请填写共享目录路径")
    if "\x00" in value:
        raise ConflictError("共享目录路径不能包含空字符")
    if os.name == "nt":
        if not (value.startswith("\\\\") or Path(value).is_absolute()):
            raise ConflictError("共享目录必须是 UNC 路径（\\\\server\\share）或本机绝对路径")
    elif not Path(value).is_absolute():
        raise ConflictError("共享目录必须是已挂载的绝对路径")
    return value


def _used_drives() -> set[str]:
    """用 Windows API 枚举当前会话已占用的盘符。

    不能用 ``Path('Z:\\').exists()`` 探测：Windows 对部分不存在或被策略限制的
    盘符会抛 ``PermissionError``，导致在建立映射前就误判备份失败。
    """
    if os.name != "nt":
        return set()
    import ctypes

    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return {chr(ord("A") + index) for index in range(26) if mask & (1 << index)}


def _candidate_drives() -> list[str]:
    """按 Z→D 的优先级返回候选临时盘符。"""
    used = _used_drives()
    return [
        letter for letter in reversed(string.ascii_uppercase)
        if letter not in {"A", "B", "C"} and letter not in used
    ]


def _free_drive() -> str:
    candidates = _candidate_drives()
    if not candidates:
        raise ConflictError("没有可用的临时网络驱动器盘符，请释放一个盘符后重试")
    return candidates[0]


def _is_drive_in_use_error(message: str) -> bool:
    """net use 系统错误 85：盘符被其它会话/连接占用，换一个盘符重试。"""
    lowered = message.lower()
    return (
        "系统错误 85" in message
        or "system error 85" in lowered
        or "本地设备名已在使用中" in message
        or "local device name is already in use" in lowered
    )


def _is_multi_user_connection_error(message: str) -> bool:
    """net use 系统错误 1219：同一会话已用其它用户名连接该服务器。"""
    lowered = message.lower()
    return (
        "系统错误 1219" in message
        or "system error 1219" in lowered
        or "不允许一个用户使用一个以上用户名" in message
        or "multiple connections" in lowered
    )


def _direct_share_usable(path: Path) -> bool:
    """当前进程身份已能写入共享目录时，直接复用现有连接。"""
    try:
        if not path.exists():
            return False
        probe = path / f".netops_write_probe_{os.getpid()}.tmp"
        try:
            probe.write_bytes(b"")
        finally:
            probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _net_use(args: list[str], password: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["net", "use", *args],
            capture_output=True,
            text=True,
            encoding=_NET_OUTPUT_ENCODING,
            errors="replace",
            timeout=_NET_TIMEOUT,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ConflictError("未找到 net 命令，无法使用共享目录凭据") from exc
    except subprocess.TimeoutExpired as exc:
        raise ConflictError("共享目录认证超时，请检查网络连通性与凭据") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "未知错误").strip()
        if password:
            message = message.replace(password, "***")
        raise ConflictError(f"共享目录认证失败：{message[:300]}")
    return result


@contextmanager
def share_access(
    share_path: str,
    username: str | None = None,
    secret: str | None = None,
) -> Iterator[Path]:
    """在共享目录上建立一个短生命周期访问上下文。"""
    path = validate_share_path(share_path)
    if not username:
        yield Path(path)
        return
    if os.name != "nt":
        raise ConflictError("当前系统不支持共享目录凭据认证，请先挂载共享目录后填写挂载路径")
    if not path.startswith("\\\\"):
        raise ConflictError("使用共享目录凭据时，路径必须写成 UNC 格式（\\\\server\\share）")

    # 服务进程可能已经用其它账号建立了到该服务器的连接（错误 1219），
    # 此时直接用现有身份访问即可，没必要再映射临时盘符。
    direct = Path(path)
    if _direct_share_usable(direct):
        yield direct
        return

    candidates = _candidate_drives()
    if not candidates:
        raise ConflictError("没有可用的临时网络驱动器盘符，请释放一个盘符后重试")

    drive: str | None = None
    last_error: ConflictError | None = None
    for candidate in candidates:
        args = [f"{candidate}:", path, f"/user:{username}"]
        if secret is not None:
            args.append(secret)
        args.append("/persistent:no")
        try:
            _net_use(args, password=secret)
            drive = candidate
            break
        except ConflictError as exc:
            # 系统错误 85 可能来自其它会话占用的盘符，GetLogicalDrives 看不到，
            # 只能由 net use 暴露，此时换下一个候选盘符。
            if _is_drive_in_use_error(str(exc)):
                last_error = exc
                continue
            if _is_multi_user_connection_error(str(exc)):
                raise ConflictError(
                    "Windows 不允许同一用户用多个用户名连接同一服务器；"
                    "请先用 net use \\\\服务器 /delete 断开旧连接，或改用当前账号可直接访问的共享路径"
                ) from exc
            raise
    if drive is None:
        raise ConflictError(
            f"没有可用的临时网络驱动器盘符（已尝试 {', '.join(candidates)}），请释放一个盘符后重试"
        ) from last_error

    root = Path(f"{drive}:\\")
    try:
        try:
            accessible = root.exists()
        except OSError as exc:
            raise ConflictError(f"共享目录映射 {drive}:\\ 无法访问：{exc}") from exc
        if not accessible:
            raise ConflictError(
                f"共享目录映射 {drive}:\\ 建立后无法访问，请检查该账号对目标目录的权限"
            )
        yield root
    finally:
        try:
            subprocess.run(
                ["net", "use", f"{drive}:", "/delete", "/yes"],
                capture_output=True,
                text=True,
                encoding=_NET_OUTPUT_ENCODING,
                errors="replace",
                timeout=_NET_TIMEOUT,
                check=False,
            )
        except Exception:
            # 断开失败不影响本次备份结果，下一轮会复用可用盘符检测
            pass


__all__ = ["share_access", "validate_share_path"]
