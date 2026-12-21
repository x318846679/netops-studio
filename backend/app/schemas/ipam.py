"""IPAM 相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------- VRF / VLAN ----------

class VrfOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    rd: str | None
    site_id: int | None
    description: str | None


class VrfCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    rd: str | None = None
    site_id: int | None = None
    description: str | None = None


class VlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    site_id: int | None
    vlan_id: int
    name: str
    description: str | None


class VlanCreate(BaseModel):
    site_id: int | None = None
    vlan_id: int = Field(ge=1, le=4094)
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None


# ---------- 网段 ----------

class PrefixOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    site_id: int | None
    cidr: str
    version: int
    gateway: str | None
    vlan_id: int | None
    vrf_id: int | None
    description: str | None
    created_at: datetime
    total_addresses: int = 0
    used_addresses: int = 0
    utilization: float = 0.0


class PrefixCreate(BaseModel):
    site_id: int | None = None
    cidr: str = Field(min_length=1, max_length=64)
    gateway: str | None = None
    vlan_id: int | None = None
    vrf_id: int | None = None
    description: str | None = None

    @field_validator("cidr")
    @classmethod
    def validate_cidr(cls, value: str) -> str:
        import ipaddress
        try:
            network = ipaddress.ip_network(value, strict=False)
        except ValueError as exc:
            raise ValueError(f"无效的 CIDR 格式：{value}") from exc
        return str(network)


class PrefixUpdate(BaseModel):
    gateway: str | None = None
    vlan_id: int | None = None
    vrf_id: int | None = None
    description: str | None = None


class PrefixDetail(BaseModel):
    prefix: PrefixOut
    network: str
    netmask: str
    broadcast: str | None
    first_usable: str | None
    last_usable: str | None
    total_addresses: int
    usable_addresses: int
    gateway: str | None


class OverlapCheck(BaseModel):
    cidr: str
    exclude_prefix_id: int | None = None
    vrf_id: int | None = None


class OverlapResult(BaseModel):
    overlaps: bool
    conflicting_prefixes: list[PrefixOut] = Field(default_factory=list)


# ---------- IP 地址 ----------

class AddressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    prefix_id: int | None
    address: str
    version: int
    status: str
    site_id: int | None
    device_id: int | None
    interface_id: int | None
    vlan_id: int | None
    vrf_id: int | None
    purpose: str | None
    notes: str | None
    conflict_with: int | None
    device_name: str | None = None
    interface_name: str | None = None
    prefix_cidr: str | None = None
    online_status: str = "unknown"
    last_probe_at: str | None = None
    last_probe_mac: str | None = None


class AddressCreate(BaseModel):
    prefix_id: int | None = None
    address: str = Field(min_length=1, max_length=64)
    status: str = "allocated"
    site_id: int | None = None
    device_id: int | None = None
    interface_id: int | None = None
    vlan_id: int | None = None
    vrf_id: int | None = None
    purpose: str | None = None
    notes: str | None = None

    @field_validator("address")
    @classmethod
    def validate_address(cls, value: str) -> str:
        import ipaddress
        try:
            ip = ipaddress.ip_address(value.split("/")[0])
        except ValueError as exc:
            raise ValueError(f"无效的 IP 地址：{value}") from exc
        return str(ip)


class AutoAllocateRequest(BaseModel):
    prefix_id: int
    count: int = Field(default=1, ge=1, le=100)
    status: str = "allocated"
    device_id: int | None = None
    purpose: str | None = None
    notes: str | None = None
    #: 是否避开 ARP 探测判定为「在线但台账空闲」的地址（已被实际占用）
    skip_occupied: bool = True


class AddressUpdate(BaseModel):
    prefix_id: int | None = None
    address: str | None = Field(default=None, min_length=1, max_length=64)
    status: str | None = None
    site_id: int | None = None
    device_id: int | None = None
    interface_id: int | None = None
    vlan_id: int | None = None
    vrf_id: int | None = None
    purpose: str | None = None
    notes: str | None = None

    @field_validator("address")
    @classmethod
    def validate_address(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("IP 地址不能为空")
        import ipaddress
        try:
            ip = ipaddress.ip_address(value.split("/")[0])
        except ValueError as exc:
            raise ValueError(f"无效的 IP 地址：{value}") from exc
        return str(ip)


class AddressList(BaseModel):
    total: int
    items: list[AddressOut]
    page: int
    page_size: int


class AddressImportPreviewRow(BaseModel):
    line: int
    address: str
    prefix: str | None = None
    status: str | None = None
    site: str | None = None
    device: str | None = None
    interface: str | None = None
    vlan_id: int | None = None
    vrf: str | None = None
    purpose: str | None = None
    exists: bool = False
    valid: bool = True
    errors: list[str] = Field(default_factory=list)


class AddressImportPreview(BaseModel):
    total: int
    valid_count: int
    invalid_count: int
    rows: list[AddressImportPreviewRow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AddressImportRowResult(BaseModel):
    line: int
    address: str
    #: created=新建 / updated=更新 / skipped=跳过 / failed=失败
    action: str
    address_id: int | None = None
    message: str


class AddressImportResult(BaseModel):
    total: int
    created: int
    updated: int
    skipped: int
    failed: int
    rows: list[AddressImportRowResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---------- 冲突与统计 ----------

class ConflictItem(BaseModel):
    id: str
    type: str
    severity: str
    message: str
    address: str | None = None
    prefix_id: int | None = None
    related_ids: list[int] = Field(default_factory=list)


class ConflictReport(BaseModel):
    total: int
    overlap_count: int
    duplicate_count: int
    conflicts: list[ConflictItem]


class IpamStats(BaseModel):
    prefixes_total: int
    ipv4_prefixes: int
    ipv6_prefixes: int
    addresses_total: int
    addresses_by_status: dict[str, int]
    overall_utilization: float
    vrfs_total: int
    vlans_total: int
    top_prefixes: list[PrefixOut]


# ---------- ARP 在线探测 ----------

class ArpProbeConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    scope: Literal["device", "all"] = "device"
    device_id: int | None
    credential_id: int | None
    command: str | None
    interval_minutes: int
    enabled: bool
    site_ids: list[int] = Field(default_factory=list)
    last_run_at: str | None
    last_status: str | None
    last_message: str | None
    last_online_count: int
    last_total_count: int
    created_at: datetime | None = None


class ArpProbeConfigCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    scope: Literal["device", "all"] = "device"
    device_id: int | None = None
    credential_id: int | None = None
    command: str | None = Field(default=None, max_length=512)
    interval_minutes: int = Field(default=10, ge=1, le=1440)
    enabled: bool = True
    site_ids: list[int] = Field(default_factory=list)


class ArpProbeConfigUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    scope: Literal["device", "all"] | None = None
    device_id: int | None = None
    credential_id: int | None = None
    command: str | None = Field(default=None, max_length=512)
    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    enabled: bool | None = None
    site_ids: list[int] | None = None


class ArpProbeDeviceResult(BaseModel):
    device_id: int
    device_name: str | None = None
    command: str | None = None
    total: int = 0
    error: str | None = None


class ArpProbeApplyResult(BaseModel):
    """ARP 明细登记到 IPAM 的结果计数。"""

    total: int
    linked: int
    created: int
    updated: int
    skipped_no_prefix: int


class ArpProbeRunResult(BaseModel):
    scope: Literal["device", "all"] = "device"
    device_id: int | None
    command: str
    total: int
    online: int
    offline: int
    unknown: int
    updated: int
    unregistered: int = 0
    ipam_created: int = 0
    ipam_updated: int = 0
    ipam_skipped_no_prefix: int = 0
    devices_total: int = 1
    devices_succeeded: int = 1
    devices_failed: int = 0
    device_results: list[ArpProbeDeviceResult] = Field(default_factory=list)


class ArpProbeRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    config_id: int | None
    device_id: int | None
    address: str
    mac_address: str | None
    online_status: str
    ip_address_id: int | None
    probed_at: str
    source_device_ids: list[int] = Field(default_factory=list)


class ArpProbeRecordPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ArpProbeRecordOut] = Field(default_factory=list)


class AllocationHintItem(BaseModel):
    id: int
    address: str
    prefix_id: int | None
    mac: str | None
    last_probe_at: str | None


class AllocationHints(BaseModel):
    """IP 分配辅助：在线状况统计与需要避开的占用地址。"""

    total: int
    counts: dict[str, int]
    occupied_but_available: list[AllocationHintItem] = Field(default_factory=list)
