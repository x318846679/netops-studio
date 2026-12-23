"""H5 图形远程网关服务：为 guacamole-lite 生成加密连接 token（RDP / VNC）。

架构：浏览器（guacamole-common-js）→ 本 Node 网关（backend/rdp-gateway，
guacamole-lite）→ 进程内纯 Node guacd 兼容层 → @electerm/rdpjs（RDP）或
进程内 RFB 客户端（VNC）→ 设备。

连接参数（主机/端口/账号/密码）在**后端**加密为 Guacamole token 后交给前端，
由前端经 WebSocket 传给网关；浏览器拿不到 AES 密钥，无法伪造连接任意主机。
token 内嵌过期时间，网关在 processConnectionSettings 钩子中校验。

凭据统一由远程运维模块管理，保存在 device_credentials（protocol=rdp / vnc）
中，密文由 credential_vault（DPAPI / 受限权限密钥文件 + AES-GCM）加密；本模块
只读取/复用同一套凭据，不再维护独立的 RDP 凭据存储，前端也拿不到密码明文。
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import time

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import PROJECT_ROOT
from app.core.errors import ConflictError
from app.models.assets import Device, DeviceCredential
from app.schemas.remote import CredentialCreate, CredentialUpdate
from app.security import credential_vault
from app.services import remote_service

#: 网关监听端口（Node：backend/rdp-gateway）
GATEWAY_PORT = int(os.environ.get("NETOPS_RDP_GATEWAY_PORT", "8789"))
#: 前端 WebSocket 地址（服务端与浏览器同机部署，走 127.0.0.1）
GATEWAY_WS_URL = os.environ.get("NETOPS_RDP_GATEWAY_WS_URL", f"ws://127.0.0.1:{GATEWAY_PORT}/")
#: token 有效期（毫秒）：覆盖打开弹窗并建立 WS 的时间绰绰有余
TOKEN_TTL_MS = int(os.environ.get("NETOPS_RDP_TOKEN_TTL_MS", "120000"))
#: AES 密钥文件（后端与 Node 网关共享，浏览器不可见）
KEY_FILE = PROJECT_ROOT / "data" / "rdp_gateway.key"
#: 图形会话支持的协议与默认凭据名称（由远程运维模块统一管理）
GRAPHICAL_PROTOCOLS = frozenset({"rdp", "vnc"})
GRAPHICAL_CREDENTIAL_NAMES = {"rdp": "RDP 默认凭据", "vnc": "VNC 默认凭据"}
GRAPHICAL_DEFAULT_PORTS = {"rdp": 3389, "vnc": 5900}


def get_or_create_gateway_key() -> bytes:
    """读取/生成网关 AES-256 密钥（32 字节，文件存 base64）。"""
    if KEY_FILE.exists():
        try:
            key = base64.b64decode(KEY_FILE.read_text(encoding="ascii").strip())
            if len(key) == 32:
                return key
        except (ValueError, OSError):
            pass
    # 32 字节随机数转标准 Base64：与 rdp-gateway/server.js 的
    # Buffer.from(text, 'base64').length === 32 校验 100% 匹配。
    key = base64.b64encode(os.urandom(32)).decode("ascii")
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(key, encoding="ascii")
    return base64.b64decode(key)


def _encrypt_settings(settings: dict, key: bytes) -> str:
    """按 guacamole-lite Crypt 格式加密：base64(JSON({iv, value}))。"""
    iv = secrets.token_bytes(16)
    padder = padding.PKCS7(128).padder()
    # guacamole-lite 解密后按 ASCII 解析 JSON，必须转义非 ASCII 字符
    padded = padder.update(json.dumps(settings, ensure_ascii=True).encode("ascii")) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    payload = json.dumps({
        "iv": base64.b64encode(iv).decode("ascii"),
        "value": base64.b64encode(encrypted).decode("ascii"),
    })
    return base64.b64encode(payload.encode("utf-8")).decode("ascii")


def _normalize_protocol(protocol: str | None) -> str:
    value = (protocol or "rdp").lower()
    if value not in GRAPHICAL_PROTOCOLS:
        raise ConflictError(f"不支持的图形远程协议：{protocol}")
    return value


def _find_graphical_credential(
    db: Session, device_id: int, protocol: str,
) -> DeviceCredential | None:
    """取设备指定协议的默认凭据（含曾禁用记录，供保存时恢复启用）。"""
    return db.scalar(
        select(DeviceCredential)
        .where(
            DeviceCredential.device_id == device_id,
            DeviceCredential.protocol == protocol,
        )
        .order_by(DeviceCredential.priority.desc(), DeviceCredential.id)
    )


def get_rdp_credential_info(db: Session, device_id: int, protocol: str = "rdp") -> dict:
    """返回设备已保存的图形会话账号信息（绝不返回密码明文）。"""
    protocol = _normalize_protocol(protocol)
    device = db.get(Device, device_id)
    if device is None:
        raise ConflictError("设备不存在")
    credential = _find_graphical_credential(db, device_id, protocol)
    default_port = (device.rdp_port or GRAPHICAL_DEFAULT_PORTS["rdp"]) if protocol == "rdp" else GRAPHICAL_DEFAULT_PORTS["vnc"]
    return {
        "credential_id": credential.id if credential else None,
        "username": credential.username if credential else (
            (device.rdp_username or None) if protocol == "rdp" else None
        ),
        "port": (credential.port if credential else None) or default_port,
        "has_password": bool(credential and credential.enabled and credential.secret_ciphertext),
        "updated_at": credential.updated_at if credential else None,
    }


def _decrypt_saved_password(credential: DeviceCredential) -> str:
    try:
        return credential_vault.decrypt_secret(
            credential.secret_ciphertext,
            credential.secret_nonce,
            credential.key_source,
        )
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError("已保存的远程桌面密码无法解密，请重新输入密码并保存") from exc


def _save_graphical_credential(
    db: Session, device: Device, protocol: str, username: str, password: str,
    port: int | None = None,
) -> DeviceCredential:
    """经远程运维模块统一保存/更新设备图形凭据，并同步设备 rdp_username。"""
    name = GRAPHICAL_CREDENTIAL_NAMES[protocol]
    default_port = (device.rdp_port or GRAPHICAL_DEFAULT_PORTS["rdp"]) if protocol == "rdp" else GRAPHICAL_DEFAULT_PORTS["vnc"]
    port = port or default_port
    existing = _find_graphical_credential(db, device.id, protocol)
    if existing is None:
        credential = remote_service.create_credential(db, CredentialCreate(
            device_id=device.id,
            name=name,
            username=username,
            secret=password,
            protocol=protocol,
            port=port,
            enabled=True,
        ))
    else:
        credential = remote_service.update_credential(db, existing.id, CredentialUpdate(
            username=username,
            secret=password,
            port=port,
            enabled=True,
        ))
    if protocol == "rdp" and device.rdp_username != username:
        device.rdp_username = username
    return credential


def create_rdp_session(
    db: Session, device_id: int, username: str | None, password: str | None,
    width: int = 1280, height: int = 800, dpi: int = 96,
    save_credentials: bool = True,
    protocol: str = "rdp",
    credential_id: int | None = None,
    port: int | None = None,
) -> dict[str, str]:
    """为设备创建一次性 H5 图形会话 token（RDP / VNC）。

    凭据来源优先级：
    1. 指定 ``credential_id``：读取远程运维模块中该条凭据（协议须匹配且启用）；
    2. 本次提供密码：使用临时输入，``save_credentials=True`` 时经远程运维模块加密保存；
    3. 否则读取该设备对应协议下已保存的启用凭据。

    VNC 通常只有密码、没有账号，因此只要求密码；RDP 仍要求用户名。
    ``port`` 可覆盖凭据/设备默认端口（例如 VNC 运行在 5901）。
    """
    protocol = _normalize_protocol(protocol)
    device = db.get(Device, device_id)
    if device is None:
        raise ConflictError("设备不存在")
    host = (device.management_ip or "").strip()
    if not host:
        raise ConflictError("设备未配置管理 IP，无法发起远程桌面")

    default_port = GRAPHICAL_DEFAULT_PORTS[protocol]
    raw_username = (username or "").strip()
    raw_password = password or ""

    if credential_id is not None:
        credential = db.get(DeviceCredential, credential_id)
        if credential is None or credential.device_id != device_id:
            raise ConflictError("所选凭据不存在或不属于该设备")
        if (credential.protocol or "ssh").lower() != protocol:
            raise ConflictError(f"所选凭据协议不是 {protocol.upper()}")
        if not credential.enabled:
            raise ConflictError("所选凭据已禁用，请先在远程运维模块启用")
        resolved_username = credential.username
        resolved_password = _decrypt_saved_password(credential)
        port = port or credential.port or default_port
    elif raw_password:
        if protocol == "rdp" and not raw_username:
            raise ConflictError("请填写远程桌面的用户名")
        resolved_username = raw_username
        resolved_password = raw_password
        port = port or ((device.rdp_port or default_port) if protocol == "rdp" else default_port)
        if save_credentials:
            _save_graphical_credential(db, device, protocol, resolved_username, resolved_password, port=port)
    else:
        saved = _find_graphical_credential(db, device_id, protocol)
        if saved is not None and saved.enabled and (
            not raw_username or saved.username == raw_username
        ):
            resolved_username = saved.username
            resolved_password = _decrypt_saved_password(saved)
            port = port or saved.port or default_port
        elif raw_username:
            raise ConflictError(f"请填写 {protocol.upper()} 登录密码，或在远程运维模块保存该凭据")
        elif protocol == "vnc":
            raise ConflictError("请填写 VNC 密码，或在远程运维模块保存该凭据")
        else:
            raise ConflictError(
                "请先在远程运维模块添加 RDP 凭据，或填写用户名和密码"
            )

    settings = {
        "connection": {
            "type": protocol,
            "settings": {
                # guacamole-lite 仅从 connection.settings 逐项取 connect 参数，
                # 因此 type 必须同时放在这里（connection.type 仅用于 routing/handshake）
                "type": protocol,
                "hostname": host,
                "port": str(port),
                "username": resolved_username,
                "password": resolved_password,
                "security": "any",
                # Guacamole 参数值统一为字符串，避免 True/False 被兼容层当作无效值
                "ignore-cert": "true",
                "resize-method": "display-update",
                "enable-wallpaper": "false",
                "enable-font-smoothing": "true",
                "width": str(width),
                "height": str(height),
                "dpi": str(dpi),
                # 同一设备同协议复用一个网关会话；关闭/刷新页面后可重新接入，空闲超时才断开
                "session_id": f"device-{device_id}-{protocol}",
            },
        },
        "expires": int(time.time() * 1000) + TOKEN_TTL_MS,
    }
    token = _encrypt_settings(settings, get_or_create_gateway_key())
    return {
        "token": token,
        "ws_url": GATEWAY_WS_URL,
        "target": f"{host}:{port}",
        "protocol": protocol,
    }
