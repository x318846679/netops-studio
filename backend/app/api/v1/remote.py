"""SSH 远程运维 API：凭据、会话、命令与 WebSocket 终端。"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, Query, WebSocket
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.core.database import SessionLocal
from app.core.errors import AppError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.logging import logger
from app.models.assets import DeviceCredential
from app.models.auth import User
from app.repositories.user import UserRepository
from app.schemas.remote import (
    CommandCreate, CommandOut, CredentialCreate, CredentialOut, CredentialUpdate,
    GraphicalSessionCreate, GraphicalSessionOut, SessionCreate, SessionOut,
)
from app.security.jwt import decode_access_token
from app.services import remote_service, rdp_gateway_service

router = APIRouter(prefix="/remote", tags=["远程运维"])

#: 终端控制帧前缀——前端以 \x00 开头发送 JSON 控制指令（如调整终端尺寸），
#: 其余内容一律视为「原样写入设备 shell 的字节」。
_CONTROL_PREFIX = "\x00"


def _redact(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key != "secret"}


# ---------- SSH 凭据 ----------

@router.get("/credentials", response_model=list[CredentialOut], summary="SSH 凭据列表")
def list_credentials(
    device_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("remote:read")),
) -> list[CredentialOut]:
    return remote_service.list_credentials(db, device_id=device_id)


@router.post("/credentials", response_model=CredentialOut, summary="新建 SSH 凭据")
def create_credential(
    payload: CredentialCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> CredentialOut:
    credential = remote_service.create_credential(db, payload)
    log_action(
        db, "remote.credential.create", user_id=user.id, username=user.username,
        target_type="device_credential", target_id=credential.id,
        after=_redact(payload.model_dump()),
    )
    db.commit()
    return remote_service._credential_to_out(db, credential)


@router.put("/credentials/{credential_id}", response_model=CredentialOut, summary="编辑 SSH 凭据")
def update_credential(
    credential_id: int, payload: CredentialUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> CredentialOut:
    before = CredentialOut.model_validate(
        remote_service.get_credential_for_audit(db, credential_id)
    ).model_dump()
    credential = remote_service.update_credential(db, credential_id, payload)
    log_action(
        db, "remote.credential.update", user_id=user.id, username=user.username,
        target_type="device_credential", target_id=credential_id,
        before=_redact(before), after=_redact(payload.model_dump(exclude_unset=True)),
    )
    db.commit()
    return remote_service._credential_to_out(db, credential)


@router.delete("/credentials/{credential_id}", summary="删除 SSH 凭据")
def delete_credential(
    credential_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> dict[str, str]:
    remote_service.delete_credential(db, credential_id)
    log_action(
        db, "remote.credential.delete", user_id=user.id, username=user.username,
        target_type="device_credential", target_id=credential_id,
    )
    db.commit()
    return {"message": "SSH 凭据已删除"}


# ---------- RDP / VNC 图形会话（凭据统一由远程运维模块管理） ----------

@router.post("/graphical-session", response_model=GraphicalSessionOut, summary="发起 RDP/VNC 图形会话（H5）")
def create_graphical_session(
    payload: GraphicalSessionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> GraphicalSessionOut:
    """使用远程运维凭据发起 H5 图形会话，密码只经后端加密写入网关票据。"""
    credential = db.get(DeviceCredential, payload.credential_id)
    if credential is None:
        raise NotFoundError("远程凭据不存在")
    result = rdp_gateway_service.create_rdp_session(
        db, credential.device_id, None, None,
        width=payload.width, height=payload.height, dpi=payload.dpi,
        credential_id=payload.credential_id,
        protocol=(credential.protocol or "ssh").lower(),
    )
    log_action(
        db, "remote.graphical_session.open", user_id=user.id, username=user.username,
        target_type="device_credential", target_id=credential.id,
        after={"device_id": credential.device_id, "protocol": result["protocol"],
               "target": result["target"]},
    )
    db.commit()
    return GraphicalSessionOut(**result)


# ---------- SSH 会话 ----------

@router.get("/sessions", response_model=list[SessionOut], summary="SSH 会话列表")
def list_sessions(
    status: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("remote:read")),
) -> list[SessionOut]:
    return remote_service.list_sessions(db, status=status)


@router.post("/sessions", response_model=SessionOut, summary="建立 SSH 会话")
def open_session(
    payload: SessionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> SessionOut:
    session = remote_service.open_session(db, user.id, payload)
    log_action(
        db, "remote.session.open", user_id=user.id, username=user.username,
        target_type="device_session", target_id=session.id,
        after={"device_id": session.device_id, "remote_addr": session.remote_addr},
    )
    db.commit()
    return remote_service._session_to_out(db, session)


@router.delete("/sessions/records", summary="批量清理 SSH 会话记录")
def delete_sessions_records(
    device_id: int | None = None,
    only_disconnected: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> dict[str, int]:
    """永久删除会话记录（可按设备、可只清理已断开的历史记录）。

    静态路径 ``/sessions/records`` 必须注册在 ``/sessions/{session_id}`` 之前，
    否则会被当作 session_id 解析而返回 422。
    """
    count = remote_service.delete_sessions_bulk(
        db, device_id=device_id, only_disconnected=only_disconnected
    )
    log_action(
        db, "remote.session.records.delete", user_id=user.id, username=user.username,
        target_type="device_session",
        after={"count": count, "device_id": device_id, "only_disconnected": only_disconnected},
    )
    db.commit()
    return {"deleted": count}


@router.delete("/sessions/{session_id}", summary="断开 SSH 会话")
def close_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> dict[str, str]:
    remote_service.close_session(db, session_id)
    log_action(
        db, "remote.session.close", user_id=user.id, username=user.username,
        target_type="device_session", target_id=session_id,
    )
    db.commit()
    return {"message": "SSH 会话已断开"}


@router.delete("/sessions/{session_id}/record", summary="永久删除单条 SSH 会话记录")
def delete_session_record(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> dict[str, str]:
    """永久删除一条会话记录（先断开连接，再从数据库移除）。

    与 ``DELETE /sessions/{id}``（仅断开、保留记录）区分开，避免误删历史。
    """
    session = remote_service.get_session(db, session_id)
    device_id = session.device_id
    remote_service.delete_session(db, session_id)
    log_action(
        db, "remote.session.record.delete", user_id=user.id, username=user.username,
        target_type="device_session", target_id=session_id,
        after={"device_id": device_id},
    )
    db.commit()
    return {"message": "SSH 会话记录已删除"}


@router.post("/sessions/{session_id}/commands", response_model=CommandOut, summary="执行远程命令")
def execute_command(
    session_id: int, payload: CommandCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("remote:write")),
) -> CommandOut:
    result = remote_service.execute_command(db, session_id, payload)
    log_action(
        db, "remote.session.command", user_id=user.id, username=user.username,
        target_type="device_session", target_id=session_id,
        after={"command": payload.command[:200], "exit_code": result.exit_code},
    )
    db.commit()
    return result


def _websocket_user(token: str, db: Session) -> User:
    if not token:
        raise UnauthorizedError()
    payload = decode_access_token(token)
    user = UserRepository(db).get_by_id(int(payload["sub"]))
    if user is None or not user.is_active:
        raise UnauthorizedError("账号已停用或不存在")
    permissions = user.permissions
    allowed = user.is_superuser or any(
        code in permissions for code in ("*", "remote:*", "remote:write", "remote:read")
    )
    if not allowed:
        raise ForbiddenError("缺少权限：remote:write")
    return user


async def _handle_control(session_id: int, payload: str) -> None:
    """处理前端发来的终端控制指令（JSON）。"""
    try:
        message = json.loads(payload)
    except (TypeError, ValueError):
        return
    if not isinstance(message, dict):
        return
    if message.get("type") == "resize":
        width = int(message.get("cols") or 0)
        height = int(message.get("rows") or 0)
        if width > 0 and height > 0:
            remote_service.resize_shell(session_id, width, height)


def _audit_terminal_session(
    session_id: int, user_id: int, username: str, action: str
) -> None:
    """终端审计使用短会话，绝不让数据库会话跨越 WebSocket 的整个生命周期。"""
    db = SessionLocal()
    try:
        log_action(
            db, action, user_id=user_id, username=username,
            target_type="device_session", target_id=session_id,
        )
    except Exception:
        # 审计失败不能阻断人工运维通道，也不能把可疑事务留在会话里
        logger.exception("终端审计日志写入失败：action=%s session=%s", action, session_id)
    finally:
        db.close()


@router.websocket("/ws/sessions/{session_id}")
async def terminal(
    websocket: WebSocket,
    session_id: int,
    token: str = Query(...),
) -> None:
    auth_db = SessionLocal()
    try:
        user = _websocket_user(token, auth_db)
        remote_service.get_session(auth_db, session_id)
        user_id, username = user.id, user.username
    except AppError as exc:
        auth_db.close()
        await websocket.close(code=1008, reason=exc.message)
        return
    except Exception:
        auth_db.close()
        logger.exception("终端鉴权失败：session=%s", session_id)
        await websocket.close(code=1011, reason="终端鉴权失败")
        return
    finally:
        # 鉴权与会话校验都已把需要的字段取成标量，连接不再依赖这个会话。
        if auth_db.is_active:
            auth_db.close()

    _audit_terminal_session(session_id, user_id, username, "remote.session.terminal.open")
    await websocket.accept()

    try:
        shell_db = SessionLocal()
        try:
            channel = remote_service.open_shell(shell_db, session_id)
        finally:
            shell_db.close()
    except AppError as exc:
        await websocket.send_text(f"错误：{exc.message}")
        await websocket.close(code=1011, reason=exc.message)
        return
    except Exception as exc:
        logger.exception("终端打开失败：session=%s", session_id)
        await websocket.send_text(f"错误：{exc}")
        await websocket.close(code=1011, reason="终端打开失败")
        return

    async def receive_loop() -> None:
        while True:
            data = await websocket.receive_text()
            if data.startswith(_CONTROL_PREFIX):
                # 控制帧：JSON 指令（如 resize），不写入设备 shell
                await _handle_control(session_id, data[len(_CONTROL_PREFIX):])
                continue
            # 其余内容原样写入设备 shell——终端仿真（xterm.js）会自行处理
            # 回车、Tab、Ctrl 键与方向键，后端不做任何字符加工。
            remote_service.write_shell(session_id, data)

    async def send_loop() -> None:
        # 设备输出按块到达，一个汉字可能被网络分片切成两块——用流式解码器
        # 跨块缓冲，并自动适配设备编码（中文设备多为 GBK，固定按 UTF-8 解会乱码）
        decoder = remote_service.DeviceStreamDecoder()
        while True:
            data = await asyncio.to_thread(remote_service.read_shell, channel)
            if not data:
                break
            text = decoder.decode(data)
            if text:
                await websocket.send_text(text)
        # 通道关闭：输出残留的未完整字节，不丢内容
        tail = decoder.flush()
        if tail:
            await websocket.send_text(tail)

    tasks = [asyncio.create_task(receive_loop()), asyncio.create_task(send_loop())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        remote_service.close_shell(session_id)
        _audit_terminal_session(session_id, user_id, username, "remote.session.terminal.close")
        if websocket.client_state.name != "DISCONNECTED":
            await websocket.close()
