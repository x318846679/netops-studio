"""机房机柜相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# ---------- 机房 ----------

class RoomOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    site_id: int
    name: str
    code: str | None
    description: str | None
    site_name: str | None = None
    rack_count: int = 0


class RoomCreate(BaseModel):
    site_id: int
    name: str = Field(min_length=1, max_length=128)
    code: str | None = None
    description: str | None = None


class RoomUpdate(BaseModel):
    name: str | None = None
    code: str | None = None
    description: str | None = None


# ---------- 机柜 ----------

class RackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    room_id: int
    name: str
    code: str | None
    total_u: int
    width_mm: int | None
    depth_mm: int | None
    max_weight_kg: float | None
    notes: str | None
    room_name: str | None = None
    site_id: int | None = None
    site_name: str | None = None
    installed_u: int = 0
    free_u: int = 0
    utilization: float = 0.0
    device_count: int = 0


class RackCreate(BaseModel):
    room_id: int
    name: str = Field(min_length=1, max_length=128)
    code: str | None = None
    total_u: int = Field(default=42, ge=1, le=100)
    width_mm: int | None = None
    depth_mm: int | None = None
    max_weight_kg: float | None = None
    notes: str | None = None


class RackUpdate(BaseModel):
    name: str | None = None
    code: str | None = None
    total_u: int | None = Field(default=None, ge=1, le=100)
    width_mm: int | None = None
    depth_mm: int | None = None
    max_weight_kg: float | None = None
    notes: str | None = None


class RackUnitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rack_id: int
    position: int
    front_occupied: bool
    rear_occupied: bool
    device_id: int | None = None
    device_name: str | None = None
    installation_id: int | None = None


class RackView(BaseModel):
    """机柜 42U 可视化视图。"""
    rack: RackOut
    units: list[RackUnitOut]


# ---------- 上架 ----------

class InstallationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: int
    rack_id: int
    start_u: int
    height_u: int
    face: str
    power_feed: str | None
    notes: str | None
    device_name: str | None = None
    device_ip: str | None = None
    device_type: str | None = None
    icon_path: str | None = None


class InstallationCreate(BaseModel):
    device_id: int
    rack_id: int
    start_u: int = Field(ge=1)
    height_u: int = Field(default=1, ge=1)
    face: str = Field(default="front", pattern=r"^(front|rear)$")
    power_feed: str | None = None
    notes: str | None = None


class InstallationUpdate(BaseModel):
    start_u: int | None = Field(default=None, ge=1)
    height_u: int | None = Field(default=None, ge=1)
    face: str | None = None
    power_feed: str | None = None
    notes: str | None = None


class RackDeleteCheck(BaseModel):
    can_delete: bool
    reasons: list[str] = Field(default_factory=list)


# ---------- PDU ----------

class PowerUnitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rack_id: int
    name: str
    feed: str
    position_u: int | None
    rated_watts: float | None
    notes: str | None
    connections: list["PowerConnectionOut"] = Field(default_factory=list)


class PowerUnitCreate(BaseModel):
    rack_id: int
    name: str = Field(min_length=1, max_length=128)
    feed: str = Field(default="A", pattern=r"^[AB]$")
    position_u: int | None = None
    rated_watts: float | None = None
    notes: str | None = None


class PowerConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: int
    power_unit_id: int
    port_no: str | None
    feed: str
    device_name: str | None = None


class PowerConnectionCreate(BaseModel):
    device_id: int
    power_unit_id: int
    port_no: str | None = None
    feed: str = Field(default="A", pattern=r"^[AB]$")


PowerUnitOut.model_rebuild()
