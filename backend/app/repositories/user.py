"""用户与权限数据访问。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.auth import Permission, Role, User


class UserRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, user_id: int) -> User | None:
        return self.db.scalar(
            select(User)
            .options(selectinload(User.roles).selectinload(Role.permissions))
            .where(User.id == user_id)
        )

    def get_by_username(self, username: str) -> User | None:
        return self.db.scalar(
            select(User)
            .options(selectinload(User.roles).selectinload(Role.permissions))
            .where(User.username == username)
        )

    def list_users(self) -> list[User]:
        return list(
            self.db.scalars(
                select(User).options(selectinload(User.roles).selectinload(Role.permissions))
            )
        )

    def get_role_by_code(self, code: str) -> Role | None:
        return self.db.scalar(
            select(Role).options(selectinload(Role.permissions)).where(Role.code == code)
        )

    def get_permission_by_code(self, code: str) -> Permission | None:
        return self.db.scalar(select(Permission).where(Permission.code == code))
