"""新增图标分类定义表 icon_categories，支持用户自定义分类。

预置内置分类，并把 icon_registry 中已存在的未知分类补登记，避免历史数据丢失。
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

from app import models  # noqa: F401 注册全部模型
from app.core.database import Base
from app.models.assets import BUILTIN_ICON_CATEGORIES

revision = "20261225_0003"
down_revision = "20261224_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, tables=[Base.metadata.tables["icon_categories"]])
    for order, (code, name) in enumerate(BUILTIN_ICON_CATEGORIES):
        bind.execute(text(
            "INSERT OR IGNORE INTO icon_categories (code, name, builtin, sort_order, created_at, updated_at) "
            "VALUES (:code, :name, 1, :order, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ), {"code": code, "name": name, "order": order})
    # 历史遗留的自定义分类（不在内置清单中）补登记
    bind.execute(text(
        "INSERT OR IGNORE INTO icon_categories (code, name, builtin, sort_order, created_at, updated_at) "
        "SELECT DISTINCT category, category, 0, 100, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
        "FROM icon_registry"
    ))


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.tables["icon_categories"].drop(bind=bind, checkfirst=True)
