"""信息采集业务逻辑：配置采集、端口状态采集与真实 IP/MAC 冲突识别。"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError, NotFoundError
from app.models.assets import Device, DeviceCredential, DeviceInterface, DeviceModel
from app.models.network import (
    CollectionResult,
    CollectionTask,
    CollectionTaskTarget,
    DeviceConfigBackup,
    IpAddress,
)
from app.schemas.backups import (
    CollectionResultOut, CollectionTargetOut, CollectionTaskCreate, CollectionTaskOut, IpConflictOut,
)
from app.security import credential_vault
from app.services import backup_service, remote_service, safe_command, status_collector

ARP_RE = re.compile(
    r"\b((?:\d{1,3}\.){3}\d{1,3})\b\s+((?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2})"
)

_COMMAND_BY_CLI = {
    "h3c": "display current-configuration",
    "huawei": "display current-configuration",
    "cisco": "show running-config",
    "generic": "display current-configuration",
}

# 各 CLI 类型的 ARP 表命令
_ARP_COMMAND_BY_CLI = {
    "h3c": "display arp",
    "huawei": "display arp",
    "cisco": "show ip arp",
    "generic": "display arp",
}

# 各 CLI 类型的 LLDP 邻居命令（用于拓扑自动分析的线路关系推断）
_LLDP_COMMAND_BY_CLI = {
    "h3c": "display lldp neighbor-information list",
    "huawei": "display lldp neighbor brief",
    "cisco": "show lldp neighbors",
}

# 各 CLI 类型的路由表命令（用于推断设备间的上下级线路关系）
_ROUTE_COMMAND_BY_CLI = {
    "h3c": "display ip routing-table",
    "huawei": "display ip routing-table",
    "cisco": "show ip route",
    "generic": "display ip routing-table",
}


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_mac(mac: str) -> str:
    return re.sub(r"[^0-9a-fA-F]", "", mac).lower()


def _pretty_mac(mac: str) -> str:
    value = _normalize_mac(mac)
    return ":".join(value[i:i + 2] for i in range(0, len(value), 2))


def _ssh_execute(
    db: Session, device_id: int, credential_id: int, command: str, timeout: int = 30
) -> str:
    """在设备上执行单条命令并返回输出。

    保留此函数作为测试注入点（既有测试通过 monkeypatch 替换它）。

    **只读约束**：命令必须通过 :func:`safe_command.ensure_read_only_command`
    校验，只允许 ``display`` / ``show`` 开头的查询命令——采集通道绝不能
    具备改写设备配置的能力。
    """
    # 只读白名单：命令必须通过校验后才允许下发到设备
    command = safe_command.ensure_read_only_command(command, allow_empty=False)
    credential = db.get(DeviceCredential, credential_id)
    if credential is None:
        raise NotFoundError("SSH 凭据不存在")
    if credential.device_id != device_id:
        raise ConflictError("SSH 凭据不属于该设备")
    if not credential.enabled:
        raise ConflictError("SSH 凭据已禁用")
    device = db.get(Device, device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    host = (device.management_ip or "").strip()
    if not host:
        raise ConflictError("设备未配置管理地址")
    secret = credential_vault.decrypt_secret(
        credential.secret_ciphertext, credential.secret_nonce, credential.key_source
    )
    protocol = (credential.protocol or "ssh").lower()

    # 真实设备连续登录时偶发 TCP RST（10054），且可能发生在命令执行阶段。
    # 整条「连接 + 读取」重试，认证失败/协议不匹配等非网络错误立即失败。
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            client = remote_service.connect_by_protocol(
                host, protocol, credential.port, credential.username, secret
            )
            try:
                # 读取会自动应答设备分页提示符（华为 / 华三的 ``---- More ----``），
                # 并把 SSH 超时等异常转成可读的业务错误，而不是 500。
                output, error, _exit_code = remote_service.exec_command_read(
                    client, command,
                    idle_timeout=float(timeout), total_timeout=float(timeout) * 2.0,
                )
            finally:
                client.close()
            if error and not output:
                raise ConflictError(f"设备返回错误：{error.strip()}")
            return output
        except Exception as exc:
            last_error = exc
            if attempt < 2 and remote_service.is_transient_connection_error(exc):
                time.sleep(1.0 * (attempt + 1))
                continue
            break

    assert last_error is not None  # 仅用于类型收窄，正常不会走到这里
    if isinstance(last_error, AppError):
        raise last_error
    raise ConflictError(remote_service.format_connection_error(protocol, last_error)) from last_error

def _ssh_execute_many(
    db: Session,
    device_id: int,
    credential_id: int,
    commands: list[str],
    timeout: int = 30,
) -> dict[str, str]:
    """在**同一个 SSH 连接**内串行执行多条命令，返回 ``{命令: 输出}``。

    实测华为 USG6000E 在 exec 通道执行完一条命令后会主动断开会话
    （第二条命令报 ``SSH session not active``）。因此这里采用
    「同连接优先、失败即重连并重试该条命令」的策略：既能复用连接减少开销，
    又能兼容会主动断连的设备。单条命令失败不影响其余命令的执行。

    **只读约束**：每条命令都必须通过只读白名单校验。
    """
    # 归一化后再下发（去掉首尾空白）；不合法命令直接抛 409，不会连上设备
    # 输出字典仍以**原始命令串**为键，保持调用方按原命令取值的语义不变
    normalized = [
        (c, safe_command.ensure_read_only_command(c, allow_empty=False)) for c in commands
    ]
    credential = db.get(DeviceCredential, credential_id)
    if credential is None:
        raise NotFoundError("SSH 凭据不存在")
    if credential.device_id != device_id:
        raise ConflictError("SSH 凭据不属于该设备")
    if not credential.enabled:
        raise ConflictError("SSH 凭据已禁用")
    device = db.get(Device, device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    host = (device.management_ip or "").strip()
    if not host:
        raise ConflictError("设备未配置管理地址")
    secret = credential_vault.decrypt_secret(
        credential.secret_ciphertext, credential.secret_nonce, credential.key_source
    )
    protocol = (credential.protocol or "ssh").lower()

    outputs: dict[str, str] = {}
    client = None
    try:
        for raw_command, command in normalized:
            output = ""
            last_error: Exception | None = None
            for _attempt in range(2):
                if client is None:
                    try:
                        client = remote_service.connect_by_protocol(
                            host, protocol, credential.port, credential.username, secret
                        )
                    except Exception as exc:
                        raise ConflictError(remote_service.format_connection_error(protocol, exc)) from exc
                try:
                    output, error, _exit_code = remote_service.exec_command_read(
                        client, command,
                        idle_timeout=float(timeout),
                        total_timeout=float(timeout) * 2.0,
                    )
                    if error and not output:
                        raise ConflictError(f"设备返回错误：{error.strip()}")
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    # 连接已失效：关闭后重连，再试一次
                    try:
                        client.close()
                    except Exception:
                        pass
                    client = None
            if last_error is not None:
                raise ConflictError(f"命令「{command}」执行失败：{last_error}") from last_error
            outputs[raw_command] = output
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
    return outputs


def _cli_type_of(db: Session, device_id: int) -> str:
    """取设备的 CLI 类型；未关联型号时按 generic 处理。"""
    device = db.get(Device, device_id)
    model = db.get(DeviceModel, device.model_id) if device and device.model_id else None
    return model.cli_type if model else "generic"


def default_config_command(db: Session, device_id: int) -> str:
    cli_type = _cli_type_of(db, device_id)
    return _COMMAND_BY_CLI.get(cli_type, _COMMAND_BY_CLI["generic"])


def default_status_command(db: Session, device_id: int) -> str:
    """端口状态采集的默认命令（按 CLI 类型分派）。"""
    cli_type = _cli_type_of(db, device_id)
    return status_collector.STATUS_COMMAND_BY_CLI.get(
        cli_type, status_collector.STATUS_COMMAND_BY_CLI["generic"]
    )


def _default_command(db: Session, task: CollectionTask) -> str:
    if task.command:
        return task.command
    if task.task_type == "ip_conflict":
        cli_type = _cli_type_of(db, task.device_id) if task.device_id else "generic"
        return _ARP_COMMAND_BY_CLI.get(cli_type, _ARP_COMMAND_BY_CLI["generic"])
    if task.task_type == "interface_status":
        return default_status_command(db, task.device_id) if task.device_id else "display interface"
    return default_config_command(db, task.device_id) if task.device_id else _COMMAND_BY_CLI["generic"]


def _task_device_ids(task: CollectionTask) -> list[int]:
    """取任务的设备清单：批量任务读 device_ids，单设备任务读 device_id。"""
    if task.device_ids:
        try:
            data = json.loads(task.device_ids)
        except (TypeError, ValueError):
            data = []
        if isinstance(data, list):
            ids = [int(x) for x in data if str(x).isdigit()]
            if ids:
                return ids
    return [task.device_id] if task.device_id else []


def _task_credential_ids(task: CollectionTask) -> list[int | None]:
    """取任务的凭据清单，与设备清单一一对应（缺省为 None 表示使用设备默认凭据）。"""
    if task.credential_ids:
        try:
            data = json.loads(task.credential_ids)
        except (TypeError, ValueError):
            data = []
        if isinstance(data, list):
            return [int(x) if str(x).isdigit() else None for x in data]
    return [task.credential_id] * len(_task_device_ids(task))


def _target_to_out(db: Session, target: CollectionTaskTarget) -> CollectionTargetOut:
    device = db.get(Device, target.device_id)
    return CollectionTargetOut(
        id=target.id,
        task_id=target.task_id,
        device_id=target.device_id,
        device_name=device.name if device else None,
        credential_id=target.credential_id,
        status=target.status,
        error=target.error,
        summary=target.summary,
        command=target.command,
    )


def _task_to_out(db: Session, task: CollectionTask) -> CollectionTaskOut:
    device = db.get(Device, task.device_id) if task.device_id else None
    targets = list(db.scalars(
        select(CollectionTaskTarget)
        .where(CollectionTaskTarget.task_id == task.id)
        .order_by(CollectionTaskTarget.id)
    ))
    return CollectionTaskOut(
        id=task.id,
        name=task.name,
        task_type=task.task_type,
        device_id=task.device_id,
        device_name=device.name if device else None,
        credential_id=task.credential_id,
        command=task.command,
        status=task.status,
        error=task.error,
        started_at=task.started_at,
        finished_at=task.finished_at,
        created_at=task.created_at,
        device_ids=_task_device_ids(task),
        targets=[_target_to_out(db, t) for t in targets],
    )


def list_tasks(db: Session, task_type: str | None = None) -> list[CollectionTaskOut]:
    query = select(CollectionTask)
    if task_type:
        query = query.where(CollectionTask.task_type == task_type)
    tasks = db.scalars(query.order_by(CollectionTask.id.desc()))
    return [_task_to_out(db, task) for task in tasks]


def get_task(db: Session, task_id: int) -> CollectionTask:
    task = db.get(CollectionTask, task_id)
    if task is None:
        raise NotFoundError("采集任务不存在")
    return task


def _default_credential_for(db: Session, device_id: int) -> int | None:
    """取设备默认凭据（第一条启用的凭据），用于批量采集未显式指定凭据时。"""
    row = db.scalar(
        select(DeviceCredential)
        .where(DeviceCredential.device_id == device_id, DeviceCredential.enabled.is_(True))
        .order_by(DeviceCredential.id)
    )
    return row.id if row else None


def create_task(db: Session, payload: CollectionTaskCreate, user_id: int) -> CollectionTask:
    # 自定义命令先过只读白名单：不允许把变更类命令排进采集队列
    # 校验通过后存归一化后的命令（去掉首尾空白），执行时不再二次猜测
    command = safe_command.ensure_read_only_command(payload.command)
    device_ids = payload.device_ids or ([payload.device_id] if payload.device_id else [])
    if not device_ids:
        raise NotFoundError("请至少指定一台设备")
    credential_ids = list(payload.credential_ids) if payload.credential_ids else []
    if not credential_ids:
        if payload.credential_id:
            credential_ids = [payload.credential_id] * len(device_ids)
        else:
            credential_ids = [_default_credential_for(db, did) for did in device_ids]

    for device_id, credential_id in zip(device_ids, credential_ids):
        if db.get(Device, device_id) is None:
            raise NotFoundError(f"设备不存在：{device_id}")
        if credential_id is None:
            raise ConflictError(f"设备 {device_id} 没有可用的 SSH 凭据")
        credential = db.get(DeviceCredential, credential_id)
        if credential is None:
            raise NotFoundError("SSH 凭据不存在")
        if credential.device_id != device_id:
            raise ConflictError(f"SSH 凭据不属于设备 {device_id}")

    is_batch = len(device_ids) > 1
    task = CollectionTask(
        name=payload.name,
        task_type=payload.task_type,
        device_id=None if is_batch else device_ids[0],
        credential_id=None if is_batch else credential_ids[0],
        device_ids=json.dumps(device_ids, ensure_ascii=False) if is_batch else None,
        credential_ids=json.dumps(credential_ids, ensure_ascii=False) if is_batch else None,
        command=command,
        status="pending",
        params=json.dumps(payload.params or {}, ensure_ascii=False),
        created_by=user_id,
    )
    db.add(task)
    db.flush()
    if is_batch:
        for device_id, credential_id in zip(device_ids, credential_ids):
            db.add(CollectionTaskTarget(
                task_id=task.id,
                device_id=device_id,
                credential_id=credential_id,
                status="pending",
            ))
        db.flush()
    return task


def delete_task(db: Session, task_id: int) -> None:
    task = get_task(db, task_id)
    db.delete(task)
    db.flush()


def _parse_arp(output: str, db: Session, task_device_id: int | None) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    entries: list[dict[str, str]] = []
    macs_by_ip: dict[str, set[str]] = {}
    for line in output.splitlines():
        match = ARP_RE.search(line)
        if not match:
            continue
        ip = match.group(1)
        mac = _normalize_mac(match.group(2))
        entries.append({"ip": ip, "mac": _pretty_mac(mac), "source": line.strip()})
        macs_by_ip.setdefault(ip, set()).add(mac)

    conflicts: list[dict[str, str]] = []
    detected_at = _now_text()
    for ip, macs in macs_by_ip.items():
        if len(macs) > 1:
            conflicts.append({
                "ip": ip,
                "macs": ", ".join(_pretty_mac(mac) for mac in sorted(macs)),
                "kind": "multiple_mac",
                "detail": f"同一 IP {ip} 在 ARP 表中对应 {len(macs)} 个不同 MAC 地址",
                "detected_at": detected_at,
                "device_id": str(task_device_id) if task_device_id else "",
            })
            continue
        observed = next(iter(macs))
        ip_rows = db.scalars(
            select(IpAddress).where(IpAddress.address == ip, IpAddress.device_id.is_not(None))
        )
        for row in ip_rows:
            device = db.get(Device, row.device_id)
            if device and device.mac_address and _normalize_mac(device.mac_address) != observed:
                conflicts.append({
                    "ip": ip,
                    "macs": _pretty_mac(observed),
                    "kind": "mac_mismatch",
                    "detail": f"ARP 表 MAC {_pretty_mac(observed)} 与设备登记 MAC {device.mac_address} 不一致",
                    "detected_at": detected_at,
                    "device_id": str(row.device_id),
                })
    return entries, conflicts


def _apply_interface_status(
    db: Session, device_id: int, items: list[status_collector.InterfaceStatus]
) -> dict[str, Any]:
    """把采集到的端口状态写入接口台账。

    只更新台账中**已存在**的接口，不新建接口——接口清单的来源仍是配置解析，
    这里仅补齐「运行状态 / 管理状态 / 速率 / 双工」这些配置里读不出来的字段。
    人工显式改过（锁定）的字段跳过，与配置同步的规则保持一致。
    """
    from app.services import interface_service

    existing = {
        iface.name: iface
        for iface in db.scalars(
            select(DeviceInterface).where(DeviceInterface.device_id == device_id)
        )
    }
    locked_map = {name: set(interface_service.read_manual_fields(i)) for name, i in existing.items()}
    now = _now_text()
    updated = 0
    created = 0
    skipped_locked = 0
    details: list[dict[str, Any]] = []
    for item in items:
        target = existing.get(item.name)
        if target is None:
            continue
        locked = locked_map.get(item.name, set())
        changes: dict[str, str] = {}
        if item.status and "status" not in locked:
            if (target.status or "").strip().lower() != item.status:
                target.status = item.status
                changes["status"] = item.status
        if item.admin_status and "admin_status" not in locked:
            if (target.admin_status or "").strip().lower() != item.admin_status:
                target.admin_status = item.admin_status
                changes["admin_status"] = item.admin_status
        if item.speed and "speed" not in locked:
            if (target.speed or "").strip().lower() != item.speed.lower():
                target.speed = item.speed
                changes["speed"] = item.speed
        if item.duplex and "duplex" not in locked:
            if (target.duplex or "").strip().lower() != item.duplex:
                target.duplex = item.duplex
                changes["duplex"] = item.duplex
        if "status" in locked or "admin_status" in locked:
            skipped_locked += 1
        if changes:
            updated += 1
        target.last_synced_at = now
        details.append({
            "name": item.name,
            "status": item.status,
            "admin_status": item.admin_status,
            "speed": item.speed,
            "duplex": item.duplex,
            "changed": sorted(changes.keys()),
        })
    db.flush()
    return {
        "updated": updated,
        "created": created,
        "skipped_locked": skipped_locked,
        "total": len(items),
        "interfaces": details,
    }


def _store_config_and_sync_interfaces(
    db: Session, device_id: int, config_text: str, notes: str
) -> int | None:
    """存配置备份并同步接口清单，返回备份 ID。

    配置内容未变化时**不视为错误**——复用已有备份同步接口清单即可，
    不能因此中断端口状态与拓扑发现的采集。
    """
    from app.services import interface_service

    if not config_text.strip():
        return None
    try:
        backup = backup_service.store_collected_backup(
            db, device_id, config_text, notes=notes
        )
    except ConflictError:
        backup = db.scalar(
            select(DeviceConfigBackup)
            .where(DeviceConfigBackup.device_id == device_id)
            .order_by(DeviceConfigBackup.version.desc())
        )
        if backup is None:
            return None
    interface_service.sync_interfaces(db, device_id, backup.id, prune=False)
    return backup.id


def collect_status_now(
    db: Session, device_id: int, credential_id: int | None = None
) -> dict[str, Any]:
    """立即采集单台设备的端口状态并写入接口台账。

    与批量任务走同一套命令与解析逻辑，只是同步执行并直接返回摘要。
    """
    device = db.get(Device, device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    if credential_id is None:
        credential_id = _default_credential_for(db, device_id)
    if credential_id is None:
        raise ConflictError("该设备没有可用的 SSH 凭据，请先在「远程连接」中配置")

    cli_type = _cli_type_of(db, device_id)
    config_command = default_config_command(db, device_id)
    status_command = default_status_command(db, device_id)
    commands = [config_command, status_command]
    commands.extend(c for c in status_collector.FALLBACK_STATUS_COMMANDS if c not in commands)
    outputs = _ssh_execute_many(db, device_id, credential_id, commands)

    _store_config_and_sync_interfaces(
        db, device_id, outputs.get(config_command, ""), "即时端口状态采集同步配置"
    )

    merged: list[status_collector.InterfaceStatus] = []
    seen: set[str] = set()
    for cmd in [status_command] + list(status_collector.FALLBACK_STATUS_COMMANDS):
        text = outputs.get(cmd)
        if not text:
            continue
        parsed = status_collector.parse_interface_status(text, cli_type)
        if not parsed:
            continue
        for item in parsed:
            if item.name in seen:
                continue
            seen.add(item.name)
            merged.append(item)
        break

    applied = _apply_interface_status(db, device_id, merged)
    summary = (
        f"采集 {applied['total']} 个端口状态，"
        f"更新 {applied['updated']} 个接口"
        + (f"，跳过人工锁定 {applied['skipped_locked']} 项" if applied["skipped_locked"] else "")
    )
    return {
        "parsed": applied["total"],
        "updated": applied["updated"],
        "skipped_locked": applied["skipped_locked"],
        "summary": summary,
        "interfaces": applied["interfaces"],
    }


def _collect_one_device(
    db: Session,
    task: CollectionTask,
    device_id: int,
    credential_id: int | None,
    command: str,
) -> tuple[str, str, dict[str, Any], CollectionResult]:
    """在单台设备上执行一次采集，返回 ``(结果类型, 摘要, 载荷, 结果记录)``。

    单设备任务走 ``_ssh_execute``（测试注入点）；批量任务走 ``_ssh_execute_many``，
    在同一 SSH 连接内串行执行配置 / 状态 / LLDP 等多条命令。
    """
    if task.task_type == "config":
        output = _ssh_execute(db, device_id, credential_id, command)
        backup = backup_service.store_collected_backup(
            db, device_id, output, notes=f"采集任务 #{task.id}"
        )
        payload: dict[str, Any] = {
            "backup_id": backup.id,
            "version": backup.version,
            "bytes": len(output),
            "command": command,
        }
        return "config", f"采集配置成功，生成备份 v{backup.version}", payload, None  # type: ignore[return-value]

    if task.task_type == "ip_conflict":
        output = _ssh_execute(db, device_id, credential_id, command)
        entries, conflicts = _parse_arp(output, db, device_id)
        payload = {"entries": entries, "conflicts": conflicts, "command": command}
        return (
            "ip_conflict",
            f"采集 {len(entries)} 条 ARP 记录，发现 {len(conflicts)} 个 IP 冲突",
            payload,
            None,  # type: ignore[arg-type]
        )

    if task.task_type == "interface_status":
        from app.services import interface_service

        cli_type = _cli_type_of(db, device_id)
        # 一次连接内取三份数据：配置（用于建立接口清单）、端口状态、LLDP 邻居
        config_command = default_config_command(db, device_id)
        status_command = command
        commands = [config_command, status_command]
        commands.extend(c for c in status_collector.FALLBACK_STATUS_COMMANDS if c not in commands)
        outputs = _ssh_execute_many(db, device_id, credential_id, commands)

        # 1) 先用配置建立/刷新接口清单，台账里没有的接口才能落到状态
        backup_id = _store_config_and_sync_interfaces(
            db, device_id, outputs.get(config_command, ""), f"端口状态采集 #{task.id}"
        )

        # 2) 解析端口状态并写入台账
        merged: list[status_collector.InterfaceStatus] = []
        seen: set[str] = set()
        for cmd in [status_command] + list(status_collector.FALLBACK_STATUS_COMMANDS):
            text = outputs.get(cmd)
            if not text:
                continue
            parsed = status_collector.parse_interface_status(text, cli_type)
            if not parsed:
                continue
            for item in parsed:
                if item.name in seen:
                    continue
                seen.add(item.name)
                merged.append(item)
            break
        applied = _apply_interface_status(db, device_id, merged)
        payload = {
            "command": status_command,
            "config_command": config_command,
            "backup_id": backup_id,
            "parsed": applied["total"],
            "updated": applied["updated"],
            "skipped_locked": applied["skipped_locked"],
            "interfaces": applied["interfaces"],
        }
        return (
            "interface_status",
            f"采集 {applied['total']} 个端口状态，更新 {applied['updated']} 个接口",
            payload,
            None,  # type: ignore[arg-type]
        )

    if task.task_type == "discovery":
        """拓扑发现采集：一次连接内取齐分析所需的全部数据。"""
        cli_type = _cli_type_of(db, device_id)
        config_command = default_config_command(db, device_id)
        status_command = default_status_command(db, device_id)
        lldp_command = _LLDP_COMMAND_BY_CLI.get(cli_type, _LLDP_COMMAND_BY_CLI["huawei"])
        route_command = _ROUTE_COMMAND_BY_CLI.get(cli_type, _ROUTE_COMMAND_BY_CLI["generic"])
        commands = [config_command, status_command, lldp_command, route_command]
        outputs = _ssh_execute_many(db, device_id, credential_id, commands)

        backup_id = _store_config_and_sync_interfaces(
            db, device_id, outputs.get(config_command, ""), f"拓扑发现采集 #{task.id}"
        )

        status_text = outputs.get(status_command, "")
        interfaces = status_collector.parse_interface_status(status_text, cli_type)
        lldp_text = outputs.get(lldp_command, "")
        neighbors = status_collector.parse_lldp_neighbors(lldp_text)
        route_text = outputs.get(route_command, "")
        routes = status_collector.parse_route_table(route_text)

        payload = {
            "config_command": config_command,
            "status_command": status_command,
            "lldp_command": lldp_command,
            "route_command": route_command,
            "backup_id": backup_id,
            "interfaces": [
                {
                    "name": i.name,
                    "status": i.status,
                    "admin_status": i.admin_status,
                    "speed": i.speed,
                    "duplex": i.duplex,
                    "ip_address": i.ip_address,
                }
                for i in interfaces
            ],
            "lldp_neighbors": [
                {
                    "local_interface": n.local_interface,
                    "remote_device": n.remote_device,
                    "remote_interface": n.remote_interface,
                    "remote_mac": n.remote_mac,
                    "management_address": n.management_address,
                }
                for n in neighbors
            ],
            "routes": routes,
        }
        return (
            "discovery",
            f"采集 {len(interfaces)} 个接口状态、{len(neighbors)} 条 LLDP 邻居、{len(routes)} 条路由",
            payload,
            None,  # type: ignore[arg-type]
        )

    raise ConflictError(f"不支持的采集类型：{task.task_type}")


def run_task(db: Session, task_id: int) -> CollectionTask:
    task = get_task(db, task_id)
    if task.status == "running":
        raise ConflictError("采集任务正在运行")
    device_ids = _task_device_ids(task)
    credential_ids = _task_credential_ids(task)
    if not device_ids:
        raise ConflictError("采集任务缺少设备或凭据")
    task.status = "running"
    task.started_at = _now_text()
    task.error = None
    db.flush()

    targets = list(db.scalars(
        select(CollectionTaskTarget)
        .where(CollectionTaskTarget.task_id == task.id)
        .order_by(CollectionTaskTarget.id)
    ))
    is_batch = len(device_ids) > 1
    if is_batch and not targets:
        # 兼容旧数据：批量任务缺少明细时按清单补建
        for device_id, credential_id in zip(device_ids, credential_ids):
            target = CollectionTaskTarget(
                task_id=task.id, device_id=device_id,
                credential_id=credential_id, status="pending",
            )
            db.add(target)
            targets.append(target)
        db.flush()

    # 关键：连接设备前提交。SQLite 的写事务从 flush 开始就持有写锁，
    # 若把几十台设备的 SSH/ telnet 等待都包在同一个事务里，期间的登录、
    # 审计日志等写入都会等到 busy_timeout 后报「database is locked」。
    db.commit()

    task_id = task.id
    succeeded = 0
    failed = 0
    errors: list[str] = []
    for index, device_id in enumerate(device_ids):
        credential_id = credential_ids[index] if index < len(credential_ids) else None
        command = task.command or ""
        target = targets[index] if index < len(targets) else None
        target_id = target.id if target is not None else None
        try:
            if credential_id is None:
                credential_id = _default_credential_for(db, device_id)
            command = _default_command(db, task)
            if credential_id is None:
                raise ConflictError("设备没有可用的 SSH 凭据")
            result_type, summary, payload, _ = _collect_one_device(
                db, task, device_id, credential_id, command
            )
            result = CollectionResult(
                task_id=task_id,
                device_id=device_id,
                result_type=result_type,
                summary=summary,
                payload=json.dumps(payload, ensure_ascii=False),
            )
            db.add(result)
            if target is not None:
                target.status = "success"
                target.summary = summary
                target.command = command
                target.error = None
            # 每台设备落库后立即提交，不把网络等待时间留给写事务。
            db.commit()
            succeeded += 1
        except Exception as exc:
            failed += 1
            message = exc.message if isinstance(exc, AppError) else (str(exc) or exc.__class__.__name__)
            errors.append(message)
            # 采集中途可能已经写过配置备份/接口状态；失败时整体回滚这一台，
            # 再单独提交目标状态，避免留下半台设备的数据。
            db.rollback()
            task = db.get(CollectionTask, task_id)
            if target_id is not None:
                target = db.get(CollectionTaskTarget, target_id)
                if target is not None:
                    target.status = "failed"
                    target.error = message
                    target.command = command
            if not is_batch:
                # 单设备任务保持原有语义：失败即整体失败并抛错
                task.status = "failed"
                task.error = message
                task.finished_at = _now_text()
                db.commit()
                raise ConflictError(f"采集失败：{message}") from exc
            db.commit()

    task.finished_at = _now_text()
    if failed == 0:
        task.status = "success"
        task.error = None
    elif succeeded == 0:
        task.status = "failed"
        task.error = "；".join(errors)[:1000]
    else:
        task.status = "partial"
        task.error = (
            f"{succeeded} 台成功，{failed} 台失败：" + "；".join(errors)
        )[:1000]
    db.commit()
    return task


def _result_to_out(db: Session, result: CollectionResult) -> CollectionResultOut:
    device = db.get(Device, result.device_id) if result.device_id else None
    return CollectionResultOut(
        id=result.id,
        task_id=result.task_id,
        device_id=result.device_id,
        device_name=device.name if device else None,
        result_type=result.result_type,
        summary=result.summary,
        payload=result.payload,
        created_at=result.created_at,
    )


def list_results(db: Session, task_id: int) -> list[CollectionResultOut]:
    get_task(db, task_id)
    results = db.scalars(
        select(CollectionResult).where(CollectionResult.task_id == task_id).order_by(CollectionResult.id.desc())
    )
    return [_result_to_out(db, result) for result in results]


def list_ip_conflicts(db: Session) -> list[IpConflictOut]:
    results = db.scalars(
        select(CollectionResult).where(CollectionResult.result_type == "ip_conflict")
        .order_by(CollectionResult.id.desc())
    )
    conflicts: list[IpConflictOut] = []
    for result in results:
        try:
            payload = json.loads(result.payload)
        except (TypeError, ValueError):
            continue
        for item in payload.get("conflicts", []):
            raw_device_id = item.get("device_id")
            conflicts.append(IpConflictOut(
                task_id=result.task_id,
                device_id=int(raw_device_id) if str(raw_device_id).isdigit() else result.device_id,
                ip=item.get("ip", ""),
                macs=item.get("macs", "").split(", ") if isinstance(item.get("macs"), str) else item.get("macs", []),
                kind=item.get("kind", "unknown"),
                detail=item.get("detail", ""),
                detected_at=item.get("detected_at"),
            ))
    return conflicts
