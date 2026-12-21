"""网络工具 API 的 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ToolKind = Literal["ping", "traceroute", "tcp_port", "dns", "http"]


class ToolRunRequest(BaseModel):
    """一次网络测试请求；targets 既支持单个目标，也支持批量目标。"""

    kind: ToolKind
    targets: list[str] = Field(min_length=1, max_length=200)
    name: str | None = Field(default=None, max_length=128)
    port: int | None = Field(default=None, ge=1, le=65535)
    timeout: int = Field(default=5, ge=1, le=60)
    count: int = Field(default=4, ge=1, le=10)
    http_method: Literal["GET", "HEAD"] = "GET"

    @field_validator("targets")
    @classmethod
    def normalize_targets(cls, value: list[str]) -> list[str]:
        targets: list[str] = []
        seen: set[str] = set()
        for raw in value:
            target = str(raw).strip()
            if not target or target in seen:
                continue
            seen.add(target)
            targets.append(target)
        if not targets:
            raise ValueError("目标不能为空")
        return targets

    @model_validator(mode="after")
    def validate_targets(self) -> ToolRunRequest:
        if self.kind == "tcp_port" and self.port is None:
            raise ValueError("TCP 端口测试必须指定端口")
        if self.kind == "http":
            for target in self.targets:
                parsed = urlparse(target)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    raise ValueError("HTTP 测试目标必须是 http:// 或 https:// 开头的完整 URL")
        return self


class ToolTypeOut(BaseModel):
    code: ToolKind
    label: str
    description: str
    needs_port: bool
    target_hint: str


class ToolResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    target: str
    status: str
    summary: str | None
    detail: str | None
    latency_ms: float | None
    error: str | None
    probed_at: str
    created_at: datetime | None = None


class ToolTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: ToolKind
    status: str
    total: int
    succeeded: int
    failed: int
    targets: list[str]
    options: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    results: list[ToolResultOut] = Field(default_factory=list)


class ToolTaskListOut(BaseModel):
    total: int
    items: list[ToolTaskOut]


class ToolBatchDeleteRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


class ToolBatchDeleteResult(BaseModel):
    deleted: int
    missing: list[int] = Field(default_factory=list)


__all__ = [
    "ToolBatchDeleteRequest",
    "ToolBatchDeleteResult",
    "ToolKind",
    "ToolResultOut",
    "ToolRunRequest",
    "ToolTaskListOut",
    "ToolTaskOut",
    "ToolTypeOut",
]
