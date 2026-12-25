"""设备资产与图标相关 Pydantic 模型。"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class IconOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    icon_id: str
    original_name: str
    name_zh: str | None
    category: str
    file_path: str
    default_width: int
    default_height: int
    device_type: str | None
    enabled: bool
    source: str


class IconCategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    builtin: bool
    sort_order: int
    icon_count: int = 0


class IconCategoryCreate(BaseModel):
    """新增自定义图标分类；code 留空时按名称自动生成稳定标识。"""

    name: str = Field(min_length=1, max_length=64)
    code: str | None = Field(default=None, max_length=64)


class IconImportResult(BaseModel):
    created: int
    updated: int
    skipped: int
    total: int


class IconUpdate(BaseModel):
    """更新图标属性（转移分类、修改中文名/设备类型/启用状态）。"""

    category: str | None = Field(default=None, min_length=1, max_length=64)
    name_zh: str | None = Field(default=None, max_length=128)
    device_type: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None


class IconMoveRequest(BaseModel):
    """批量把图标转移到指定分类。"""

    icon_ids: list[int] = Field(min_length=1)
    category: str = Field(min_length=1, max_length=64)


class IconMoveResult(BaseModel):
    updated: int
    category: str


class IconBatchDeleteRequest(BaseModel):
    """批量删除图标。"""

    icon_ids: list[int] = Field(min_length=1)


class IconDeleteResult(BaseModel):
    """删除图标结果：同时说明解除了多少设备/节点/型号的图标关联。"""

    deleted: int
    detached_devices: int = 0
    detached_topology_nodes: int = 0
    detached_device_models: int = 0
    removed_files: int = 0


class SiteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str | None
    description: str | None


class SiteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=64)
    description: str | None = None


class SiteUpdate(BaseModel):
    """站点更新：字段均为可选，仅提交需要修改的部分。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    code: str | None = Field(default=None, max_length=64)
    description: str | None = None


class SiteStats(BaseModel):
    """站点关联对象统计，用于站点管理界面展示负载。"""

    device_count: int = 0
    room_count: int = 0
    rack_count: int = 0
    ip_prefix_count: int = 0
    link_count: int = 0
    topology_count: int = 0


class SiteDetailOut(SiteOut):
    """站点详情：基础信息 + 关联统计。"""

    stats: SiteStats = Field(default_factory=SiteStats)


class SiteDeleteCheck(BaseModel):
    can_delete: bool
    reasons: list[str] = Field(default_factory=list)


class DeviceModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    vendor: str
    model: str
    device_type: str
    cli_type: str
    default_icon_id: int | None


class DeviceModelCreate(BaseModel):
    vendor: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    device_type: str = Field(min_length=1, max_length=64)
    cli_type: str = "generic"
    default_icon_id: int | None = None


class InterfaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: int
    name: str
    interface_type: str | None
    speed: str | None
    mac_address: str | None
    ip_address: str | None
    vlan_id: int | None
    status: str | None
    duplex: str | None
    description: str | None
    admin_status: str | None = None
    if_index: int | None = None
    source: str = "manual"
    last_synced_at: str | None = None
    manual_fields: list[str] = Field(default_factory=list)

    @field_validator("manual_fields", mode="before")
    @classmethod
    def _parse_manual_fields(cls, value: Any) -> list[str]:
        """manual_fields 在库中以 JSON 文本存储，这里兼容字符串与列表两种输入。"""
        if value is None or value == "":
            return []
        if isinstance(value, str):
            try:
                data = json.loads(value)
            except (TypeError, ValueError):
                return []
            return [str(item) for item in data] if isinstance(data, list) else []
        if isinstance(value, list):
            return [str(item) for item in value]
        return []


class InterfaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    interface_type: str | None = None
    speed: str | None = None
    mac_address: str | None = None
    ip_address: str | None = None
    vlan_id: int | None = None
    status: str | None = None
    duplex: str | None = None
    description: str | None = None
    admin_status: str | None = None
    if_index: int | None = None


class InterfaceUpdate(BaseModel):
    name: str | None = None
    interface_type: str | None = None
    speed: str | None = None
    mac_address: str | None = None
    ip_address: str | None = None
    vlan_id: int | None = None
    status: str | None = None
    duplex: str | None = None
    description: str | None = None
    admin_status: str | None = None
    if_index: int | None = None


class DeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    asset_no: str | None
    model_id: int | None
    vendor: str | None
    device_type: str
    management_ip: str | None
    management_url: str | None
    rdp_port: int | None
    rdp_username: str | None
    mac_address: str | None
    serial_number: str | None
    software_version: str | None
    site_id: int | None
    room_id: int | None
    rack_id: int | None
    location: str | None
    status: str
    purchase_date: date | None
    warranty_date: date | None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    interfaces: list[InterfaceOut] = Field(default_factory=list)
    icon: IconOut | None = None


class DeviceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    asset_no: str | None = None
    model_id: int | None = None
    icon_id: int | None = None
    vendor: str | None = None
    device_type: str = Field(min_length=1, max_length=64)
    management_ip: str | None = None
    management_url: str | None = Field(default=None, max_length=255)
    rdp_port: int | None = Field(default=None, ge=1, le=65535)
    rdp_username: str | None = Field(default=None, max_length=64)
    mac_address: str | None = None
    serial_number: str | None = None
    software_version: str | None = None
    site_id: int | None = None
    room_id: int | None = None
    rack_id: int | None = None
    location: str | None = None
    status: str = "unknown"
    purchase_date: date | None = None
    warranty_date: date | None = None
    notes: str | None = None
    interfaces: list[InterfaceCreate] = Field(default_factory=list)


class DeviceUpdate(BaseModel):
    name: str | None = None
    asset_no: str | None = None
    model_id: int | None = None
    icon_id: int | None = None
    vendor: str | None = None
    device_type: str | None = None
    management_ip: str | None = None
    management_url: str | None = Field(default=None, max_length=255)
    rdp_port: int | None = Field(default=None, ge=1, le=65535)
    rdp_username: str | None = Field(default=None, max_length=64)
    mac_address: str | None = None
    serial_number: str | None = None
    software_version: str | None = None
    site_id: int | None = None
    room_id: int | None = None
    rack_id: int | None = None
    location: str | None = None
    status: str | None = None
    purchase_date: date | None = None
    warranty_date: date | None = None
    notes: str | None = None


class DeviceListOut(BaseModel):
    total: int
    items: list[DeviceOut]
    page: int
    page_size: int


class DeviceDeleteCheck(BaseModel):
    can_delete: bool
    reasons: list[str] = Field(default_factory=list)


# ---------- 设备批量导入 ----------

class ImportColumn(BaseModel):
    """模板中的一列说明。"""

    title: str
    key: str
    description: str
    required: bool


class ImportTemplate(BaseModel):
    """导入模板信息（列定义 + 示例 CSV）。"""

    columns: list[ImportColumn]
    sample: str
    max_rows: int
    device_types: dict[str, str]
    protocols: list[str]
    statuses: list[str]


class ImportRowResult(BaseModel):
    """单行导入结果。"""

    line: int
    name: str
    #: created=新建 / updated=更新 / skipped=跳过 / failed=失败
    action: str
    device_id: int | None = None
    credential_id: int | None = None
    message: str


class ImportResult(BaseModel):
    """批量导入汇总。"""

    total: int
    created: int
    updated: int
    skipped: int
    failed: int
    credentials_created: int
    rows: list[ImportRowResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ImportPreviewRow(BaseModel):
    """预览行：仅解析与校验，不落库。"""

    line: int
    name: str
    device_type: str
    management_ip: str | None = None
    site: str | None = None
    credential: bool = False
    valid: bool = True
    errors: list[str] = Field(default_factory=list)


class ImportPreview(BaseModel):
    """导入预览结果。"""

    total: int
    valid_count: int
    invalid_count: int
    rows: list[ImportPreviewRow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RdpSessionCreate(BaseModel):
    """发起网页内图形会话（RDP / VNC，H5）的请求参数。"""

    protocol: Literal["rdp", "vnc"] = "rdp"
    #: 指定远程运维模块中的凭据 ID；留空时按 username/password 或已保存凭据解析
    credential_id: int | None = None
    #: 连接端口（VNC 可为 5900/5901 等；留空时用凭据端口或协议默认端口）
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=64)
    #: 留空时使用后端已加密保存的密码
    password: str | None = Field(default=None, max_length=128)
    #: 本次提供了密码时，是否加密永久保存（默认保存）
    save_credentials: bool = True
    width: int = Field(default=1280, ge=320, le=4096)
    height: int = Field(default=800, ge=240, le=4096)
    dpi: int = Field(default=96, ge=72, le=240)


class RdpCredentialOut(BaseModel):
    """设备已保存的图形会话账号信息（不含密码明文）。"""

    credential_id: int | None = None
    username: str | None = None
    port: int | None = None
    has_password: bool = False
    updated_at: datetime | None = None


class RdpSessionOut(BaseModel):
    """H5 图形会话信息：加密 token 与网关 WebSocket 地址。"""

    token: str
    ws_url: str
    target: str
    protocol: str = "rdp"
