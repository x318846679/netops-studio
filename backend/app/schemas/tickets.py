"""IT 工单相关 Pydantic 模型。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TicketUrgency = Literal["low", "medium", "high", "critical"]
TicketStatus = Literal["pending", "assigned", "in_progress", "done", "cancelled", "suspended"]
ComplexityLevel = Literal["low", "medium", "high", "critical"]

IT_TICKET_MODULE_KEY = "it_tickets"
IT_TICKET_PUBLIC_TITLE = "IT 工单进度"
GUEST_REPORTER_USERNAME = "guest_reporter"


def _as_naive_utc(value: datetime) -> datetime:
    """校验时统一口径，避免 aware/naive 直接比较报错。"""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _parse_related_ids(value: Any) -> list[int]:
    """兼容 ORM 中的 JSON 字符串、旧库 NULL 以及直接传入的列表。"""
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value or "[]")
        except (ValueError, TypeError):
            return []
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    title: str
    description: str | None = None
    requester: str | None = None
    urgency: str
    status: str
    start_at: datetime
    end_at: datetime
    assigned_to_id: int | None = None
    merge_group: str | None = None
    estimated_minutes: int = 60
    actual_minutes: int | None = None
    complexity: str | None = None
    complexity_score: int | None = None
    ai_suggestion: str | None = None
    created_by_id: int
    completed_at: datetime | None = None
    assigned_to_name: str | None = None
    created_by_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    related_ticket_ids: list[int] = Field(default_factory=list)

    @field_validator("related_ticket_ids", mode="before")
    @classmethod
    def _normalize_related_ids(cls, value: Any) -> list[int]:
        return _parse_related_ids(value)


class TicketCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    requester: str | None = Field(default=None, max_length=128)
    urgency: TicketUrgency
    start_at: datetime
    end_at: datetime
    estimated_minutes: int = Field(default=60, ge=1, le=100000)
    merge_group: str | None = Field(default=None, max_length=32)
    related_ticket_ids: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_window(self) -> "TicketCreate":
        if _as_naive_utc(self.end_at) <= _as_naive_utc(self.start_at):
            raise ValueError("end_at 必须晚于 start_at")
        return self


class TicketUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    requester: str | None = Field(default=None, max_length=128)
    urgency: TicketUrgency | None = None
    status: TicketStatus | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None
    estimated_minutes: int | None = Field(default=None, ge=1, le=100000)
    actual_minutes: int | None = Field(default=None, ge=1, le=100000)
    merge_group: str | None = Field(default=None, max_length=32)
    assigned_to_id: int | None = None
    related_ticket_ids: list[int] | None = None

    @model_validator(mode="after")
    def _check_window(self) -> "TicketUpdate":
        if self.start_at is not None and self.end_at is not None:
            if _as_naive_utc(self.end_at) <= _as_naive_utc(self.start_at):
                raise ValueError("end_at 必须晚于 start_at")
        return self


class TicketAssignee(BaseModel):
    id: int
    username: str
    display_name: str
    active_ticket_count: int = 0
    completed_count: int = 0
    avg_minutes: float = 0.0
    weight: float = 1.0


class TicketConflictOut(BaseModel):
    has_conflict: bool
    conflicts: list[TicketOut] = Field(default_factory=list)
    message: str = ""


class TicketActionOut(BaseModel):
    """可执行的结构化建议；value 的具体校验由 service 层按 type 完成。"""

    type: str
    label: str = ""
    value: Any = None
    reason: str = ""


class TicketComplexityOut(BaseModel):
    level: ComplexityLevel
    score: int
    factors: list[str] = Field(default_factory=list)
    suggestion: str = ""
    source: Literal["ai", "rule"]
    actions: list[TicketActionOut] = Field(default_factory=list)


class TicketApplyAnalysisRequest(BaseModel):
    actions: list[TicketActionOut] = Field(default_factory=list)


class TicketAssignResult(BaseModel):
    ticket: TicketOut
    assigned_to_name: str
    reason: str = ""
    queued: bool = False
    queue_position: int | None = None


class TicketConflictCheck(BaseModel):
    """冲突检测请求：不传字段时沿用工单自身数据。"""

    start_at: datetime | None = None
    end_at: datetime | None = None
    assignee_id: int | None = None
    merge_group: str | None = None

    @model_validator(mode="after")
    def _check_window(self) -> "TicketConflictCheck":
        if self.start_at is not None and self.end_at is not None:
            if _as_naive_utc(self.end_at) <= _as_naive_utc(self.start_at):
                raise ValueError("end_at 必须晚于 start_at")
        return self


class TicketAssignRequest(BaseModel):
    assignee_id: int | None = None


class TicketBatchAssignRequest(BaseModel):
    ticket_ids: list[int] | None = None
    only_pending: bool = True


class TicketAggregateRequest(BaseModel):
    ticket_ids: list[int] = Field(default_factory=list, min_length=1)


class TicketCompleteRequest(BaseModel):
    actual_minutes: int | None = Field(default=None, ge=1, le=100000)


class PublicTicketOut(BaseModel):
    """公开工单视图：只暴露状态看板需要的字段，隐藏描述与内部信息。"""

    id: int
    code: str
    title: str
    status: str
    urgency: str
    start_at: datetime
    end_at: datetime
    assigned_to_name: str | None = None
    estimated_minutes: int = 60


class PublicTicketBoardOut(BaseModel):
    module_key: str = IT_TICKET_MODULE_KEY
    title: str
    tickets: list[PublicTicketOut] = Field(default_factory=list)


class GuestTicketCreate(BaseModel):
    """游客报单：必填联系人与问题描述，时间窗可选，默认未来时段。"""

    title: str = Field(min_length=4, max_length=200)
    description: str = Field(min_length=5, max_length=2000)
    requester: str = Field(min_length=1, max_length=64)
    urgency: TicketUrgency = "medium"
    start_at: datetime | None = None
    end_at: datetime | None = None

    @model_validator(mode="after")
    def _check_window(self) -> "GuestTicketCreate":
        if (self.start_at is None) != (self.end_at is None):
            raise ValueError("start_at 与 end_at 必须同时提供")
        if self.start_at is not None and self.end_at is not None:
            if _as_naive_utc(self.end_at) <= _as_naive_utc(self.start_at):
                raise ValueError("end_at 必须晚于 start_at")
        return self


class GuestTicketReceipt(BaseModel):
    id: int
    code: str
    status: str
    start_at: datetime
    end_at: datetime
    message: str = "工单已收到，工程师将尽快处理"


class TicketQuickWindowOut(BaseModel):
    """工程师快捷窗口：近期待办 + 待分流高优工单。"""

    generated_at: datetime
    my_tickets: list[TicketOut] = Field(default_factory=list)
    triage_tickets: list[TicketOut] = Field(default_factory=list)
    stats: dict[str, int] = Field(default_factory=dict)


class WecomConfigOut(BaseModel):
    """企微集成配置（密钥脱敏，只返回是否已设置）。"""

    enabled: bool
    has_sheet_webhook: bool
    has_corp_secret: bool
    configured: bool
    corp_id: str | None = None
    doc_id: str | None = None
    sheet_id: str | None = None
    text_field: str
    urgency_field: str
    status_field: str
    start_field: str
    end_field: str
    assignee_field: str
    minutes_field: str
    merge_group_field: str
    related_field: str
    timeout_seconds: int
    auto_sync_enabled: bool = True
    auto_sync_interval_minutes: int = 10
    last_auto_sync_at: str | None = None
    last_auto_sync_message: str | None = None


class WecomConfigUpdate(BaseModel):
    """保存企微配置；密钥留空表示保持原值，clear_* 为 true 时清空。"""

    enabled: bool | None = None
    sheet_webhook: str | None = Field(default=None, max_length=1000)
    clear_sheet_webhook: bool = False
    corp_id: str | None = Field(default=None, max_length=128)
    corp_secret: str | None = Field(default=None, max_length=512)
    clear_corp_secret: bool = False
    doc_id: str | None = Field(default=None, max_length=128)
    sheet_id: str | None = Field(default=None, max_length=128)
    text_field: str | None = Field(default=None, max_length=32)
    urgency_field: str | None = Field(default=None, max_length=32)
    status_field: str | None = Field(default=None, max_length=32)
    start_field: str | None = Field(default=None, max_length=32)
    end_field: str | None = Field(default=None, max_length=32)
    assignee_field: str | None = Field(default=None, max_length=32)
    minutes_field: str | None = Field(default=None, max_length=32)
    merge_group_field: str | None = Field(default=None, max_length=32)
    related_field: str | None = Field(default=None, max_length=32)
    timeout_seconds: int | None = Field(default=None, ge=5, le=120)
    auto_sync_enabled: bool | None = None
    auto_sync_interval_minutes: int | None = Field(default=None, ge=1, le=1440)


class TicketWecomPullRequest(BaseModel):
    """企微表格反向同步请求；可只拉取指定工单编号。"""

    codes: list[str] | None = None


class TicketWecomPullOut(BaseModel):
    """企微表格反向同步结果。"""

    total: int
    applied: int = 0
    conflicts: int = 0
    skipped: int = 0
    failed: int = 0
    synced_at: datetime
    message: str


class TicketWecomSyncRequest(BaseModel):
    """企微表格同步请求；不传 ticket_ids 时同步全部未完成工单。"""

    ticket_ids: list[int] | None = None
    include_cancelled: bool = False


class TicketWecomSyncOut(BaseModel):
    """企微表格同步结果。"""

    total: int
    added: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    synced_at: datetime
    message: str


class TicketWecomImportOut(BaseModel):
    """从企微导出表格手动导入工单状态的结果。"""

    total: int
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = Field(default_factory=list)
    synced_at: datetime
    message: str


__all__ = [
    "ComplexityLevel", "GUEST_REPORTER_USERNAME", "IT_TICKET_MODULE_KEY", "IT_TICKET_PUBLIC_TITLE",
    "GuestTicketCreate", "GuestTicketReceipt", "PublicTicketBoardOut", "PublicTicketOut",
    "TicketAggregateRequest", "TicketAssignee", "TicketAssignRequest",
    "TicketActionOut", "TicketApplyAnalysisRequest", "TicketAssignResult",
    "TicketBatchAssignRequest", "TicketComplexityOut", "TicketCompleteRequest",
    "TicketConflictCheck", "TicketConflictOut", "TicketCreate", "TicketOut",
    "TicketQuickWindowOut", "TicketStatus", "TicketUpdate", "TicketUrgency",
    "WecomConfigOut", "WecomConfigUpdate",
    "TicketWecomImportOut",
    "TicketWecomPullRequest", "TicketWecomPullOut",
    "TicketWecomSyncRequest", "TicketWecomSyncOut",
]
