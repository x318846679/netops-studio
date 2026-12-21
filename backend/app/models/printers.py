"""打印机管理：资产台账、状态、告警、耗材、驱动与测试打印记录。"""
from __future__ import annotations

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Printer(Base, TimestampMixin):
    """一台网络打印机（跨品牌，统一通过 SNMP + 端口探测纳管）。"""

    __tablename__ = "printers"
    __table_args__ = (
        UniqueConstraint("code", name="uq_printers_code"),
        Index("ix_printers_status", "status"),
        Index("ix_printers_ip", "ip"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="资产编号/一机一码")
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    brand: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ip: Mapped[str] = mapped_column(String(64), nullable=False)
    mac: Mapped[str | None] = mapped_column(String(32), nullable=True)
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )
    location: Mapped[str | None] = mapped_column(String(256), nullable=True, comment="楼层/工位")
    admin_url: Mapped[str | None] = mapped_column(String(256), nullable=True, comment="内置管理后台")
    admin_password: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # PJL 作业密码（加密存储）：部分打印机清队列需在 PJL 指令中携带作业密码。
    # 数据库仅保存密文/nonce/密钥来源，明文不入库、不回传前端。
    pjl_password_cipher: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pjl_password_nonce: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pjl_password_key_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    snmp_community: Mapped[str] = mapped_column(String(64), default="public", nullable=False)
    snmp_timeout: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    print_port: Mapped[int] = mapped_column(Integer, default=9100, nullable=False)
    # 可选覆盖：按型号适配不同厂商私有 OID
    oid_overrides: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    toner_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    drum_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_pages: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_seen_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    driver_id: Mapped[int | None] = mapped_column(
        ForeignKey("printer_drivers.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    @property
    def has_pjl_password(self) -> bool:
        """是否已配置 PJL 作业密码（只暴露标志，不暴露密文）。"""
        return bool(self.pjl_password_cipher)


class PrinterDriver(Base, TimestampMixin):
    """按品牌/型号绑定的驱动包（管理员上传，员工自助下载）。"""

    __tablename__ = "printer_drivers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    brand: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    os_type: Mapped[str] = mapped_column(String(32), default="windows", nullable=False)
    version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_name: Mapped[str] = mapped_column(String(256), nullable=False, comment="下载显示名")
    file_path: Mapped[str] = mapped_column(String(256), nullable=False, comment="存储文件名")
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PrinterConsumable(Base, TimestampMixin):
    """打印机绑定的耗材型号（碳粉/硒鼓/搓纸轮/定影组件等）。"""

    __tablename__ = "printer_consumables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    printer_id: Mapped[int] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="toner", nullable=False)
    model_no: Mapped[str | None] = mapped_column(String(128), nullable=True)
    capacity_pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    life_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PrinterConsumableChange(Base, TimestampMixin):
    """耗材更换登记：结合印量核算单页成本与实际耐用度。"""

    __tablename__ = "printer_consumable_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    printer_id: Mapped[int] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    consumable_id: Mapped[int | None] = mapped_column(
        ForeignKey("printer_consumables.id", ondelete="SET NULL"), nullable=True
    )
    consumable_name: Mapped[str] = mapped_column(String(128), nullable=False)
    pages_at_change: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    changed_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operator: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PrinterAlert(Base, TimestampMixin):
    """故障告警记录：按 (printer_id, alert_key) 去重，避免重复刷屏。"""

    __tablename__ = "printer_alerts"
    __table_args__ = (
        UniqueConstraint("printer_id", "alert_key", name="uq_printer_alert_key"),
        Index("ix_printer_alert_resolved", "resolved_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    printer_id: Mapped[int] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alert_key: Mapped[str] = mapped_column(String(128), nullable=False)
    level: Mapped[str] = mapped_column(String(16), default="warning", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    confirmations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pending_since: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pushed_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PrinterStatusEvent(Base, TimestampMixin):
    """打印机状态变化事件：故障时间线、MTTR 与可用率的原始依据。"""

    __tablename__ = "printer_status_events"
    __table_args__ = (
        Index("ix_printer_status_event_time", "printer_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    printer_id: Mapped[int] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_pages: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="poll", nullable=False)
    occurred_at: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class PrinterInspection(Base, TimestampMixin):
    """自动巡检报告：一轮巡检的异常汇总与逐台明细。"""

    __tablename__ = "printer_inspections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16), default="scheduler", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    online: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    printing: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    offline: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unknown: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    low_toner: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fault_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    open_alerts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[str] = mapped_column(String(64), nullable=False)
    finished_at: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class PrinterTestPrint(Base, TimestampMixin):
    """测试打印闭环记录：发送测试页 + 追踪状态/页数验证。"""

    __tablename__ = "printer_test_prints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    printer_id: Mapped[int] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    pages_before: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pages_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status_after: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operator_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PrinterAlertSetting(Base, TimestampMixin):
    """打印机告警推送设置（单例，id=1）。"""

    __tablename__ = "printer_alert_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    webhook_type: Mapped[str] = mapped_column(String(16), default="wecom", nullable=False)
    webhook_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    dedup_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    timeout_seconds: Mapped[float] = mapped_column(Float, default=5.0, nullable=False)
    require_confirmations: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
