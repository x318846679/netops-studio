"""设备接口分析（配置解析 / 差异比对 / 同步）相关 Pydantic 模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.assets import InterfaceOut


class InterfaceSummaryOut(BaseModel):
    """接口数量与状态汇总，用于拓扑节点徽标与接口面板统计条。"""

    total: int = 0
    up: int = 0
    down: int = 0
    admin_down: int = 0
    unknown: int = 0
    manual_count: int = 0
    config_count: int = 0


class InterfaceListOut(BaseModel):
    items: list[InterfaceOut] = Field(default_factory=list)
    summary: InterfaceSummaryOut = Field(default_factory=InterfaceSummaryOut)


class InterfaceAnalyzeRequest(BaseModel):
    """配置分析请求；不传 backup_id 时自动取该设备最新一份配置备份。"""

    backup_id: int | None = None


class ParsedInterfaceOut(BaseModel):
    """从配置文本中解析出的接口（尚未落库）。"""

    name: str
    interface_type: str | None = None
    speed: str | None = None
    duplex: str | None = None
    mac_address: str | None = None
    ip_address: str | None = None
    vlan_id: int | None = None
    admin_status: str | None = None
    description: str | None = None
    if_index: int | None = None


class InterfaceFieldDiff(BaseModel):
    """单个接口的字段级差异。"""

    name: str
    field: str
    old_value: str | None = None
    new_value: str | None = None


class InterfaceAnalyzeResult(BaseModel):
    """配置分析结果：新增 / 变更 / 消失 / 未变。"""

    backup_id: int
    backup_version: int
    collected_at: str | None = None
    parsed_count: int = 0
    added: list[ParsedInterfaceOut] = Field(default_factory=list)
    changed: list[InterfaceFieldDiff] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    unchanged: list[str] = Field(default_factory=list)
    items: list[ParsedInterfaceOut] = Field(default_factory=list)


class InterfaceSyncRequest(BaseModel):
    backup_id: int | None = None
    prune: bool = Field(
        default=False,
        description="是否删除配置中已不存在的「配置来源」接口（人工登记的接口始终保留）",
    )


class InterfaceSyncResult(BaseModel):
    """配置同步结果。"""

    backup_id: int
    backup_version: int
    created: int = 0
    updated: int = 0
    removed: int = 0
    skipped_locked: int = 0
    unchanged: int = 0
    items: list[InterfaceOut] = Field(default_factory=list)
    message: str = ""


class InterfaceStatusCollectRequest(BaseModel):
    """端口状态采集请求。"""

    credential_id: int | None = Field(
        default=None,
        description="SSH 凭据 ID；不填时使用设备的第一条启用凭据",
    )
