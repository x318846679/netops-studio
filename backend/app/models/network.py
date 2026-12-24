"""IPAM / 链路 / 拓扑 / 配置备份 / 审计模型。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin


class Vrf(Base, TimestampMixin):
    __tablename__ = "vrfs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    rd: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)


class Vlan(Base, TimestampMixin):
    __tablename__ = "vlans"
    __table_args__ = (UniqueConstraint("site_id", "vlan_id", name="uq_vlan_site_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    vlan_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)


class IpPrefix(Base, TimestampMixin):
    __tablename__ = "ip_prefixes"
    __table_args__ = (
        UniqueConstraint("site_id", "cidr", "vrf_id", name="uq_prefix_site_cidr_vrf"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    cidr: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    gateway: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vlan_id: Mapped[int | None] = mapped_column(ForeignKey("vlans.id", ondelete="SET NULL"), nullable=True)
    vrf_id: Mapped[int | None] = mapped_column(ForeignKey("vrfs.id", ondelete="SET NULL"), nullable=True)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)


class IpAddress(Base, TimestampMixin):
    __tablename__ = "ip_addresses"
    __table_args__ = (
        UniqueConstraint("prefix_id", "address", name="uq_ip_prefix_address"),
        Index("ix_ip_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prefix_id: Mapped[int | None] = mapped_column(
        ForeignKey("ip_prefixes.id", ondelete="CASCADE"), nullable=True
    )
    address: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="available", nullable=False)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    interface_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_interfaces.id", ondelete="SET NULL"), nullable=True
    )
    vlan_id: Mapped[int | None] = mapped_column(ForeignKey("vlans.id", ondelete="SET NULL"), nullable=True)
    vrf_id: Mapped[int | None] = mapped_column(ForeignKey("vrfs.id", ondelete="SET NULL"), nullable=True)
    purpose: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    conflict_with: Mapped[int | None] = mapped_column("conflict_with", Integer, nullable=True)
    # ARP 探测得到的在线状态：online / offline / unknown（未探测）
    online_status: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False, index=True)
    # 最近一次探测到该地址的时刻
    last_probe_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 最近一次探测到的 MAC 地址（ARP 表视角）
    last_probe_mac: Mapped[str | None] = mapped_column(String(32), nullable=True)


class ArpProbeConfig(Base, TimestampMixin):
    """ARP 在线探测配置：指定单台设备或全量设备，按什么周期定时探测。"""

    __tablename__ = "arp_probe_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    #: 探测范围：device=指定设备，all=全部设备
    scope: Mapped[str] = mapped_column(String(16), default="device", nullable=False, index=True)
    #: 指定设备模式下的探测设备；全量设备模式下为空
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=True, index=True
    )
    #: 登录该设备使用的凭据
    credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_credentials.id", ondelete="SET NULL"), nullable=True
    )
    #: ARP 查询命令（只读白名单校验，display / show 开头）
    command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    #: 探测周期（分钟）；定时调度按此间隔触发
    interval_minutes: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    #: 是否启用定时调度
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    #: 仅探测这些站点下的 IP（为空表示全量）
    site_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 最近一次执行结果
    last_run_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_online_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_total_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ArpProbeRecord(Base, TimestampMixin):
    """一次 ARP 探测的明细：每个被观测到的 IP 一条。"""

    __tablename__ = "arp_probe_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    config_id: Mapped[int | None] = mapped_column(
        ForeignKey("arp_probe_configs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: 采集源设备 ID 列表（JSON 数组）；device_id 保留首个来源以兼容旧逻辑
    source_device_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    mac_address: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: online / offline
    online_status: Mapped[str] = mapped_column(String(16), default="online", nullable=False)
    #: 命中的 IP 台账记录（没有对应台账时为空）
    ip_address_id: Mapped[int | None] = mapped_column(
        ForeignKey("ip_addresses.id", ondelete="SET NULL"), nullable=True
    )
    probed_at: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_line: Mapped[str | None] = mapped_column(Text, nullable=True)


class Link(Base, TimestampMixin):
    __tablename__ = "links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    link_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    bandwidth: Mapped[str | None] = mapped_column(String(64), nullable=True)
    media: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(128), nullable=True)
    vlan_id: Mapped[int | None] = mapped_column(ForeignKey("vlans.id", ondelete="SET NULL"), nullable=True)
    vrf_id: Mapped[int | None] = mapped_column(ForeignKey("vrfs.id", ondelete="SET NULL"), nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    redundant_link_id: Mapped[int | None] = mapped_column(
        ForeignKey("links.id", ondelete="SET NULL"), nullable=True
    )


class LinkEndpoint(Base, TimestampMixin):
    __tablename__ = "link_endpoints"
    __table_args__ = (UniqueConstraint("link_id", "role", name="uq_link_endpoint_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_id: Mapped[int] = mapped_column(
        ForeignKey("links.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"), nullable=False)
    # 接口可为空：允许 LAG / 共享介质 / 逻辑链路等场景，且不做唯一约束
    interface_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_interfaces.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(2), default="A", nullable=False)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)


class LinkFault(Base, TimestampMixin):
    __tablename__ = "link_faults"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_id: Mapped[int] = mapped_column(
        ForeignKey("links.id", ondelete="CASCADE"), nullable=False, index=True
    )
    severity: Mapped[str] = mapped_column(String(32), default="major", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Topology(Base, TimestampMixin):
    __tablename__ = "topologies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(64), default="lan", nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # 乐观锁修订号：每次变更递增，避免并发覆盖
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # 演示拓扑的专业介绍（JSON：principle/scenarios/key_points），由 AI 生成时写入
    design_intro: Mapped[str | None] = mapped_column(Text, nullable=True)


class TopologyNode(Base, TimestampMixin):
    __tablename__ = "topology_nodes"
    __table_args__ = (UniqueConstraint("topology_id", "device_id", name="uq_topology_device"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topology_id: Mapped[int] = mapped_column(
        ForeignKey("topologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 真实设备 ID；分组/区域节点与终端点位（node_type=point）允许为空，且不允许 SSH
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), nullable=True
    )
    # 关联打印机；分组/区域、终端点位为空，printer 类型节点必填
    printer_id: Mapped[int | None] = mapped_column(
        ForeignKey("printers.id", ondelete="SET NULL"), nullable=True
    )
    icon_id: Mapped[int | None] = mapped_column(
        ForeignKey("icon_registry.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    device_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    connection_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_group: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 节点类型：device=真实设备，printer=打印机，point=终端点位（仅展示用，不关联资产）
    node_type: Mapped[str] = mapped_column(String(16), default="device", nullable=False)
    layer: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    zone: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pos_x: Mapped[float] = mapped_column(default=0.0, nullable=False)
    pos_y: Mapped[float] = mapped_column(default=0.0, nullable=False)
    # 分组/区域节点可拉伸尺寸（真实设备节点为空）
    width: Mapped[float | None] = mapped_column(nullable=True)
    height: Mapped[float | None] = mapped_column(nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 示意设备应做的网络配置（VLAN/路由/安全策略等），AI 生成演示拓扑时写入
    config_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class TopologyEdge(Base, TimestampMixin):
    __tablename__ = "topology_edges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topology_id: Mapped[int] = mapped_column(
        ForeignKey("topologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_node_id: Mapped[int] = mapped_column(
        ForeignKey("topology_nodes.id", ondelete="CASCADE"), nullable=False
    )
    target_node_id: Mapped[int] = mapped_column(
        ForeignKey("topology_nodes.id", ondelete="CASCADE"), nullable=False
    )
    # 连线锚定真实链路；纯装饰线须显式标记 is_decorative
    link_id: Mapped[int | None] = mapped_column(ForeignKey("links.id", ondelete="SET NULL"), nullable=True)
    is_decorative: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 连线样式：straight=直线（默认），orthogonal=直角折线
    line_style: Mapped[str] = mapped_column(String(16), default="straight", nullable=False)
    # 连线角色：auto=自动判断，physical=物理链路，logical=逻辑链路，backup=冗余/备份链路
    link_role: Mapped[str] = mapped_column(String(16), default="auto", nullable=False)
    notes: Mapped[str | None] = mapped_column(String(512), nullable=True)


class TopologyVersion(Base, TimestampMixin):
    __tablename__ = "topology_versions"
    __table_args__ = (UniqueConstraint("topology_id", "version", name="uq_topology_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topology_id: Mapped[int] = mapped_column(
        ForeignKey("topologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class TopologyDraft(Base, TimestampMixin):
    """AI/自动分析生成的待审核变更草稿。

    确认前不写入正式拓扑、资产或 IPAM；确认时检查 base_revision 并事务性应用。
    """

    __tablename__ = "topology_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topology_id: Mapped[int] = mapped_column(
        ForeignKey("topologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # ai / rule / analysis
    source: Mapped[str] = mapped_column(String(16), default="ai", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 完整草稿载荷：nodes/edges/intro/summary/source/model
    draft_json: Mapped[str] = mapped_column(Text, nullable=False)
    # 规则校验与设计体检结果（JSON）
    validation_result: Mapped[str | None] = mapped_column(Text, nullable=True)
    # pending / applied / discarded
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False, index=True)
    base_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    replace: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TopologyAiSession(Base, TimestampMixin):
    """拓扑 AI 助手会话：保存多轮对话上下文，支持持续分析与改进。"""

    __tablename__ = "topology_ai_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topology_id: Mapped[int] = mapped_column(
        ForeignKey("topologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(128), default="新会话", nullable=False)
    # 最近一次对话所使用的拓扑修订号，便于判断上下文是否过期
    base_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class TopologyAiMessage(Base, TimestampMixin):
    """拓扑 AI 助手单条消息（用户提问或助手回复）。"""

    __tablename__ = "topology_ai_messages"
    __table_args__ = (Index("ix_topology_ai_messages_session", "session_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("topology_ai_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # user / assistant / system
    role: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 助手回复附带的结构化结果：分析结论、增量补丁、引用草稿 ID
    payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 本轮对话时的拓扑修订号，用于识别上下文漂移
    base_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class DeviceConfigBackup(Base, TimestampMixin):
    __tablename__ = "device_config_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    config_text: Mapped[str] = mapped_column(Text, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    collected_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class CollectionTask(Base, TimestampMixin):
    __tablename__ = "collection_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    task_type: Mapped[str] = mapped_column(String(32), default="config", nullable=False, index=True)
    # 单设备字段：批量任务时 device_id 为空，设备清单见 device_ids
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=True, index=True
    )
    credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_credentials.id", ondelete="SET NULL"), nullable=True
    )
    # 批量采集的设备 ID 列表（JSON 数组），与 device_ids 一一对应的是 credentials
    device_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    params: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class CollectionTaskTarget(Base, TimestampMixin):
    """批量采集中每台设备的执行明细。

    批量任务涉及多台设备，单台失败不应让整批失败，因此每台设备单独记录
    状态、错误与结果摘要，任务整体状态由各明细汇总得出。
    """

    __tablename__ = "collection_task_targets"
    __table_args__ = (
        UniqueConstraint("task_id", "device_id", name="uq_collection_target_device"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("collection_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_credentials.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    result_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection_results.id", ondelete="SET NULL"), nullable=True
    )


class CollectionResult(Base, TimestampMixin):
    __tablename__ = "collection_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("collection_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    result_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result: Mapped[str] = mapped_column(String(16), default="success", nullable=False)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class SiteBackupConfig(Base, TimestampMixin):
    """站点共享目录备份配置。

    共享目录凭据只保存密文与 nonce，明文不会落库；站点与配置一一对应。
    """

    __tablename__ = "site_backup_configs"
    __table_args__ = (UniqueConstraint("site_id", name="uq_site_backup_config_site"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="full", nullable=False)
    share_path: Mapped[str] = mapped_column(String(512), nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret_nonce: Mapped[str | None] = mapped_column(String(128), nullable=True)
    key_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    retain_count: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    last_backup_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_status: Mapped[str] = mapped_column(String(32), default="never", nullable=False)
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class BackupRecord(Base, TimestampMixin):
    """数据库备份记录：本地快照与共享目录副本分开记录，均可作为还原源。"""

    __tablename__ = "backup_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), default="manual", nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(16), default="database", nullable=False, index=True)
    location: Mapped[str] = mapped_column(String(16), default="local", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), default="success", nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)


__all__ = [
    "Vrf", "Vlan", "IpPrefix", "IpAddress", "Link", "LinkEndpoint", "LinkFault",
    "Topology", "TopologyNode", "TopologyEdge", "TopologyVersion", "TopologyDraft",
    "TopologyAiSession", "TopologyAiMessage",
    "DeviceConfigBackup", "CollectionTask", "CollectionResult", "AuditLog",
    "SiteBackupConfig", "BackupRecord",
]
