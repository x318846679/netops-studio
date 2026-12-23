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


#: 简短凭据默认端口：SSH / Telnet 走在线 CLI，RDP / VNC 走 H5 图形会话
CREDENTIAL_PORTS = {"ssh": 22, "telnet": 23, "rdp": 3389, "vnc": 5900}
#: 图形会话协议（经 guacamole H5 网关）
GRAPHICAL_PROTOCOLS = frozenset({"rdp", "vnc"})


class CredentialCreate(BaseModel):
    device_id: int
    name: str = Field(min_length=1, max_length=128)
    #: VNC 通常只有密码没有账号；RDP / SSH / Telnet 必须填写用户名
    username: str = Field(default="", max_length=128)
    #: VNC 必须填写密码；RDP 可留空密码（例如无密码 RDP），SSH / Telnet 必须填写
    secret: str | None = Field(default=None, max_length=2048)
    auth_type: Literal["password"] = "password"
    protocol: Literal["ssh", "telnet", "rdp", "vnc"] = "ssh"
    port: int = Field(default=22, ge=1, le=65535)
    priority: int = Field(default=100, ge=0, le=10000)
    enabled: bool = True

    @model_validator(mode="after")
    def check_protocol_port(self):
        # 未显式指定端口时按协议取默认值
        if "port" not in self.model_fields_set:
            self.port = CREDENTIAL_PORTS.get(self.protocol, 22)
        if self.protocol == "vnc":
            if not (self.secret or "").strip():
                raise ValueError("VNC 凭据必须填写密码")
        elif self.protocol == "rdp":
            if not self.username.strip():
                raise ValueError("RDP 凭据必须填写用户名")
        else:
            if not self.username.strip():
                raise ValueError("SSH / Telnet 凭据必须填写用户名")
            if not (self.secret or "").strip():
                raise ValueError("SSH / Telnet 凭据必须填写密码")
        return self


class CredentialUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    username: str | None = Field(default=None, min_length=1, max_length=128)
    #: 不传或 None 表示不修改密码；显式传空字符串表示清空密码（RDP / VNC 无密码）
    secret: str | None = Field(default=None, max_length=2048)
    auth_type: Literal["password"] | None = None
    protocol: Literal["ssh", "telnet", "rdp", "vnc"] | None = None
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


class GraphicalSessionCreate(BaseModel):
    """从远程运维凭据发起 H5 图形会话（RDP / VNC）。"""

    credential_id: int
    width: int = Field(default=1280, ge=320, le=4096)
    height: int = Field(default=800, ge=240, le=4096)
    dpi: int = Field(default=96, ge=72, le=240)


class GraphicalSessionOut(BaseModel):
    """H5 图形会话：加密票据、网关 WebSocket 地址与目标。"""

    token: str
    ws_url: str
    target: str
    protocol: str
