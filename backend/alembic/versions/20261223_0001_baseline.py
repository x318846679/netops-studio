"""基线迁移：建立完整 schema，并兼容已有 SQLite 库就地补列。

新部署：Base.metadata.create_all 一次性建立全部表。
旧部署：create_all 只补齐缺失表，随后按 REQUIRED_COLUMNS 补齐新增列，
        不重建表、不丢数据。
"""
from __future__ import annotations

from contextlib import nullcontext

from alembic import op

from app import models  # noqa: F401  注册全部模型
from app.core.database import Base, REQUIRED_COLUMNS

revision = "20261223_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    # 旧库可能已有主体表但缺少后期新增列；与启动补列逻辑共用同一份清单。
    with (nullcontext(bind) if bind.in_transaction() else bind.begin()) as conn:
        for table, columns in REQUIRED_COLUMNS.items():
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if not existing:
                continue
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def downgrade() -> None:
    # 基线迁移不可逆：回滚会删除所有业务数据，显式禁止。
    raise RuntimeError("基线迁移不可降级，请通过数据库备份恢复")
