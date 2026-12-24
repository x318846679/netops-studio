"""新增拓扑 AI 助手会话表：多轮对话上下文持久化。

基线迁移已通过 create_all 建立全部业务表；本版本只补齐其后新增的
topology_ai_sessions / topology_ai_messages 两张表，幂等且不改动既有数据。
"""
from __future__ import annotations

from alembic import op

from app import models  # noqa: F401 注册全部模型
from app.core.database import Base

revision = "20261224_0002"
down_revision = "20261223_0001"
branch_labels = None
depends_on = None

_TARGET_TABLES = ("topology_ai_sessions", "topology_ai_messages")


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, tables=[
        Base.metadata.tables[name] for name in _TARGET_TABLES if name in Base.metadata.tables
    ])


def downgrade() -> None:
    bind = op.get_bind()
    for name in reversed(_TARGET_TABLES):
        Base.metadata.tables[name].drop(bind=bind, checkfirst=True)
