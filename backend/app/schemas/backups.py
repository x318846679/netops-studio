"""配置备份与信息采集相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BackupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: int
    device_name: str | None = None
    version: int
    config_text: str
    config_hash: str
    collected_at: str | None = None
    source: str
    notes: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class BackupCreate(BaseModel):
    device_id: int
    config_text: str = Field(min_length=1, max_length=200000)
    notes: str | None = Field(default=None, max_length=500)


class BackupCollect(BaseModel):
    device_id: int
    credential_id: int
    command: str | None = Field(default=None, max_length=512)
    notes: str | None = Field(default=None, max_length=500)


class BackupDiffOut(BaseModel):
    left_id: int
    right_id: int
    left_version: int
    right_version: int
    diff: str


class CollectionTargetOut(BaseModel):
    """批量采集中单台设备的执行结果。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    device_id: int
    device_name: str | None = None
    credential_id: int | None = None
    status: str
    error: str | None = None
    summary: str | None = None
    command: str | None = None


class CollectionTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    task_type: str
    device_id: int | None = None
    device_name: str | None = None
    credential_id: int | None = None
    command: str | None = None
    status: str
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    created_at: datetime | None = None
    # 批量采集的设备清单与每台设备的执行明细
    device_ids: list[int] = Field(default_factory=list)
    targets: list[CollectionTargetOut] = Field(default_factory=list)


class CollectionTaskCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    task_type: Literal["config", "ip_conflict", "interface_status", "discovery"]
    # 单设备：填 device_id + credential_id；批量：填 device_ids + credential_ids
    device_id: int | None = None
    credential_id: int | None = None
    device_ids: list[int] = Field(default_factory=list, max_length=200)
    credential_ids: list[int] = Field(default_factory=list, max_length=200)
    command: str | None = Field(default=None, max_length=512)
    params: dict[str, Any] | None = None

    @model_validator(mode="after")
    def check_devices(self):
        if not self.device_id and not self.device_ids:
            raise ValueError("请至少指定一台设备")
        if self.device_id and self.device_ids:
            raise ValueError("单台设备采集与批量采集不能同时指定")
        if self.device_ids and len(self.device_ids) != len(set(self.device_ids)):
            raise ValueError("设备清单中存在重复设备")
        if self.credential_ids and len(self.credential_ids) != len(self.device_ids):
            raise ValueError("凭据数量必须与设备数量一致")
        return self


class CollectionResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    device_id: int | None = None
    device_name: str | None = None
    result_type: str
    summary: str | None = None
    payload: str
    created_at: datetime | None = None


class IpConflictOut(BaseModel):
    task_id: int
    device_id: int | None = None
    ip: str
    macs: list[str]
    kind: str
    detail: str
    detected_at: str | None = None


# ---------- 站点共享目录备份 ----------

class SiteBackupConfigOut(BaseModel):
    """站点共享目录配置；凭据只暴露是否已设置，不返回明文。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    site_id: int
    site_name: str | None = None
    enabled: bool
    scope: str = "full"
    share_path: str
    username: str | None = None
    has_secret: bool = False
    interval_hours: int
    retain_count: int
    last_backup_at: str | None = None
    last_status: str
    last_message: str | None = None


class SiteBackupConfigUpdate(BaseModel):
    """更新共享目录配置；secret 留空表示保持原密码，clear_secret=true 表示清空。"""

    enabled: bool | None = None
    scope: str | None = Field(default=None, pattern="^(database|full|device_config)$")
    share_path: str | None = Field(default=None, max_length=512)
    username: str | None = Field(default=None, max_length=255)
    secret: str | None = Field(default=None, max_length=512)
    clear_secret: bool = False
    interval_hours: int | None = Field(default=None, ge=1, le=720)
    retain_count: int | None = Field(default=None, ge=1, le=100)


class BackupRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    site_id: int | None = None
    site_name: str | None = None
    kind: str
    scope: str = "database"
    location: str
    status: str
    file_name: str
    file_path: str
    size_bytes: int
    sha256: str | None = None
    message: str | None = None
    created_at: datetime | None = None


class BackupRunRequest(BaseModel):
    """立即备份请求；不传 scope 时使用站点配置的默认类型。"""

    scope: Literal["database", "full", "device_config"] | None = None


class BackupRunOut(BaseModel):
    """一次备份的结果：本地快照/归档 + 共享目录副本分别有记录。"""

    local_record_id: int
    remote_record_id: int | None = None
    scope: str = "database"
    file_name: str
    file_path: str
    size_bytes: int
    sha256: str | None = None
    message: str | None = None


class RestoreRequest(BaseModel):
    record_id: int
    confirm: bool = False


class RestoreOut(BaseModel):
    """还原结果与还原前自动保留的现场备份。"""

    record_id: int
    file_name: str
    scope: str = "database"
    restored_at: str
    safety_backup_path: str
    message: str | None = None
