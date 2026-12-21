"""SSH 凭据加密保管库：Windows DPAPI / 受限权限密钥文件 + AES-GCM。

数据库中只保存密文与随机 nonce；主密钥不写入数据库。
"""
from __future__ import annotations

import base64
import ctypes
import os
import threading
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import PROJECT_ROOT, settings
from app.core.logging import logger

_KEY_LOCK = threading.RLock()
_DPAPI_DESCRIPTION = "NetOps Studio credential master key"
_DPAPI_MAGIC = b"NSDL1"
_DPAPI_LOCAL_MACHINE = 0x00000004
# Windows 下必须显式二进制写入，否则 0x0A 会被翻译成 0x0D0A，破坏 DPAPI blob
_O_BINARY = getattr(os, "O_BINARY", 0)


class CredentialVaultError(RuntimeError):
    """主密钥不可用或凭据密文损坏。"""


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_ulong),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _preferred_source() -> str:
    forced = os.environ.get("NETOPS_CREDENTIAL_KEY_SOURCE", "").lower()
    if forced in {"dpapi", "keyfile"}:
        return forced
    return "dpapi" if os.name == "nt" else "keyfile"


def _key_path() -> Path:
    raw = os.environ.get("NETOPS_CREDENTIAL_KEY_PATH") or settings.security.credential_key_path
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if _preferred_source() == "dpapi" and not path.name.endswith(".dpapi"):
        path = path.with_name(path.name + ".dpapi")
    return path


def _write_private_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY, 0o600)
    try:
        remaining = memoryview(data)
        while remaining:
            remaining = remaining[os.write(fd, remaining):]
    finally:
        os.close(fd)
    try:
        os.chmod(temp_path, 0o600)
    except OSError:
        pass
    os.replace(temp_path, path)


def _dpapi_crypt(data: bytes, *, protect: bool, flags: int) -> bytes:
    import ctypes.wintypes as wintypes

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if protect:
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.c_wchar_p, ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
    else:
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(ctypes.c_wchar_p), ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    buffer = (ctypes.c_ubyte * len(data))(*data)
    in_blob = _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    action = "加密" if protect else "解密"
    ok = False
    for attempt in range(2):
        ctypes.set_last_error(0)
        if protect:
            ok = crypt32.CryptProtectData(
                ctypes.byref(in_blob), _DPAPI_DESCRIPTION, None, None, None, flags, ctypes.byref(out_blob)
            )
        else:
            ok = crypt32.CryptUnprotectData(
                ctypes.byref(in_blob), None, None, None, None, flags, ctypes.byref(out_blob)
            )
        if ok:
            break
        if protect or attempt == 1:
            raise CredentialVaultError(f"Windows DPAPI {action}失败（错误码 {ctypes.get_last_error()}）")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _dpapi_protect(data: bytes) -> bytes:
    return _DPAPI_MAGIC + _dpapi_crypt(data, protect=True, flags=_DPAPI_LOCAL_MACHINE)


def _dpapi_unprotect(data: bytes) -> bytes:
    if data.startswith(_DPAPI_MAGIC):
        return _dpapi_crypt(data[len(_DPAPI_MAGIC):], protect=False, flags=_DPAPI_LOCAL_MACHINE)
    try:
        return _dpapi_crypt(data, protect=False, flags=0)
    except CredentialVaultError:
        return _dpapi_crypt(data, protect=False, flags=_DPAPI_LOCAL_MACHINE)


def _backup_unusable_key(path: Path, reason: str) -> None:
    """保留无法解封的旧主密钥，避免直接删除用户数据。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    try:
        os.replace(path, backup)
    except OSError:
        backup = path.with_name(f"{path.name}.corrupt-{os.getpid()}")
        os.replace(path, backup)
    logger.warning("凭据主密钥不可用（%s），已备份到 %s 并将重建主密钥", reason, backup)


def _load_or_create_master_key() -> tuple[bytes, str]:
    path = _key_path()
    with _KEY_LOCK:
        if _preferred_source() == "dpapi":
            if path.exists():
                try:
                    key = _dpapi_unprotect(path.read_bytes())
                except CredentialVaultError as exc:
                    _backup_unusable_key(path, str(exc))
                    key = os.urandom(32)
                    _write_private_file(path, _dpapi_protect(key))
                source = "dpapi"
            else:
                key = os.urandom(32)
                _write_private_file(path, _dpapi_protect(key))
                source = "dpapi"
        else:
            if path.exists():
                key = path.read_bytes()
                if len(key) != 32:
                    _backup_unusable_key(path, "密钥长度无效")
                    key = os.urandom(32)
                    _write_private_file(path, key)
                source = "keyfile"
            else:
                key = os.urandom(32)
                _write_private_file(path, key)
                source = "keyfile"
    if len(key) != 32:
        raise CredentialVaultError("凭据主密钥长度无效")
    return key, source


def encrypt_secret(secret: str) -> tuple[str, str, str]:
    key, source = _load_or_create_master_key()
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("utf-8"), None)
    return (
        base64.b64encode(ciphertext).decode("ascii"),
        base64.b64encode(nonce).decode("ascii"),
        source,
    )


def decrypt_secret(ciphertext: str, nonce: str, key_source: str) -> str:
    try:
        current = _load_or_create_master_key()
        if current[1] != key_source:
            raise CredentialVaultError("凭据密钥来源不匹配")
        plaintext = AESGCM(current[0]).decrypt(
            base64.b64decode(nonce), base64.b64decode(ciphertext), None
        )
        return plaintext.decode("utf-8")
    except CredentialVaultError:
        raise
    except Exception as exc:
        raise CredentialVaultError("凭据解密失败，可能由旧主密钥加密，请重新录入 SSH 凭据") from exc
