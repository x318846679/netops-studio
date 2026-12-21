"""链路管理相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EndpointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    link_id: int
    device_id: int
    interface_id: int | None
    role: str
    notes: str | None
    device_name: str | None = None
    interface_name: str | None = None
    device_ip: str | None = None


class EndpointCreate(BaseModel):
    device_id: int
    interface_id: int | None = None
    role: str = Field(default="A", pattern=r"^[AB]$")
    notes: str | None = None

    @model_validator(mode="after")
    def check_interface_device(self):
        return self


class EndpointUpdate(BaseModel):
    device_id: int | None = None
    interface_id: int | None = None
    notes: str | None = None


class FaultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    link_id: int
    severity: str
    description: str | None
    started_at: str | None
    resolved_at: str | None


class FaultCreate(BaseModel):
    severity: str = Field(default="major", pattern=r"^(critical|major|minor|warning|info)$")
    description: str | None = None
    started_at: str | None = None


class FaultResolve(BaseModel):
    resolved_at: str | None = None
    link_status: str | None = "active"


class LinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    link_type: str
    bandwidth: str | None
    media: str | None
    provider: str | None
    vlan_id: int | None
    vrf_id: int | None
    site_id: int | None
    status: str
    notes: str | None
    redundant_link_id: int | None
    created_at: datetime
    updated_at: datetime
    endpoints: list[EndpointOut] = Field(default_factory=list)
    fault_count: int = 0
    active_fault_count: int = 0
    redundant_link_name: str | None = None
    vlan_name: str | None = None
    vrf_name: str | None = None
    # 端口到端口标识：如「设备A GE0/0/1至设备B GE0/0/2」/「GE0/0/1至GE0/0/2」
    endpoint_label: str | None = None
    port_label: str | None = None


class LinkCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    link_type: str = Field(min_length=1, max_length=32)
    bandwidth: str | None = None
    media: str | None = None
    provider: str | None = None
    vlan_id: int | None = None
    vrf_id: int | None = None
    site_id: int | None = None
    status: str = "active"
    notes: str | None = None
    redundant_link_id: int | None = None
    endpoints: list[EndpointCreate] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_endpoints(self):
        roles = [e.role for e in self.endpoints]
        if len(roles) != len(set(roles)):
            raise ValueError("链路端点角色 A/B 不能重复")
        if len(self.endpoints) > 2:
            raise ValueError("一条链路最多两个端点")
        return self


class LinkUpdate(BaseModel):
    name: str | None = None
    link_type: str | None = None
    bandwidth: str | None = None
    media: str | None = None
    provider: str | None = None
    vlan_id: int | None = None
    vrf_id: int | None = None
    site_id: int | None = None
    status: str | None = None
    notes: str | None = None
    redundant_link_id: int | None = None


class LinkList(BaseModel):
    total: int
    items: list[LinkOut]
    page: int
    page_size: int


class LinkDeleteCheck(BaseModel):
    can_delete: bool
    reasons: list[str] = Field(default_factory=list)


LINK_TYPES = {
    "physical": "物理链路",
    "wan": "WAN 专线",
    "vpn": "VPN 隧道",
    "lag": "链路聚合 (LAG)",
    "vlan": "VLAN 逻辑链路",
    "fiber": "光纤链路",
    "wireless": "无线链路",
    "logical": "其他逻辑链路",
}

LINK_STATUSES = {
    "active": "正常",
    "down": "中断",
    "degraded": "降级",
    "maintenance": "维护中",
    "planned": "规划中",
}
