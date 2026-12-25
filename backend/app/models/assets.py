"""资产与机房域模型：sites / rooms / racks / rack_units / rack_installations /
power_units / power_connections / icon_registry / device_models / devices /
device_interfaces / device_credentials / device_sessions。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class Site(Base, TimestampMixin):
    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    code: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class Room(Base, TimestampMixin):
    __tablename__ = "rooms"
    __table_args__ = (UniqueConstraint("site_id", "name", name="uq_room_site_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


# 内置图标分类：前端筛选、图标提取脚本与分类表共享此口径
BUILTIN_ICON_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("switch", "交换机"),
    ("router", "路由器"),
    ("firewall", "防火墙"),
    ("server", "服务器"),
    ("terminal", "终端"),
    ("wireless", "无线"),
    ("security", "安全"),
    ("access", "接入"),
    ("infrastructure", "云/公网"),
    ("other", "自定义"),
)


class IconCategory(Base, TimestampMixin):
    """图标分类定义：内置分类固定保留，用户可新增自定义分类。"""

    __tablename__ = "icon_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class IconRegistry(Base, TimestampMixin):
    __tablename__ = "icon_registry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    icon_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    name_zh: Mapped[str | None] = mapped_column(String(128), nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="other", index=True)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    default_width: Mapped[int] = mapped_column(Integer, default=48, nullable=False)
    default_height: Mapped[int] = mapped_column(Integer, default=48, nullable=False)
    device_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="builtin", nullable=False)


class DeviceModel(Base, TimestampMixin):
    __tablename__ = "device_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendor: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    device_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    cli_type: Mapped[str] = mapped_column(String(64), default="generic", nullable=False)
    default_icon_id: Mapped[int | None] = mapped_column(
        ForeignKey("icon_registry.id", ondelete="SET NULL"), nullable=True
    )
    __table_args__ = (UniqueConstraint("vendor", "model", name="uq_vendor_model"),)


class Device(Base, TimestampMixin):
    __tablename__ = "devices"
    __table_args__ = (
        Index("ix_device_site_status", "site_id", "status"),
        Index("ix_device_mgmt_ip", "management_ip"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    asset_no: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    model_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_models.id", ondelete="SET NULL"), nullable=True
    )
    icon_id: Mapped[int | None] = mapped_column(
        ForeignKey("icon_registry.id", ondelete="SET NULL"), nullable=True
    )
    vendor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    management_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Web 管理地址（如 https://192.168.1.1），为空时前端按管理 IP 推导
    management_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: RDP 管理端口（默认 3389）与可选登录用户名
    rdp_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rdp_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mac_address: Mapped[str | None] = mapped_column(String(32), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    software_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="RESTRICT"), nullable=True)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True)
    rack_id: Mapped[int | None] = mapped_column(ForeignKey("racks.id", ondelete="SET NULL"), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    purchase_date: Mapped[str | None] = mapped_column(Date, nullable=True)
    warranty_date: Mapped[str | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    interfaces: Mapped[list["DeviceInterface"]] = relationship(
        back_populates="device", cascade="all, delete-orphan", lazy="selectin"
    )


class DeviceInterface(Base, TimestampMixin):
    """设备物理/逻辑接口。

    数据来源有两种：
    - ``source='manual'``：人工在台账中登记或维护；
    - ``source='config'``：由采集到的设备配置文本解析生成（见 interface_service）。

    ``manual_fields`` 记录被人工显式改过的字段（JSON 数组），配置同步时跳过这些字段，
    保证「以配置为准」与「人工设置优先」两种诉求共存。
    """

    __tablename__ = "device_interfaces"
    __table_args__ = (
        UniqueConstraint("device_id", "name", name="uq_device_if_name"),
        Index("ix_device_if_device_status", "device_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    interface_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    speed: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mac_address: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vlan_id: Mapped[int | None] = mapped_column(ForeignKey("vlans.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duplex: Mapped[str | None] = mapped_column(String(32), nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    admin_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    if_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    last_synced_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manual_fields: Mapped[str | None] = mapped_column(Text, nullable=True)

    device: Mapped[Device] = relationship(back_populates="interfaces")


class DeviceCredential(Base, TimestampMixin):
    __tablename__ = "device_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    auth_type: Mapped[str] = mapped_column(String(16), default="password", nullable=False)
    # 远程连接协议：ssh（默认，兼容既有凭据）/ telnet
    protocol: Mapped[str] = mapped_column(String(16), default="ssh", nullable=False)
    secret_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    secret_nonce: Mapped[str] = mapped_column(String(64), nullable=False)
    key_source: Mapped[str] = mapped_column(String(32), default="dpapi", nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=22, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)


class DeviceSession(Base, TimestampMixin):
    __tablename__ = "device_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    protocol: Mapped[str] = mapped_column(String(16), default="ssh", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="connecting", nullable=False)
    remote_addr: Mapped[str | None] = mapped_column(String(128), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Rack(Base, TimestampMixin):
    __tablename__ = "racks"
    __table_args__ = (UniqueConstraint("room_id", "name", name="uq_rack_room_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_id: Mapped[int] = mapped_column(
        ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    total_u: Mapped[int] = mapped_column(Integer, default=42, nullable=False)
    width_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    depth_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class RackUnit(Base, TimestampMixin):
    __tablename__ = "rack_units"
    __table_args__ = (UniqueConstraint("rack_id", "position", name="uq_rack_unit_position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rack_id: Mapped[int] = mapped_column(
        ForeignKey("racks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    front_occupied: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rear_occupied: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class RackInstallation(Base, TimestampMixin):
    __tablename__ = "rack_installations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    rack_id: Mapped[int] = mapped_column(
        ForeignKey("racks.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    start_u: Mapped[int] = mapped_column(Integer, nullable=False)
    height_u: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    face: Mapped[str] = mapped_column(String(16), default="front", nullable=False)
    power_feed: Mapped[str | None] = mapped_column(String(16), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PowerUnit(Base, TimestampMixin):
    __tablename__ = "power_units"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rack_id: Mapped[int] = mapped_column(
        ForeignKey("racks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    feed: Mapped[str] = mapped_column(String(8), default="A", nullable=False)
    position_u: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rated_watts: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PowerConnection(Base, TimestampMixin):
    __tablename__ = "power_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    power_unit_id: Mapped[int] = mapped_column(
        ForeignKey("power_units.id", ondelete="CASCADE"), nullable=False
    )
    port_no: Mapped[str | None] = mapped_column(String(32), nullable=True)
    feed: Mapped[str] = mapped_column(String(8), default="A", nullable=False)


__all__ = [
    "Site", "Room", "Rack", "RackUnit", "RackInstallation", "PowerUnit", "PowerConnection",
    "IconCategory", "IconRegistry", "DeviceModel", "Device", "DeviceInterface", "DeviceCredential",
    "DeviceSession",
]
