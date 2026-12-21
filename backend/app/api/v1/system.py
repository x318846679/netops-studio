"""系统管理 API：概览 / 用户 / 角色权限 / 审计 / 数据库维护。"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.core.config import settings
from app.models.auth import Permission, Role, User
from app.models.network import AuditLog
from app.schemas.auth import (
    PasswordResetRequest,
    PermissionOut,
    RoleCreate,
    RoleDetailOut,
    RoleUpdate,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.services import auth_service

router = APIRouter(prefix="/system", tags=["系统管理"])


def _user_snapshot(user: User) -> dict[str, object]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
        "role_codes": sorted(user.role_codes),
    }


@router.get("/health", summary="健康检查")
def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app.name, "version": settings.app.version}


@router.get("/overview", summary="系统概览")
def overview(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:read")),
) -> dict[str, object]:
    db_path = Path(settings.database.resolved_path)
    try:
        db_size = db_path.stat().st_size
    except OSError:
        db_size = 0
    return {
        "app": settings.app.name,
        "version": settings.app.version,
        "users_total": db.scalar(select(func.count()).select_from(User)) or 0,
        "users_active": db.scalar(
            select(func.count()).select_from(User).where(User.is_active.is_(True))
        ) or 0,
        "superusers_total": db.scalar(
            select(func.count()).select_from(User).where(User.is_superuser.is_(True))
        ) or 0,
        "roles_total": db.scalar(select(func.count()).select_from(Role)) or 0,
        "permissions_total": db.scalar(select(func.count()).select_from(Permission)) or 0,
        "audit_total": db.scalar(select(func.count()).select_from(AuditLog)) or 0,
        "db_path": str(db_path),
        "db_size": db_size,
    }


@router.get("/users", response_model=list[UserOut], summary="用户列表")
def list_users(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:read")),
) -> list[UserOut]:
    return auth_service.list_users(db)


@router.post("/users", response_model=UserOut, summary="新建用户")
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> UserOut:
    created = auth_service.create_user(db, payload, user)
    log_action(
        db, "system.user.create", user_id=user.id, username=user.username,
        target_type="user", target_id=created.id,
        after=_user_snapshot(created), commit=False,
    )
    db.commit()
    return auth_service.to_user_out(created)


@router.put("/users/{user_id}", response_model=UserOut, summary="编辑用户")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> UserOut:
    target = auth_service.get_user(db, user_id)
    before = _user_snapshot(target)
    updated = auth_service.update_user(db, user_id, payload, user)
    log_action(
        db, "system.user.update", user_id=user.id, username=user.username,
        target_type="user", target_id=updated.id,
        before=before, after=_user_snapshot(updated), commit=False,
    )
    db.commit()
    return auth_service.to_user_out(updated)


@router.post("/users/{user_id}/reset-password", summary="重置用户密码")
def reset_user_password(
    user_id: int,
    payload: PasswordResetRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> dict[str, str]:
    target = auth_service.get_user(db, user_id)
    auth_service.reset_user_password(db, user_id, payload.new_password, user)
    log_action(
        db, "system.user.reset_password", user_id=user.id, username=user.username,
        target_type="user", target_id=user_id,
        after={"username": target.username}, commit=False,
    )
    db.commit()
    return {"message": "密码已重置"}


@router.delete("/users/{user_id}", summary="删除用户")
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> dict[str, str]:
    target = auth_service.get_user(db, user_id)
    before = _user_snapshot(target)
    auth_service.delete_user(db, user_id, user)
    log_action(
        db, "system.user.delete", user_id=user.id, username=user.username,
        target_type="user", target_id=user_id, before=before, commit=False,
    )
    db.commit()
    return {"message": "用户已删除"}


@router.get("/roles", response_model=list[RoleDetailOut], summary="角色与权限列表")
def list_roles(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:read")),
) -> list[RoleDetailOut]:
    return auth_service.list_roles(db)


@router.post("/roles", response_model=RoleDetailOut, summary="新建角色")
def create_role(
    payload: RoleCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> RoleDetailOut:
    role = auth_service.create_role(db, payload)
    log_action(
        db, "system.role.create", user_id=user.id, username=user.username,
        target_type="role", target_id=role.id,
        after={"code": role.code, "name": role.name,
               "permission_ids": [permission.id for permission in role.permissions]},
        commit=False,
    )
    db.commit()
    return auth_service.to_role_detail(role)


@router.put("/roles/{role_id}", response_model=RoleDetailOut, summary="编辑角色权限")
def update_role(
    role_id: int,
    payload: RoleUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> RoleDetailOut:
    before = auth_service.to_role_detail(auth_service.get_role(db, role_id)).model_dump()
    role = auth_service.update_role(db, role_id, payload)
    log_action(
        db, "system.role.update", user_id=user.id, username=user.username,
        target_type="role", target_id=role.id, before=before,
        after={"code": role.code, "name": role.name,
               "permission_ids": [permission.id for permission in role.permissions]},
        commit=False,
    )
    db.commit()
    return auth_service.to_role_detail(role)


@router.delete("/roles/{role_id}", summary="删除角色")
def delete_role(
    role_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> dict[str, str]:
    role = auth_service.get_role(db, role_id)
    before = {"code": role.code, "name": role.name}
    auth_service.delete_role(db, role_id)
    log_action(
        db, "system.role.delete", user_id=user.id, username=user.username,
        target_type="role", target_id=role_id, before=before, commit=False,
    )
    db.commit()
    return {"message": "角色已删除"}


@router.get("/permissions", response_model=list[PermissionOut], summary="权限列表")
def list_permissions(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:read")),
) -> list[PermissionOut]:
    return auth_service.list_permissions(db)


@router.get("/audit-logs", summary="审计日志")
def audit_logs(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    keyword: str | None = Query(default=None, max_length=128),
    username: str | None = Query(default=None, max_length=64),
    action: str | None = Query(default=None, max_length=128),
    result: str | None = Query(default=None, max_length=16),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:read")),
) -> dict[str, object]:
    conditions = []
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        conditions.append(or_(
            AuditLog.action.like(like), AuditLog.username.like(like),
            AuditLog.target_type.like(like), AuditLog.target_id.like(like),
            AuditLog.client_ip.like(like), AuditLog.before_value.like(like),
            AuditLog.after_value.like(like),
        ))
    if username and username.strip():
        conditions.append(AuditLog.username.like(f"%{username.strip()}%"))
    if action and action.strip():
        conditions.append(AuditLog.action.like(f"%{action.strip()}%"))
    if result and result.strip():
        conditions.append(AuditLog.result == result.strip())

    total = db.scalar(
        select(func.count()).select_from(AuditLog).where(*conditions)
    ) or 0
    rows = list(db.scalars(
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.id.desc())
        .offset(offset)
        .limit(limit)
    ))
    return {
        "total": int(total),
        "items": [
            {
                "id": row.id,
                "username": row.username,
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "result": row.result,
                "client_ip": row.client_ip,
                "created_at": row.created_at,
            }
            for row in rows
        ],
    }


@router.get("/db/integrity-check", summary="数据库完整性检查")
def integrity_check(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:read")),
) -> dict[str, str]:
    result = db.execute(text("PRAGMA integrity_check")).scalar_one()
    return {"result": result}


class BackupResponse(BaseModel):
    path: str
    size: int


@router.post("/db/backup", response_model=BackupResponse, summary="数据库备份（SQLite backup API）")
def backup_db(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> BackupResponse:
    import sqlite3
    from datetime import datetime

    src = settings.database.resolved_path
    backup_dir = settings.database.resolved_path.parent.parent / "data" / "backups"
    if not backup_dir.exists():
        backup_dir = settings.database.resolved_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"netops_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"

    source_conn = sqlite3.connect(str(src))
    target_conn = sqlite3.connect(str(target))
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()
    size = target.stat().st_size
    log_action(
        db, "system.db.backup", user_id=user.id, username=user.username,
        target_type="database", target_id=target.name,
        after={"path": str(target), "size": size}, commit=False,
    )
    db.commit()
    return BackupResponse(path=str(target), size=size)
