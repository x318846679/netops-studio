"""AI 助手相关 Pydantic 模型。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

AiModule = Literal[
    "general", "dashboard", "devices", "topology", "ipam",
    "links", "racks", "remote", "backups", "inventory", "tasks",
]


class AiConfigOut(BaseModel):
    enabled: bool
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    timeout_seconds: int
    has_api_key: bool
    api_key_source: str | None = None


class AiConfigUpdate(BaseModel):
    enabled: bool | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=8192)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)

    @field_validator("base_url")
    @classmethod
    def normalize_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().rstrip("/")
        if not normalized.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        return normalized

    @field_validator("model")
    @classmethod
    def normalize_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("模型名称不能为空")
        return normalized

    @field_validator("api_key")
    @classmethod
    def normalize_api_key(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class AiChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    module: AiModule = "general"
    context_id: int | None = None
    allow_write: bool = True


class AiOperationOut(BaseModel):
    tool: str
    resource: str
    action: str
    status: Literal["success", "error"]
    summary: str
    target_id: int | None = None
    error: str | None = None


class AiSuggestionOut(BaseModel):
    module: AiModule
    label: str
    question: str


class AiSuggestionList(BaseModel):
    items: list[AiSuggestionOut]


class AiChatOut(BaseModel):
    answer: str
    module: AiModule
    model: str
    context_summary: str
    usage: dict[str, Any] | None = None
    operations: list[AiOperationOut] = Field(default_factory=list)
