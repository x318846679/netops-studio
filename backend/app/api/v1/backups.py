"""设备配置备份 API。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.backups import BackupCollect, BackupCreate, BackupDiffOut, BackupOut
from app.services import backup_service, collector_service, safe_command

router = APIRouter(prefix="/backups", tags=["配置备份"])


@router.get("", response_model=list[BackupOut], summary="配置备份列表")
def list_backups(
    device_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("backup:read")),
) -> list[BackupOut]:
    return backup_service.list_backups(db, device_id=device_id)


@router.post("", response_model=BackupOut, summary="手动录入配置备份")
def create_backup(
    payload: BackupCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("backup:write")),
) -> BackupOut:
    backup = backup_service.create_manual_backup(db, payload.device_id, payload.config_text, payload.notes)
    log_action(
        db, "config_backup.create", user_id=user.id, username=user.username,
        target_type="device_config_backup", target_id=backup.id,
        after={"device_id": backup.device_id, "version": backup.version, "source": backup.source},
    )
    db.commit()
    return backup_service._backup_to_out(db, backup)


@router.post("/collect", response_model=BackupOut, summary="SSH 采集配置备份")
def collect_backup(
    payload: BackupCollect,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("backup:write")),
) -> BackupOut:
    """SSH 采集配置备份。

    **只读约束**：自定义命令必须通过只读白名单校验，只允许 ``display`` /
    ``show`` 开头的查询命令——采集通道不具备改写设备配置的能力。
    """
    if payload.command:
        command = safe_command.ensure_read_only_command(payload.command, allow_empty=False)
    else:
        command = collector_service.default_config_command(db, payload.device_id)
    config_text = collector_service._ssh_execute(
        db, payload.device_id, payload.credential_id, command
    )
    backup = backup_service.store_collected_backup(db, payload.device_id, config_text, payload.notes)
    log_action(
        db, "config_backup.collect", user_id=user.id, username=user.username,
        target_type="device_config_backup", target_id=backup.id,
        after={"device_id": backup.device_id, "version": backup.version, "source": "ssh"},
    )
    db.commit()
    return backup_service._backup_to_out(db, backup)


@router.get("/{backup_id}", response_model=BackupOut, summary="配置备份详情")
def get_backup(
    backup_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("backup:read")),
) -> BackupOut:
    return backup_service._backup_to_out(db, backup_service.get_backup(db, backup_id))


@router.get("/{backup_id}/diff", response_model=BackupDiffOut, summary="配置备份差异")
def diff_backups(
    backup_id: int, compare_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("backup:read")),
) -> BackupDiffOut:
    return backup_service.diff_backups(db, backup_id, compare_id)


@router.delete("/{backup_id}", summary="删除配置备份")
def delete_backup(
    backup_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("backup:write")),
) -> dict[str, str]:
    backup_service.delete_backup(db, backup_id)
    log_action(
        db, "config_backup.delete", user_id=user.id, username=user.username,
        target_type="device_config_backup", target_id=backup_id,
    )
    db.commit()
    return {"message": "配置备份已删除"}
