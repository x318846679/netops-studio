"""打印机管理 API 数据结构。"""
from __future__ import annotations

import ipaddress
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PrinterBase(BaseModel):
    code: str = Field(min_length=1, max_length=64, description="资产编号/一机一码")
    name: str = Field(min_length=1, max_length=128)
    brand: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    ip: str = Field(max_length=64)
    mac: str | None = Field(default=None, max_length=32)
    site_id: int | None = None
    location: str | None = Field(default=None, max_length=256)
    admin_url: str | None = Field(default=None, max_length=256)
    admin_password: str | None = Field(default=None, max_length=256)
    pjl_password: str | None = Field(default=None, max_length=128, description="PJL 作业密码，加密存储")
    snmp_community: str = Field(default="public", max_length=64)
    snmp_timeout: float = Field(default=2.0, ge=0.5, le=30)
    print_port: int = Field(default=9100, ge=1, le=65535)
    oid_overrides: dict[str, str] = Field(default_factory=dict)
    driver_id: int | None = None
    notes: str | None = None
    enabled: bool = True

    @field_validator("ip")
    @classmethod
    def check_ip(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value.strip())
        except ValueError as exc:
            raise ValueError("请输入合法的 IP 地址") from exc
        return value.strip()

    @field_validator("admin_url")
    @classmethod
    def check_admin_url(cls, value: str | None) -> str | None:
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("管理后台地址必须以 http:// 或 https:// 开头")
        return value


class PrinterCreate(PrinterBase):
    pass


class PrinterUpdate(BaseModel):
    code: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    brand: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    ip: str | None = Field(default=None, max_length=64)
    mac: str | None = Field(default=None, max_length=32)
    site_id: int | None = None
    location: str | None = Field(default=None, max_length=256)
    admin_url: str | None = Field(default=None, max_length=256)
    admin_password: str | None = Field(default=None, max_length=256)
    pjl_password: str | None = Field(default=None, max_length=128, description="PJL 作业密码，留空不改，传空串清除")
    snmp_community: str | None = Field(default=None, max_length=64)
    snmp_timeout: float | None = Field(default=None, ge=0.5, le=30)
    print_port: int | None = Field(default=None, ge=1, le=65535)
    oid_overrides: dict[str, str] | None = None
    driver_id: int | None = None
    notes: str | None = None
    enabled: bool | None = None

    @field_validator("ip")
    @classmethod
    def check_ip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ipaddress.ip_address(value.strip())
        except ValueError as exc:
            raise ValueError("请输入合法的 IP 地址") from exc
        return value.strip()


class PrinterOut(_OrmModel):
    id: int
    code: str
    name: str
    brand: str | None
    model: str | None
    ip: str
    mac: str | None
    site_id: int | None
    location: str | None
    admin_url: str | None
    has_pjl_password: bool = False
    snmp_community: str
    snmp_timeout: float
    print_port: int
    oid_overrides: dict
    status: str
    toner_percent: int | None
    drum_percent: int | None
    total_pages: int
    last_error: str | None
    last_seen_at: str | None
    driver_id: int | None
    notes: str | None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class PrinterCollectOut(_OrmModel):
    id: int
    name: str
    ip: str
    status: str
    toner_percent: int | None
    drum_percent: int | None
    total_pages: int
    last_error: str | None
    last_seen_at: str | None
    error_codes: list[str] = Field(default_factory=list)
    snmp_ok: bool = False
    print_port_open: bool = False


class PrinterDashboardOut(BaseModel):
    total: int
    online: int
    offline: int
    error: int
    low_toner: int
    open_alerts: int
    items: list[PrinterOut]


class PrinterDiagnosisItem(BaseModel):
    label: str
    value: str
    ok: bool | None = None


class PrinterDiagnosisSection(BaseModel):
    key: str
    title: str
    items: list[PrinterDiagnosisItem] = Field(default_factory=list)


class PrinterDiagnosisFinding(BaseModel):
    severity: str
    title: str
    cause: str
    evidence: str
    suggestion: str


class PrinterDiagnosisOut(BaseModel):
    printer_id: int
    printer_name: str
    generated_at: str
    sections: list[PrinterDiagnosisSection] = Field(default_factory=list)
    findings: list[PrinterDiagnosisFinding] = Field(default_factory=list)
    summary: str


class PrinterAiFindingOut(BaseModel):
    title: str
    detail: str
    severity: str


class PrinterOidSuggestionOut(BaseModel):
    key: str
    oid: str
    reason: str
    confidence: str
    verified: bool = False
    value: str | None = None


class PrinterOidProbeRowOut(BaseModel):
    key: str
    label: str
    oid: str
    value: str | None
    ok: bool
    overridden: bool


class PrinterOidProbeSnapshotOut(BaseModel):
    generated_at: str
    probes: list[PrinterOidProbeRowOut] = Field(default_factory=list)


class PrinterAiDiagnosisOut(BaseModel):
    printer_id: int
    printer_name: str
    generated_at: str
    source: str
    brand_guess: str
    compatibility_score: int
    summary: str
    findings: list[PrinterAiFindingOut] = Field(default_factory=list)
    oid_suggestions: list[PrinterOidSuggestionOut] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    probe: PrinterOidProbeSnapshotOut


class PrinterOidProbeIn(BaseModel):
    oid: str = Field(min_length=1, max_length=128)


class PrinterOidProbeOut(BaseModel):
    oid: str
    value: str | None
    ok: bool
    probed_at: str


class PrinterOidApplyIn(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    oid: str = Field(min_length=1, max_length=128)


class PrinterStatusEventOut(BaseModel):
    id: int
    printer_id: int
    status: str
    status_label: str
    reason: str | None
    total_pages: int
    source: str
    occurred_at: str


class PrinterFaultEpisodeOut(BaseModel):
    started_at: str
    ended_at: str | None
    duration_minutes: float | None
    status: str
    status_label: str
    reason: str | None
    ongoing: bool


class PrinterDailyTrendOut(BaseModel):
    date: str
    faults: int
    downtime_minutes: float
    events: int


class PrinterReliabilityStatsOut(BaseModel):
    window_days: int
    window_start: str
    window_end: str
    fault_count: int
    mttr_minutes: float | None
    downtime_minutes: float
    availability_percent: float | None
    fault_rate_per_day: float
    observed_minutes: float
    trend: list[PrinterDailyTrendOut] = Field(default_factory=list)


class PrinterTimelineOut(BaseModel):
    printer_id: int
    printer_name: str
    events: list[PrinterStatusEventOut] = Field(default_factory=list)
    episodes: list[PrinterFaultEpisodeOut] = Field(default_factory=list)
    stats: PrinterReliabilityStatsOut


class PrinterReliabilityItemOut(BaseModel):
    printer_id: int
    printer_name: str
    ip: str
    status: str
    stats: PrinterReliabilityStatsOut


class PrinterReliabilitySummaryOut(BaseModel):
    printer_count: int
    fault_count: int
    downtime_minutes: float
    mttr_minutes: float | None
    availability_percent: float | None


class PrinterReliabilityOverviewOut(BaseModel):
    days: int
    items: list[PrinterReliabilityItemOut] = Field(default_factory=list)
    summary: PrinterReliabilitySummaryOut
    trend: list[PrinterDailyTrendOut] = Field(default_factory=list)


class PrinterInspectionOut(_OrmModel):
    id: int
    trigger: str
    total: int
    online: int
    printing: int
    error: int
    offline: int
    unknown: int
    low_toner: int
    started_at: str
    finished_at: str
    summary: str | None
    details: list[dict] = Field(default_factory=list)


class PrinterAlertOut(_OrmModel):
    id: int
    printer_id: int
    alert_key: str
    level: str
    message: str
    count: int
    confirmations: int = 0
    pending_since: str | None = None
    first_at: str | None
    last_at: str | None
    pushed_at: str | None
    resolved_at: str | None
    printer_name: str | None = None


class PrinterAlertSettingIn(BaseModel):
    enabled: bool = False
    webhook_type: str = Field(default="wecom", pattern="^(wecom|dingtalk)$")
    webhook_url: str | None = Field(default=None, max_length=512)
    dedup_minutes: int = Field(default=30, ge=1, le=1440)
    timeout_seconds: float = Field(default=5.0, ge=1, le=60)
    require_confirmations: int = Field(default=2, ge=1, le=5)

    @field_validator("webhook_url")
    @classmethod
    def check_webhook(cls, value: str | None) -> str | None:
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("Webhook 地址必须以 http:// 或 https:// 开头")
        return value


class PrinterAlertSettingOut(_OrmModel):
    id: int
    enabled: bool
    webhook_type: str
    webhook_url: str | None
    dedup_minutes: int
    timeout_seconds: float
    require_confirmations: int = 2


class ConsumableIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: str = Field(default="toner", max_length=32)
    model_no: str | None = Field(default=None, max_length=128)
    capacity_pages: int | None = Field(default=None, ge=1)
    life_percent: int | None = Field(default=None, ge=0, le=100)
    notes: str | None = None


class ConsumableOut(_OrmModel):
    id: int
    printer_id: int
    name: str
    kind: str
    model_no: str | None
    capacity_pages: int | None
    life_percent: int | None
    notes: str | None


class ConsumableChangeIn(BaseModel):
    consumable_id: int | None = None
    consumable_name: str = Field(min_length=1, max_length=128)
    pages_at_change: int = Field(default=0, ge=0)
    quantity: int = Field(default=1, ge=1)
    unit_cost: float = Field(default=0.0, ge=0)
    changed_at: str | None = Field(default=None, max_length=64)
    operator: str | None = Field(default=None, max_length=64)
    notes: str | None = None


class ConsumableChangeOut(_OrmModel):
    id: int
    printer_id: int
    consumable_id: int | None
    consumable_name: str
    pages_at_change: int
    quantity: int
    unit_cost: float
    changed_at: str | None
    operator: str | None
    notes: str | None
    created_at: datetime


class PrinterCostOut(BaseModel):
    printer_id: int
    printer_name: str
    total_pages: int
    consumable_cost: float
    cost_per_page: float | None
    change_count: int
    changes: list[ConsumableChangeOut] = Field(default_factory=list)


class DriverOut(_OrmModel):
    id: int
    name: str
    brand: str
    model: str | None
    os_type: str
    version: str | None
    file_name: str
    file_size: int
    notes: str | None


class DriverBindIn(BaseModel):
    driver_id: int | None


class TestPrintOut(_OrmModel):
    id: int
    printer_id: int
    status: str
    message: str | None
    pages_before: int
    pages_after: int | None
    status_after: str | None
    started_at: str | None
    finished_at: str | None


class RemoteResultOut(BaseModel):
    ok: bool
    message: str
    detail: str | None = None


class PrinterJobOut(BaseModel):
    job_id: int | None = None
    name: str
    state: str
    state_code: int | None = None
    reasons: str | None = None
    pages: int | None = None
    size_kb: int | None = None
    user: str | None = None
    created_at: str | None = None


class PrinterStateOut(BaseModel):
    printer_name: str = ""
    printer_state: int | None = None
    printer_state_text: str | None = None
    queued_count: int | None = None
    accepting_jobs: bool | None = None
    warnings: str = ""


class PrinterQueueOut(BaseModel):
    printer_id: int
    supported: bool
    message: str
    endpoint: str | None = None
    jobs: list[PrinterJobOut] = Field(default_factory=list)
    printer: PrinterStateOut = Field(default_factory=PrinterStateOut)
    queried_at: str
