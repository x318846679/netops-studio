"""SSH 远程运维相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CredentialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: int
    device_name: str | None = None
    name: str
    username: str
    auth_type: str
    protocol: str = "ssh"
    port: int
    priority: int
    enabled: bool
    key_source: str
    has_secret: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CredentialCreate(BaseModel):
    device_id: int
    name: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    secret: str = Field(min_length=1, max_length=2048)
    auth_type: Literal["password"] = "password"
    protocol: Literal["ssh", "telnet"] = "ssh"
    port: int = Field(default=22, ge=1, le=65535)
    priority: int = Field(default=100, ge=0, le=10000)
    enabled: bool = True

    @model_validator(mode="after")
    def check_protocol_port(self):
        # 未显式指定端口时，telnet 默认 23、ssh 默认 22
        if "port" not in self.model_fields_set:
            self.port = 23 if self.protocol == "telnet" else 22
        return self


class CredentialUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    username: str | None = Field(default=None, min_length=1, max_length=128)
    secret: str | None = Field(default=None, min_length=1, max_length=2048)
    auth_type: Literal["password"] | None = None
    protocol: Literal["ssh", "telnet"] | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    priority: int | None = Field(default=None, ge=0, le=10000)
    enabled: bool | None = None


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: int
    device_name: str | None = None
    user_id: int
    username: str | None = None
    protocol: str
    status: str
    remote_addr: str | None = None
    connected_at: datetime | None = None
    disconnected_at: datetime | None = None
    created_at: datetime | None = None


class SessionCreate(BaseModel):
    credential_id: int
    host: str | None = Field(default=None, max_length=255)


class CommandCreate(BaseModel):
    command: str = Field(min_length=1, max_length=4000)
    timeout: int = Field(default=30, ge=1, le=120)


class CommandOut(BaseModel):
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int
