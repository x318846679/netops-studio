"""网络拓扑相关 Pydantic 模型。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TopologyIntro(BaseModel):
    """演示拓扑的专业介绍：原理、应用场景与设计要点。"""

    principle: str = ""
    scenarios: list[str] = Field(default_factory=list)
    key_points: list[str] = Field(default_factory=list)


class TopologyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: str
    description: str | None
    site_id: int | None
    current_version: int
    revision: int = 1
    created_at: datetime
    updated_at: datetime
    node_count: int = 0
    edge_count: int = 0
    design_intro: TopologyIntro | None = None

    @field_validator("design_intro", mode="before")
    @classmethod
    def _parse_design_intro(cls, value: Any) -> Any:
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                return None
            return parsed if isinstance(parsed, dict) else None
        return value


class TopologyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    category: str = "lan"
    description: str | None = None
    site_id: int | None = None


class TopologyUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    description: str | None = None
    site_id: int | None = None
    design_intro: TopologyIntro | None = None


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    topology_id: int
    device_id: int | None
    printer_id: int | None = None
    icon_id: int | None
    name: str
    device_type: str | None
    device_ip: str | None
    site_id: int | None
    status: str | None
    connection_type: str | None
    is_group: bool
    node_type: str = "device"
    layer: int
    zone: str | None
    pos_x: float
    pos_y: float
    width: float | None = None
    height: float | None = None
    notes: str | None
    config_note: str | None = None
    icon_path: str | None = None
    device_name: str | None = None
    printer_name: str | None = None
    printer_ip: str | None = None
    link_count: int = 0
    interface_count: int = 0
    interface_up_count: int = 0
    interface_down_count: int = 0


class NodeCreate(BaseModel):
    device_id: int | None = None
    printer_id: int | None = None
    icon_id: int | None = None
    name: str | None = None
    device_type: str | None = None
    device_ip: str | None = None
    site_id: int | None = None
    status: str | None = None
    connection_type: str | None = None
    is_group: bool = False
    # device=真实设备或示意设备；printer=打印机；point=终端点位（仅展示）；group=分组/区域
    node_type: str = "device"
    layer: int = 0
    zone: str | None = None
    pos_x: float = 0.0
    pos_y: float = 0.0
    width: float | None = None
    height: float | None = None
    notes: str | None = None
    config_note: str | None = None

    @model_validator(mode="after")
    def check_group_or_device(self):
        if self.is_group and (self.device_id is not None or self.printer_id is not None):
            raise ValueError("分组节点不允许关联设备或打印机")
        if self.node_type not in ("device", "printer", "point"):
            raise ValueError("节点类型仅支持 device、printer 或 point")
        if self.device_id is not None and self.printer_id is not None:
            raise ValueError("节点不能同时关联设备和打印机")
        if not self.is_group and self.node_type == "device":
            # 允许不关联真实资产（示意设备，用于纯绘图），但必须有名称
            if self.device_id is None and not (self.name or "").strip():
                raise ValueError("设备节点需关联真实设备 ID，或填写设备名称以创建示意设备")
        if not self.is_group and self.node_type == "printer" and self.printer_id is None:
            raise ValueError("打印机节点必须关联打印机 ID")
        if self.node_type == "point" and (self.device_id is not None or self.printer_id is not None):
            raise ValueError("终端点位不允许关联设备或打印机；请使用对应节点类型")
        return self


class NodeUpdate(BaseModel):
    name: str | None = None
    printer_id: int | None = None
    icon_id: int | None = None
    pos_x: float | None = None
    pos_y: float | None = None
    width: float | None = Field(default=None, ge=60, le=4000)
    height: float | None = Field(default=None, ge=40, le=4000)
    layer: int | None = None
    zone: str | None = None
    status: str | None = None
    connection_type: str | None = None
    device_type: str | None = None
    device_ip: str | None = None
    notes: str | None = None
    config_note: str | None = None


class EdgeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    topology_id: int
    source_node_id: int
    target_node_id: int
    link_id: int | None
    is_decorative: bool
    line_style: str = "straight"
    link_role: str = "auto"
    notes: str | None
    link_name: str | None = None
    link_type: str | None = None
    bandwidth: str | None = None
    link_status: str | None = None
    # 拓扑连线仅展示端口到端口标识（如 GE0/0/1至GE0/0/2）
    source_port: str | None = None
    target_port: str | None = None
    port_label: str | None = None


class EdgeCreate(BaseModel):
    source_node_id: int
    target_node_id: int
    link_id: int | None = None
    is_decorative: bool = False
    line_style: Literal["straight", "orthogonal"] = "straight"
    link_role: Literal["auto", "physical", "logical", "backup"] = "auto"
    notes: str | None = None

    @model_validator(mode="after")
    def check_nodes(self):
        if self.source_node_id == self.target_node_id:
            raise ValueError("边的起点和终点不能相同")
        if not self.is_decorative and self.link_id is None:
            raise ValueError("非装饰边必须关联真实链路 ID")
        return self


class EdgeUpdate(BaseModel):
    link_id: int | None = None
    is_decorative: bool | None = None
    line_style: Literal["straight", "orthogonal"] | None = None
    link_role: Literal["auto", "physical", "logical", "backup"] | None = None
    notes: str | None = None


class EdgePortsIn(BaseModel):
    """端口级连接绑定：两端接口 ID；都传空表示仅解除端口绑定。"""

    source_interface_id: int | None = None
    target_interface_id: int | None = None


class NodeSnapshot(NodeCreate):
    """带原始 ID 的节点快照，用于版本恢复时重建边的关系。"""
    id: int


class EdgeSnapshot(EdgeCreate):
    """带原始 ID 的边快照。"""
    id: int


class TopologySnapshot(BaseModel):
    """拓扑完整快照，用于版本保存/导入导出。"""
    name: str
    category: str
    description: str | None = None
    site_id: int | None = None
    design_intro: TopologyIntro | None = None
    nodes: list[NodeSnapshot] = Field(default_factory=list)
    edges: list[EdgeSnapshot] = Field(default_factory=list)


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    topology_id: int
    version: int
    description: str | None
    created_at: datetime
    created_by: int | None


class SaveResult(BaseModel):
    version: int
    message: str


class TopologyGenerateIn(BaseModel):
    """AI 生成演示拓扑请求。"""

    description: str = Field(min_length=2, max_length=2000)
    apply: bool = True
    replace: bool = True
    expected_revision: int | None = None


class GeneratedNodeOut(BaseModel):
    key: str
    name: str
    device_type: str | None = None
    device_ip: str | None = None
    layer: int = 0
    zone: str | None = None
    pos_x: float = 0.0
    pos_y: float = 0.0
    status: str | None = None
    config_note: str | None = None


class GeneratedEdgeOut(BaseModel):
    source: str
    target: str
    label: str | None = None
    line_style: Literal["straight", "orthogonal"] = "straight"
    link_role: Literal["auto", "physical", "logical", "backup"] = "physical"


class TopologyGenerateOut(BaseModel):
    source: Literal["ai", "rule"]
    model: str | None = None
    summary: str
    nodes: list[GeneratedNodeOut] = Field(default_factory=list)
    edges: list[GeneratedEdgeOut] = Field(default_factory=list)
    intro: TopologyIntro | None = None
    applied: bool = False
    created_nodes: int = 0
    created_edges: int = 0
    revision: int | None = None
    auto_snapshot_version: int | None = None
    fallback_reason: str | None = None


class DraftValidation(BaseModel):
    """草稿规则校验与设计体检结果。"""

    valid: bool = True
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DraftDiff(BaseModel):
    """草稿相对当前拓扑的变更差异。"""

    replace: bool = True
    added_nodes: list[str] = Field(default_factory=list)
    removed_nodes: list[str] = Field(default_factory=list)
    modified_nodes: list[str] = Field(default_factory=list)
    added_edges: int = 0
    removed_edges: int = 0
    intro_changed: bool = False


class TopologyDraftIn(BaseModel):
    """创建 AI 草稿预览请求（不修改正式拓扑）。"""

    description: str = Field(min_length=2, max_length=2000)
    replace: bool = True
    expected_revision: int | None = None


class TopologyDraftOut(BaseModel):
    id: int
    topology_id: int
    source: str
    description: str | None
    status: str
    base_revision: int
    replace: bool
    # replace=整体重画草稿；patch=增量补丁草稿（对话式改进）
    mode: Literal["replace", "patch"] = "replace"
    created_at: datetime
    applied_at: datetime | None = None
    summary: str
    model: str | None = None
    fallback_reason: str | None = None
    nodes: list[GeneratedNodeOut] = Field(default_factory=list)
    edges: list[GeneratedEdgeOut] = Field(default_factory=list)
    intro: TopologyIntro | None = None
    # 补丁草稿的操作摘要（如「新增节点：汇聚交换机-01」）
    operation_summaries: list[str] = Field(default_factory=list)
    validation: DraftValidation
    diff: DraftDiff


class DraftApplyResult(BaseModel):
    draft_id: int
    created_nodes: int
    created_edges: int
    revision: int
    auto_snapshot_version: int | None = None
    message: str


# ---------------- 对话式拓扑 AI ----------------

class TopologyAiSessionOut(BaseModel):
    """AI 助手会话。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    topology_id: int
    title: str
    base_revision: int
    created_at: datetime
    updated_at: datetime


class TopologyAiMessageOut(BaseModel):
    """AI 助手消息。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    role: Literal["user", "assistant", "system"]
    content: str
    payload: dict[str, Any] = Field(default_factory=dict)
    base_revision: int
    created_at: datetime


class TopologyAiChatIn(BaseModel):
    """对话请求：可在既有会话上继续追问。"""

    message: str = Field(min_length=2, max_length=2000)
    session_id: int | None = None
    expected_revision: int | None = None


class TopologyAiChatOut(BaseModel):
    """对话响应：分析结论 + 增量补丁 + 待确认草稿。"""

    session_id: int
    session_title: str
    messages: list[TopologyAiMessageOut] = Field(default_factory=list)
    analysis: str = ""
    # patch=增量补丁；replace=整体重绘
    mode: Literal["patch", "replace"] = "patch"
    operations: list[dict[str, Any]] = Field(default_factory=list)
    operation_summaries: list[str] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    draft_id: int | None = None
    source: Literal["ai", "rule"] = "rule"
    model: str | None = None
    fallback_reason: str | None = None
    # 客户端携带的基线版本已过期（对话本身不受影响，仅提示）
    stale_base: bool = False
    message_id: int | None = None
    revision: int = 1
