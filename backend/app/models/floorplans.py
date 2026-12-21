"""室内平面图（简易 CAD 图纸）模型。"""
from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class FloorPlan(Base, TimestampMixin):
    """一张室内平面图：网格参数 + 背景图 + 图形元素列表（整体保存）。"""

    __tablename__ = "floor_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )
    # 图纸逻辑尺寸（SVG 用户坐标）
    width: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=700, nullable=False)
    grid_size: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    # 每格代表的实际米数，用于自动尺寸标注
    meters_per_grid: Mapped[float] = mapped_column(default=0.5, nullable=False)
    # 背景图仅存文件名，由 /floorplans 静态目录提供
    background_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    background_opacity: Mapped[float] = mapped_column(default=0.35, nullable=False)
    # 图形元素：wall/polyline/room/text/marker 的 JSON 数组
    elements: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
