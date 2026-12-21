"""设备配置备份业务逻辑：版本链、内容指纹与配置差异。"""
from __future__ import annotations

import difflib
import hashlib
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device
from app.models.network import DeviceConfigBackup
from app.schemas.backups import BackupDiffOut, BackupOut


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def _config_hash(text: str) -> str:
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()


def _device_name(db: Session, device_id: int) -> str | None:
    device = db.get(Device, device_id)
    return device.name if device else None


def _backup_to_out(db: Session, backup: DeviceConfigBackup) -> BackupOut:
    return BackupOut(
        id=backup.id,
        device_id=backup.device_id,
        device_name=_device_name(db, backup.device_id),
        version=backup.version,
        config_text=backup.config_text,
        config_hash=backup.config_hash,
        collected_at=backup.collected_at,
        source=backup.source,
        notes=backup.notes,
        created_at=backup.created_at,
        updated_at=backup.updated_at,
    )


def list_backups(db: Session, device_id: int | None = None) -> list[BackupOut]:
    query = select(DeviceConfigBackup)
    if device_id is not None:
        query = query.where(DeviceConfigBackup.device_id == device_id)
    backups = db.scalars(query.order_by(DeviceConfigBackup.device_id, DeviceConfigBackup.version.desc()))
    return [_backup_to_out(db, backup) for backup in backups]


def get_backup(db: Session, backup_id: int) -> DeviceConfigBackup:
    backup = db.get(DeviceConfigBackup, backup_id)
    if backup is None:
        raise NotFoundError("配置备份不存在")
    return backup


def _next_version(db: Session, device_id: int) -> int:
    latest = db.scalar(
        select(func.max(DeviceConfigBackup.version)).where(DeviceConfigBackup.device_id == device_id)
    )
    return int(latest or 0) + 1


def _store_backup(
    db: Session,
    device_id: int,
    config_text: str,
    source: str,
    notes: str | None = None,
    collected_at: str | None = None,
) -> DeviceConfigBackup:
    if db.get(Device, device_id) is None:
        raise NotFoundError("设备不存在")
    content = _normalize(config_text)
    if not content:
        raise ConflictError("配置内容不能为空")
    digest = _config_hash(content)
    latest = db.scalar(
        select(DeviceConfigBackup).where(DeviceConfigBackup.device_id == device_id)
        .order_by(DeviceConfigBackup.version.desc())
    )
    if latest and latest.config_hash == digest:
        raise ConflictError("配置内容未变化，未创建新版本")
    backup = DeviceConfigBackup(
        device_id=device_id,
        version=_next_version(db, device_id),
        config_text=content,
        config_hash=digest,
        collected_at=collected_at or _now_text(),
        source=source,
        notes=notes,
    )
    db.add(backup)
    db.flush()
    return backup


def create_manual_backup(db: Session, device_id: int, config_text: str, notes: str | None = None) -> DeviceConfigBackup:
    return _store_backup(db, device_id, config_text, "manual", notes)


def store_collected_backup(
    db: Session, device_id: int, config_text: str, notes: str | None = None
) -> DeviceConfigBackup:
    return _store_backup(db, device_id, config_text, "ssh", notes, collected_at=_now_text())


def delete_backup(db: Session, backup_id: int) -> None:
    backup = get_backup(db, backup_id)
    db.delete(backup)
    db.flush()


def diff_backups(db: Session, current_id: int, compare_id: int) -> BackupDiffOut:
    current = get_backup(db, current_id)
    compare = get_backup(db, compare_id)
    if current.device_id != compare.device_id:
        raise ConflictError("只能比较同一设备的配置备份")
    left_lines = compare.config_text.splitlines()
    right_lines = current.config_text.splitlines()
    diff_lines = difflib.unified_diff(
        left_lines,
        right_lines,
        fromfile=f"版本 {compare.version}",
        tofile=f"版本 {current.version}",
        lineterm="",
    )
    return BackupDiffOut(
        left_id=compare.id,
        right_id=current.id,
        left_version=compare.version,
        right_version=current.version,
        diff="\n".join(diff_lines),
    )


def latest_backup(db: Session, device_id: int) -> DeviceConfigBackup | None:
    return db.scalar(
        select(DeviceConfigBackup).where(DeviceConfigBackup.device_id == device_id)
        .order_by(DeviceConfigBackup.version.desc())
    )


def backup_counts_by_device(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(DeviceConfigBackup.device_id, func.count()).group_by(DeviceConfigBackup.device_id)
    )
    return {device_id: int(count) for device_id, count in rows}
