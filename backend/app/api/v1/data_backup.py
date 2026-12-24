"""数据备份 API：共享目录配置、立即备份、备份列表与安全还原。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.backups import (
    BackupRecordOut, BackupRunOut, BackupRunRequest, RestoreOut, RestoreRequest,
    SiteBackupConfigOut, SiteBackupConfigUpdate,
)
from app.services import data_backup_service, data_integrity_service

router = APIRouter(prefix="/data-backup", tags=["数据备份"])


class IntegrityRepairIn(BaseModel):
    """外键修复请求：apply=False 时仅预演，不修改数据。"""

    apply: bool = False


@router.get("/integrity", summary="数据完整性体检（外键一致性检查）")
def check_integrity(
    _user: User = Depends(require_permission("backup:read")),
) -> dict[str, object]:
    return data_integrity_service.check_integrity()


@router.post("/integrity/repair", summary="修复外键不一致（默认预演）")
def repair_integrity(
    payload: IntegrityRepairIn,
    user: User = Depends(require_permission("backup:write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    result = data_integrity_service.repair_integrity(dry_run=not payload.apply)
    log_action(
        db, "system.data_backup.integrity.repair",
        user_id=user.id, username=user.username,
        target_type="database", target_id=None,
        after={
            "applied": payload.apply,
            "repaired": result.get("repaired"),
            "planned": result.get("planned"),
            "remaining": result.get("remaining"),
            "safety_backup_path": result.get("safety_backup_path"),
        },
    )
    db.commit()
    return result


@router.get("/configs", response_model=list[SiteBackupConfigOut], summary="站点备份配置列表")
def list_configs(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("backup:read")),
) -> list[SiteBackupConfigOut]:
    return data_backup_service.list_configs(db)


@router.get("/configs/{site_id}", response_model=SiteBackupConfigOut, summary="站点备份配置详情")
def get_config(
    site_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("backup:read")),
) -> SiteBackupConfigOut:
    return data_backup_service.get_config_out(db, site_id)


@router.put("/configs/{site_id}", response_model=SiteBackupConfigOut, summary="设置站点共享目录备份")
def update_config(
    site_id: int,
    payload: SiteBackupConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("backup:write")),
) -> SiteBackupConfigOut:
    result = data_backup_service.upsert_config(db, site_id, payload)
    log_action(
        db, "system.data_backup.config.update", user_id=user.id, username=user.username,
        target_type="site", target_id=site_id,
        after={
            "enabled": result.enabled, "scope": result.scope,
            "share_path": result.share_path, "username": result.username,
            "interval_hours": result.interval_hours, "has_secret": result.has_secret,
        },
    )
    db.commit()
    return result


@router.get("/records", response_model=list[BackupRecordOut], summary="数据库备份记录")
def list_records(
    site_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("backup:read")),
) -> list[BackupRecordOut]:
    return data_backup_service.list_records(db, site_id=site_id)


@router.post("/sites/{site_id}/backup", response_model=BackupRunOut, summary="立即备份至站点共享目录")
def backup_now(
    site_id: int,
    payload: BackupRunRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("backup:write")),
) -> BackupRunOut:
    scope = payload.scope if payload else None
    result = data_backup_service.backup_site(db, site_id, trigger="manual", scope=scope)
    log_action(
        db, "system.data_backup.run", user_id=user.id, username=user.username,
        target_type="site", target_id=site_id,
        after={
            "file_name": result.file_name, "size_bytes": result.size_bytes,
            "scope": result.scope,
        },
    )
    db.commit()
    return result


@router.post("/restore", response_model=RestoreOut, summary="从备份还原数据")
def restore(
    payload: RestoreRequest,
    user: User = Depends(require_permission("system:admin")),
) -> RestoreOut:
    return data_backup_service.restore_record(
        payload.record_id,
        confirm=payload.confirm,
        user_id=user.id,
        username=user.username,
    )
