"""室内平面图相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 图形元素类型与单元素最多点数，防止异常数据撑爆图纸
ELEMENT_KINDS = {"wall", "polyline", "room", "text", "marker"}
MAX_ELEMENTS = 2000
MAX_POINTS = 200


class FloorPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    site_id: int | None
    width: int
    height: int
    grid_size: int
    meters_per_grid: float
    background_path: str | None
    background_opacity: float
    elements: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FloorPlanCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    site_id: int | None = None
    width: int = Field(default=1000, ge=400, le=8000)
    height: int = Field(default=700, ge=300, le=8000)
    grid_size: int = Field(default=20, ge=5, le=200)
    meters_per_grid: float = Field(default=0.5, gt=0, le=100)


class FloorPlanUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    site_id: int | None = None
    grid_size: int | None = Field(default=None, ge=5, le=200)
    meters_per_grid: float | None = Field(default=None, gt=0, le=100)
    background_opacity: float | None = Field(default=None, ge=0, le=1)


class DrawingUpdate(BaseModel):
    """整张图纸保存：前端把全部图形元素一次性提交。"""

    elements: list[dict[str, Any]] = Field(default_factory=list)
    width: int | None = Field(default=None, ge=400, le=8000)
    height: int | None = Field(default=None, ge=300, le=8000)

    @field_validator("elements")
    @classmethod
    def check_elements(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if len(value) > MAX_ELEMENTS:
            raise ValueError(f"图形元素不能超过 {MAX_ELEMENTS} 个")
        for element in value:
            if element.get("kind") not in ELEMENT_KINDS:
                raise ValueError(f"不支持的图形类型：{element.get('kind')}")
            points = element.get("points") or []
            if not isinstance(points, list) or len(points) > MAX_POINTS:
                raise ValueError("图形点数不合法")
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError("图形坐标必须是 [x, y]")
                if any(not isinstance(v, (int, float)) for v in point):
                    raise ValueError("图形坐标必须是数字")
            device_id = element.get("deviceId")
            if device_id is not None and (
                isinstance(device_id, bool) or not isinstance(device_id, int) or device_id <= 0
            ):
                raise ValueError("关联设备 ID 不合法")
            printer_id = element.get("printerId")
            if printer_id is not None and (
                isinstance(printer_id, bool) or not isinstance(printer_id, int) or printer_id <= 0
            ):
                raise ValueError("关联打印机 ID 不合法")
            if device_id is not None and printer_id is not None:
                raise ValueError("点位不能同时关联设备和打印机")
            icon = element.get("icon")
            if icon is not None and (
                not isinstance(icon, str) or "\\" in icon or ".." in icon.split("/")
            ):
                raise ValueError("图标路径不合法")
        return value


class BackgroundOut(BaseModel):
    path: str
    url: str
