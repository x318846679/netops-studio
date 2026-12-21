"""API 依赖注入：数据库会话、当前用户、权限校验。"""
from __future__ import annotations

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ForbiddenError, UnauthorizedError
from app.models.auth import User
from app.repositories.user import UserRepository
from app.security.jwt import decode_access_token


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise UnauthorizedError()
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    user = UserRepository(db).get_by_id(int(payload["sub"]))
    if user is None or not user.is_active:
        raise UnauthorizedError("账号已停用或不存在")
    return user


def require_permission(code: str):
    """生成权限校验依赖。支持 `*` 通配符与 `module:*` 形式。"""

    def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.is_superuser or "*" in current_user.permissions:
            return current_user
        perms = current_user.permissions
        module = code.split(":", 1)[0]
        if code in perms or f"{module}:*" in perms:
            return current_user
        raise ForbiddenError(f"缺少权限：{code}")

    return _checker


__all__ = ["get_current_user", "require_permission", "get_db"]
