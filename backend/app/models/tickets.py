"""IT 工单模型：轻量排期、负责人、并行聚合与复杂度分析结果。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin


class ItTicket(Base, TimestampMixin):
    """IT 工单：计划时段 + 负责人是冲突检测与智能派单的核心字段。"""

    __tablename__ = "it_tickets"
    __table_args__ = (
        Index("ix_it_tickets_code", "code", unique=True),
        Index("ix_it_tickets_status", "status"),
        Index("ix_it_tickets_urgency", "urgency"),
        Index("ix_it_tickets_merge_group", "merge_group"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, comment="工单编号 TK-0001")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    requester: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="报障人")
    urgency: Mapped[str] = mapped_column(
        String(16), nullable=False, default="medium", comment="low/medium/high/critical"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending",
        comment="pending/assigned/in_progress/done/cancelled/suspended",
    )
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="计划开始（naive UTC）")
    end_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="计划结束（naive UTC）")
    assigned_to_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    merge_group: Mapped[str | None] = mapped_column(
        String(32), nullable=True, comment="人工并行聚合组 AGG-YYYYMMDD-xxxx"
    )
    related_ticket_ids: Mapped[str | None] = mapped_column(
        Text, nullable=True, default="[]", comment="关联工单 ID 的 JSON 数组"
    )
    estimated_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    actual_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    complexity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    complexity_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_suggestion: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TicketWecomSync(Base, TimestampMixin):
    """工单到企业微信智能表格的同步映射：保存 record_id 以便增量更新。"""

    __tablename__ = "ticket_wecom_syncs"
    __table_args__ = (Index("ix_ticket_wecom_sync_ticket", "ticket_id", unique=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("it_tickets.id", ondelete="CASCADE"), nullable=False
    )
    record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    synced_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_synced_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class WecomIntegrationSetting(Base, TimestampMixin):
    """企微智能表格集成配置（单例）；Webhook 与 Secret 只存密文。"""

    __tablename__ = "wecom_integration_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sheet_webhook_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    sheet_webhook_nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sheet_webhook_key_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    corp_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    corp_secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    corp_secret_nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    corp_secret_key_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    doc_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sheet_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    text_field: Mapped[str] = mapped_column(String(32), default="f04Gwj", nullable=False)
    urgency_field: Mapped[str] = mapped_column(String(32), default="ftk5Tx", nullable=False)
    status_field: Mapped[str] = mapped_column(String(32), default="ftQMc5", nullable=False)
    start_field: Mapped[str] = mapped_column(String(32), default="ffFwIh", nullable=False)
    end_field: Mapped[str] = mapped_column(String(32), default="fWAhNr", nullable=False)
    assignee_field: Mapped[str] = mapped_column(String(32), default="fn8TJd", nullable=False)
    minutes_field: Mapped[str] = mapped_column(String(32), default="fO2vNx", nullable=False)
    merge_group_field: Mapped[str] = mapped_column(String(32), default="fsMsqP", nullable=False)
    related_field: Mapped[str] = mapped_column(String(32), default="fWKsGz", nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    auto_sync_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    auto_sync_interval_minutes: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    last_auto_sync_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_auto_sync_message: Mapped[str | None] = mapped_column(Text, nullable=True)


__all__ = ["ItTicket", "TicketWecomSync", "WecomIntegrationSetting"]
