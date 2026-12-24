"""认证业务逻辑。"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import log_action
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.models.auth import Permission, Role, User
from app.repositories.user import UserRepository
from app.schemas.auth import (
    LoginResponse,
    PermissionOut,
    RoleCreate,
    RoleDetailOut,
    RoleOut,
    RoleUpdate,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.security.jwt import create_access_token
from app.security.passwords import hash_password, verify_password


def to_user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        roles=[
            RoleOut(
                id=role.id, code=role.code, name=role.name,
                description=role.description, is_builtin=role.is_builtin,
            )
            for role in user.roles
        ],
        permissions=sorted(user.permissions),
        last_login_at=user.last_login_at,
    )


def authenticate(
    db: Session, username: str, password: str, client_ip: str | None = None
) -> LoginResponse:
    repo = UserRepository(db)
    user = repo.get_by_username(username)
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        log_action(
            db,
            "auth.login",
            username=username,
            client_ip=client_ip,
            result="failed",
            commit=False,
        )
        db.commit()
        raise UnauthorizedError("用户名或密码错误")

    user.last_login_at = datetime.now(timezone.utc)
    db.flush()
    token, expires_in = create_access_token(user.id)
    log_action(
        db,
        "auth.login",
        user_id=user.id,
        username=user.username,
        target_type="user",
        target_id=user.id,
        client_ip=client_ip,
        commit=False,
    )
    db.commit()
    return LoginResponse(access_token=token, expires_in=expires_in, user=to_user_out(user))


def change_password(db: Session, user: User, old_password: str, new_password: str) -> None:
    if not verify_password(old_password, user.password_hash):
        raise UnauthorizedError("原密码不正确")
    user.password_hash = hash_password(new_password)
    db.flush()
    log_action(
        db,
        "auth.change_password",
        user_id=user.id,
        username=user.username,
        target_type="user",
        target_id=user.id,
        commit=False,
    )
    db.commit()


def _role_out(role: Role) -> RoleOut:
    return RoleOut(
        id=role.id, code=role.code, name=role.name,
        description=role.description, is_builtin=role.is_builtin,
    )


def to_role_detail(role: Role) -> RoleDetailOut:
    base = _role_out(role)
    return RoleDetailOut(
        **base.model_dump(),
        permissions=[
            PermissionOut.model_validate(permission)
            for permission in sorted(role.permissions, key=lambda p: (p.module, p.code))
        ],
    )


def list_users(db: Session) -> list[UserOut]:
    return [to_user_out(user) for user in db.scalars(select(User).order_by(User.id))]


def get_user(db: Session, user_id: int) -> User:
    user = db.scalar(
        select(User)
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise NotFoundError(f"用户不存在：{user_id}")
    return user


def _resolve_roles(db: Session, role_ids: list[int]) -> list[Role]:
    unique_ids = list(dict.fromkeys(role_ids))
    if not unique_ids:
        return []
    roles = list(db.scalars(select(Role).where(Role.id.in_(unique_ids))))
    missing = set(unique_ids) - {role.id for role in roles}
    if missing:
        raise NotFoundError(f"角色不存在：{', '.join(str(value) for value in sorted(missing))}")
    return sorted(roles, key=lambda role: role.id)


def _resolve_permissions(db: Session, permission_ids: list[int]) -> list[Permission]:
    unique_ids = list(dict.fromkeys(permission_ids))
    if not unique_ids:
        return []
    permissions = list(db.scalars(select(Permission).where(Permission.id.in_(unique_ids))))
    missing = set(unique_ids) - {permission.id for permission in permissions}
    if missing:
        raise NotFoundError(
            f"权限不存在：{', '.join(str(value) for value in sorted(missing))}"
        )
    return sorted(permissions, key=lambda permission: (permission.module, permission.code))


def _active_superuser_count(db: Session, exclude_id: int | None = None) -> int:
    query = select(func.count()).select_from(User).where(
        User.is_superuser.is_(True), User.is_active.is_(True)
    )
    if exclude_id is not None:
        query = query.where(User.id != exclude_id)
    return int(db.scalar(query) or 0)


def _guard_superuser_safety(
    db: Session,
    actor: User,
    target: User,
    *,
    next_active: bool,
    next_superuser: bool,
) -> None:
    if (target.is_superuser or next_superuser) and not actor.is_superuser:
        raise ForbiddenError("只有超级管理员可以管理超级管理员账号")
    if (
        target.is_superuser
        and target.is_active
        and (not next_active or not next_superuser)
        and _active_superuser_count(db, exclude_id=target.id) == 0
    ):
        raise ConflictError("不能停用或降级最后一个可用的超级管理员")


def create_user(db: Session, payload: UserCreate, actor: User) -> User:
    username = payload.username.strip()
    if not username:
        raise ConflictError("用户名不能为空")
    if db.scalar(select(User).where(User.username == username)) is not None:
        raise ConflictError(f"用户名已存在：{username}")
    if payload.is_superuser and not actor.is_superuser:
        raise ForbiddenError("只有超级管理员可以创建超级管理员")
    user = User(
        username=username,
        display_name=payload.display_name.strip() or username,
        email=(payload.email or "").strip() or None,
        password_hash=hash_password(payload.password),
        is_active=payload.is_active,
        is_superuser=payload.is_superuser,
        roles=_resolve_roles(db, payload.role_ids),
    )
    db.add(user)
    db.flush()
    return user


def update_user(db: Session, user_id: int, payload: UserUpdate, actor: User) -> User:
    user = get_user(db, user_id)
    next_active = payload.is_active if payload.is_active is not None else user.is_active
    next_superuser = (
        payload.is_superuser if payload.is_superuser is not None else user.is_superuser
    )
    if user.id == actor.id:
        if not next_active:
            raise ConflictError("不能停用当前登录账号")
        if not next_superuser:
            raise ConflictError("不能降级当前登录账号")
    _guard_superuser_safety(
        db, actor, user, next_active=next_active, next_superuser=next_superuser
    )
    if payload.display_name is not None:
        user.display_name = payload.display_name.strip() or user.username
    if "email" in payload.model_fields_set:
        user.email = (payload.email or "").strip() or None
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.is_superuser is not None:
        user.is_superuser = payload.is_superuser
    if payload.role_ids is not None:
        user.roles = _resolve_roles(db, payload.role_ids)
    db.flush()
    return user


def reset_user_password(db: Session, user_id: int, new_password: str, actor: User) -> User:
    user = get_user(db, user_id)
    if user.is_superuser and not actor.is_superuser:
        raise ForbiddenError("只有超级管理员可以重置超级管理员密码")
    user.password_hash = hash_password(new_password)
    db.flush()
    return user


def delete_user(db: Session, user_id: int, actor: User) -> None:
    user = get_user(db, user_id)
    if user.id == actor.id:
        raise ConflictError("不能删除当前登录账号")
    _guard_superuser_safety(db, actor, user, next_active=False, next_superuser=False)
    db.delete(user)
    db.flush()


def list_roles(db: Session) -> list[RoleDetailOut]:
    roles = list(db.scalars(select(Role).order_by(Role.is_builtin.desc(), Role.id)))
    return [to_role_detail(role) for role in roles]


def get_role(db: Session, role_id: int) -> Role:
    role = db.get(Role, role_id)
    if role is None:
        raise NotFoundError(f"角色不存在：{role_id}")
    return role


def create_role(db: Session, payload: RoleCreate) -> Role:
    code = payload.code.strip().lower()
    if not code:
        raise ConflictError("角色编码不能为空")
    if db.scalar(select(Role).where(Role.code == code)) is not None:
        raise ConflictError(f"角色编码已存在：{code}")
    role = Role(
        code=code,
        name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
        is_builtin=False,
        permissions=_resolve_permissions(db, payload.permission_ids),
    )
    db.add(role)
    db.flush()
    return role


def update_role(db: Session, role_id: int, payload: RoleUpdate) -> Role:
    role = get_role(db, role_id)
    if role.is_builtin:
        raise ForbiddenError("内置角色不允许修改")
    if payload.name is not None:
        role.name = payload.name.strip()
    if "description" in payload.model_fields_set:
        role.description = (payload.description or "").strip() or None
    if payload.permission_ids is not None:
        role.permissions = _resolve_permissions(db, payload.permission_ids)
    db.flush()
    return role


def delete_role(db: Session, role_id: int) -> None:
    role = get_role(db, role_id)
    if role.is_builtin:
        raise ForbiddenError("内置角色不允许删除")
    if role.users:
        raise ConflictError(f"角色仍分配给 {len(role.users)} 个用户，不能删除")
    db.delete(role)
    db.flush()


def list_permissions(db: Session) -> list[PermissionOut]:
    permissions = db.scalars(select(Permission).order_by(Permission.module, Permission.code))
    return [PermissionOut.model_validate(permission) for permission in permissions]


def ensure_bootstrap_admin(db: Session) -> None:
    """首次启动时创建内置角色、权限与管理员账号（可用环境变量覆盖）。"""
    from app.models.auth import Permission, Role

    repo = UserRepository(db)
    admin_username = os.environ.get("NETOPS_ADMIN_USER", "admin")
    admin_password = os.environ.get("NETOPS_ADMIN_PASSWORD", "Admin@12345")

    role_specs = {
        "system_admin": ("系统管理员", ["*"]),
        "network_admin": ("网络管理员", ["device:*", "topology:*", "ipam:*", "link:*", "rack:*", "remote:*", "backup:*", "collect:*", "ai:*", "task:*", "inventory:*", "ticket:*", "printer:*"]),
        "network_operator": ("网络运维人员", ["device:read", "topology:read", "topology:analyze", "topology:ai", "topology:export", "link:read", "remote:*", "backup:*", "collect:*", "ai:read", "task:*", "inventory:*", "ticket:*", "printer:read", "printer:write"]),
        # 注意：require_permission 仅支持精确码与「模块:*」，不支持「*:read」通配，
        # 故只读角色必须逐模块显式登记读权限。
        "read_only": ("只读用户", ["*:read", "device:read", "topology:read", "topology:export", "ipam:read", "link:read", "backup:read", "collect:read", "ai:read", "task:read", "inventory:read", "ticket:read", "printer:read"]),
    }
    roles: dict[str, Role] = {}
    for code, (name, perms) in role_specs.items():
        role = repo.get_role_by_code(code)
        if role is None:
            role = Role(code=code, name=name, is_builtin=True)
            db.add(role)
            db.flush()
        for pcode in perms:
            perm = repo.get_permission_by_code(pcode)
            if perm is None:
                perm = Permission(
                    code=pcode,
                    name=pcode,
                    module=pcode.split(":", 1)[0],
                )
                db.add(perm)
                db.flush()
            if perm not in role.permissions:
                role.permissions.append(perm)
        roles[code] = role

    if repo.get_by_username(admin_username) is not None:
        db.commit()
        return

    admin = User(
        username=admin_username,
        display_name="系统管理员",
        password_hash=hash_password(admin_password),
        is_active=True,
        is_superuser=True,
        roles=[roles["system_admin"]],
    )
    db.add(admin)
    db.flush()
    log_action(
        db,
        "system.bootstrap",
        user_id=admin.id,
        username=admin_username,
        target_type="user",
        target_id=admin.id,
        commit=False,
    )
    db.commit()
