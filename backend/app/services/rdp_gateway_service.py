"""H5 RDP 网关服务：为 guacamole-lite 生成加密连接 token。

架构：浏览器（guacamole-common-js）→ 本 Node 网关（backend/rdp-gateway，
guacamole-lite）→ 进程内纯 Node guacd 兼容层 → @electerm/rdpjs → 设备 RDP。
无需 WSL、Docker 或原生 guacd。

连接参数（主机/端口/账号/密码）在**后端**加密为 Guacamole token 后交给前端，
由前端经 WebSocket 传给网关；浏览器拿不到 AES 密钥，无法伪造连接任意主机。
token 内嵌过期时间，网关在 processConnectionSettings 钩子中校验。

RDP 账号密码按设备保存在 device_credentials（protocol=rdp）中，密文由
credential_vault（DPAPI / 受限权限密钥文件 + AES-GCM）加密；前端只能拿到
用户名与“是否已保存密码”，不能读回明文密码。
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
from app.security import credential_vault

#: 网关监听端口（Node：backend/rdp-gateway）
GATEWAY_PORT = int(os.environ.get("NETOPS_RDP_GATEWAY_PORT", "8789"))
#: 前端 WebSocket 地址（服务端与浏览器同机部署，走 127.0.0.1）
GATEWAY_WS_URL = os.environ.get("NETOPS_RDP_GATEWAY_WS_URL", f"ws://127.0.0.1:{GATEWAY_PORT}/")
#: token 有效期（毫秒）：覆盖打开弹窗并建立 WS 的时间绰绰有余
TOKEN_TTL_MS = int(os.environ.get("NETOPS_RDP_TOKEN_TTL_MS", "120000"))
#: AES 密钥文件（后端与 Node 网关共享，浏览器不可见）
KEY_FILE = PROJECT_ROOT / "data" / "rdp_gateway.key"
#: RDP 默认凭据名称（每台设备一条 protocol=rdp 的凭据）
RDP_CREDENTIAL_NAME = "RDP 默认凭据"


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


def _find_rdp_credential(db: Session, device_id: int) -> DeviceCredential | None:
    """取设备的 RDP 凭据（含曾禁用记录，保存时可恢复启用）。"""
    return db.scalar(
        select(DeviceCredential)
        .where(
            DeviceCredential.device_id == device_id,
            DeviceCredential.protocol == "rdp",
        )
        .order_by(DeviceCredential.id)
    )


def get_rdp_credential_info(db: Session, device_id: int) -> dict:
    """返回已保存 RDP 账号信息（绝不返回密码明文）。"""
    device = db.get(Device, device_id)
    if device is None:
        raise ConflictError("设备不存在")
    credential = _find_rdp_credential(db, device_id)
    return {
        "credential_id": credential.id if credential else None,
        "username": credential.username if credential else (device.rdp_username or None),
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
        raise ConflictError("已保存的 RDP 密码无法解密，请重新输入密码并保存") from exc


def _save_rdp_credential(
    db: Session, device: Device, username: str, password: str,
) -> DeviceCredential:
    """加密保存/更新设备 RDP 凭据，并同步设备 rdp_username。"""
    try:
        ciphertext, nonce, key_source = credential_vault.encrypt_secret(password)
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(f"RDP 凭据加密失败：{exc}") from exc
    port = device.rdp_port or 3389
    credential = _find_rdp_credential(db, device.id)
    if credential is None:
        credential = DeviceCredential(
            device_id=device.id,
            name=RDP_CREDENTIAL_NAME,
            username=username,
            auth_type="password",
            protocol="rdp",
            secret_ciphertext=ciphertext,
            secret_nonce=nonce,
            key_source=key_source,
            port=port,
            enabled=True,
            priority=100,
        )
        db.add(credential)
    else:
        credential.name = RDP_CREDENTIAL_NAME
        credential.username = username
        credential.auth_type = "password"
        credential.secret_ciphertext = ciphertext
        credential.secret_nonce = nonce
        credential.key_source = key_source
        credential.port = port
        credential.enabled = True
    if device.rdp_username != username:
        device.rdp_username = username
    db.flush()
    return credential


def create_rdp_session(
    db: Session, device_id: int, username: str | None, password: str | None,
    width: int = 1280, height: int = 800, dpi: int = 96,
    save_credentials: bool = True,
) -> dict[str, str]:
    """为设备创建一次性 H5 RDP 会话 token。

    - 本次提供了密码：使用该密码；save_credentials=True 时加密永久保存。
    - 本次未提供密码：读取该设备已保存的 RDP 密码。
    """
    device = db.get(Device, device_id)
    if device is None:
        raise ConflictError("设备不存在")
    host = (device.management_ip or "").strip()
    if not host:
        raise ConflictError("设备未配置管理 IP，无法发起远程桌面")

    raw_username = (username or "").strip()
    raw_password = password or ""
    saved = _find_rdp_credential(db, device_id)
    if raw_password:
        if not raw_username:
            raise ConflictError("请填写远程桌面的用户名")
        resolved_username = raw_username
        resolved_password = raw_password
        if save_credentials:
            _save_rdp_credential(db, device, resolved_username, resolved_password)
    elif saved is not None and saved.enabled:
        resolved_username = saved.username
        resolved_password = _decrypt_saved_password(saved)
    else:
        raise ConflictError("请填写远程桌面的用户名和密码")

    port = device.rdp_port or 3389
    settings = {
        "connection": {
            "type": "rdp",
            "settings": {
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
                # 同一设备复用同一个网关会话；关闭/刷新页面后可重新接入，空闲超时才断开
                "session_id": f"device-{device_id}",
            },
        },
        "expires": int(time.time() * 1000) + TOKEN_TTL_MS,
    }
    token = _encrypt_settings(settings, get_or_create_gateway_key())
    return {
        "token": token,
        "ws_url": GATEWAY_WS_URL,
        "target": f"{host}:{port}",
    }
