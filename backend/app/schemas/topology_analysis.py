"""拓扑自动分析相关 Pydantic 模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class AnalysisRequest(BaseModel):
    """分析请求：不传 device_ids 时分析拓扑内已关联的全部设备。"""

    device_ids: list[int] = Field(default_factory=list, max_length=200)


class AnalysisDeviceOption(BaseModel):
    """可供自动分析选择的设备（带上采集状态，便于前端展示）。"""

    device_id: int
    device_name: str
    management_ip: str | None = None
    has_backup: bool = False
    has_discovery: bool = False
    backup_version: int | None = None


class AnalysisDeviceOut(BaseModel):
    """参与分析的设备及其提取到的事实。"""

    device_id: int
    device_name: str
    management_ip: str | None = None
    backup_id: int | None = None
    backup_version: int | None = None
    interface_count: int = 0
    ip_interface_count: int = 0
    static_route_count: int = 0
    address_set_count: int = 0
    vrf_count: int = 0
    interfaces: list[dict] = Field(default_factory=list)
    static_routes: list[dict] = Field(default_factory=list)
    address_sets: dict = Field(default_factory=dict)


class AnalysisLinkOut(BaseModel):
    """一条待确认的线路关系。"""

    source_device_id: int
    source_device_name: str
    source_interface: str | None = None
    target_device_id: int | None = None
    target_device_name: str | None = None
    target_interface: str | None = None
    evidence: str
    confidence: str
    link_type: str = "physical"
    bandwidth: str | None = None
    already_exists: bool = False


class AnalysisPrefixOut(BaseModel):
    """一条待确认的 IP 网段划分。"""

    cidr: str
    source: str
    evidence: str
    confidence: str
    gateway: str | None = None
    site_id: int | None = None
    device_id: int | None = None
    interface_name: str | None = None
    address_set: str | None = None
    already_exists: bool = False


class AnalysisSummaryOut(BaseModel):
    device_count: int = 0
    link_count: int = 0
    high_confidence_links: int = 0
    prefix_count: int = 0
    new_prefix_count: int = 0


class TopologyAnalysisOut(BaseModel):
    """拓扑自动分析结果（草稿，不落库）。"""

    device_ids: list[int] = Field(default_factory=list)
    analyzed_devices: list[AnalysisDeviceOut] = Field(default_factory=list)
    links: list[AnalysisLinkOut] = Field(default_factory=list)
    prefixes: list[AnalysisPrefixOut] = Field(default_factory=list)
    summary: AnalysisSummaryOut = Field(default_factory=AnalysisSummaryOut)
    # AI 辅助说明（可选，失败不影响规则结果）
    ai_comment: str | None = None


class ApplyRequest(BaseModel):
    """把分析草稿中勾选的项目落库。"""

    # 需要创建的连线（用源/目标设备与接口标识）
    link_keys: list[str] = Field(default_factory=list)
    # 需要创建的网段
    prefix_cidrs: list[str] = Field(default_factory=list)
    # 是否同时把分析到的设备补进拓扑节点
    create_missing_nodes: bool = True
    # 参与分析的设备；为空时取拓扑内已关联的设备（须与分析时的范围一致）
    device_ids: list[int] = Field(default_factory=list)


class ApplyResultOut(BaseModel):
    """落库结果。"""

    created_nodes: int = 0
    created_links: int = 0
    created_edges: int = 0
    created_prefixes: int = 0
    created_addresses: int = 0
    skipped: list[str] = Field(default_factory=list)
    message: str = ""
