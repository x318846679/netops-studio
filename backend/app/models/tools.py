"""网络工具任务与结果模型。

每次测试（单次或批量）落一条任务记录，每个目标单独落一条结果记录，
便于按任务追溯，也便于前端按目标展示失败隔离后的明细。
"""
from __future__ import annotations

from sqlalchemy import Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class NetworkToolTask(Base, TimestampMixin):
    """一次网络工具测试任务。"""

    __tablename__ = "network_tool_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 任务名称（用户自定义或自动生成）
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    #: 工具类型：ping / traceroute / tcp_port / dns / http
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    #: 目标清单（JSON 字符串）
    targets: Mapped[str] = mapped_column(Text, nullable=False)
    #: 工具参数（JSON 字符串：port / timeout / count / http_method）
    options: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 状态：running / success / partial / failed
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False, index=True)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    results: Mapped[list[NetworkToolResult]] = relationship(
        back_populates="task", cascade="all, delete-orphan",
        order_by="NetworkToolResult.id",
    )


class NetworkToolResult(Base, TimestampMixin):
    """单个目标的测试结果。"""

    __tablename__ = "network_tool_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("network_tool_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    #: success / failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: 命令输出 / HTTP 响应头 / 解析出的地址等，截断后保存
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    probed_at: Mapped[str] = mapped_column(String(64), nullable=False)

    task: Mapped[NetworkToolTask] = relationship(back_populates="results")


__all__ = ["NetworkToolTask", "NetworkToolResult"]
