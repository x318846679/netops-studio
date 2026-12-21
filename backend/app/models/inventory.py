"""IT 物资出入库管理模型：仓库 / 库位 / 物料分类 / 物料主数据 / 库存单元 / 出入库流水 / 领用单 / 借用单 / 盘点单。

设计参考全球专业实践：
- **仓库—库位两级库存结构**（SAP EWM / Oracle WMS / ServiceNow Inventory）：物资不直接挂在仓库上，而是落到具体库位
  （货位），支持 A 区 / 货架 / 层级定位，是仓储系统的通行做法。
- **物料主数据与库存单元分离**（ISO 55000 资产管理 / Oracle Item Master）：`materials` 描述"这是什么"（可复用主数据），
  `inventory_units` 描述"这是哪一个"（序列号级实物）。网络设备、服务器等高价值资产一物一码，耗材按数量管理。
- **不可变流水台账**（Stock Ledger / Movement Log）：库存数量永不直接改写，只能由出入库流水（`stock_movements`）
  推导得出。这是 ERP 与 WMS 的共同底线，保证任何时点的库存都可回溯到每一笔业务单据。
- **ABC 分类 + 周期盘点**（帕累托法则）：按年消耗金额划分 A/B/C 类，A 类高频盘点、C 类低频，降低盘点成本。
- **再订货点（ROP）**（EOQ / 库存理论）：安全库存 + 提前期需求，超过再订货点触发补货建议。
- **借用与归还**（ITIL 资产借用 / ServiceNow CMDB）：设备外借需记录借用人、应还日期与逾期状态。
- **移动加权平均成本**（Moving Weighted Average）：库存估值随入库成本滚动重算，符合企业财务核算惯例。
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class Warehouse(Base, TimestampMixin):
    """仓库：物资存储的一级容器，可关联现有站点（Site）便于按地理位置检索。"""

    __tablename__ = "inventory_warehouses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    manager: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    locations: Mapped[list["StorageLocation"]] = relationship(
        back_populates="warehouse", cascade="all, delete-orphan", lazy="selectin"
    )


class StorageLocation(Base, TimestampMixin):
    """库位（货位）：仓库下的具体存放位置，物资实际落位的最小单位。

    对标 SAP EWM 的 Storage Bin，支持分区（zone）与货架（rack）两级定位；
    容量上限用于超容拦截，避免"账面有货、实际放不下"。
    """

    __tablename__ = "inventory_storage_locations"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_inv_location_wh_code"),
        Index("ix_inv_location_wh", "warehouse_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_warehouses.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    zone: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    rack: Mapped[str | None] = mapped_column(String(32), nullable=True)
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="容量上限（件），空表示不限")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    warehouse: Mapped["Warehouse"] = relationship(back_populates="locations")


class MaterialCategory(Base, TimestampMixin):
    """物料分类：树形分类主数据（自引用 parent_id），支持"网络设备 > 交换机 > 接入交换机"式层级。

    不使用 JSON 标签代替分类——分类需要唯一编码、层级与统计能力。
    """

    __tablename__ = "inventory_material_categories"
    __table_args__ = (
        Index("ix_inv_category_parent", "parent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_material_categories.id", ondelete="SET NULL"), nullable=True
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    children: Mapped[list["MaterialCategory"]] = relationship(
        back_populates="parent", cascade="all, delete", foreign_keys=[parent_id]
    )
    parent: Mapped["MaterialCategory | None"] = relationship(
        back_populates="children", remote_side=[id], foreign_keys=[parent_id]
    )
    materials: Mapped[list["Material"]] = relationship(
        back_populates="category", lazy="selectin"
    )


class Material(Base, TimestampMixin):
    """物料主数据：描述"这是什么"，与具体实物（库存单元）分离。

    关键字段对应全球库存管理通行做法：
    - `is_serialized`：是否序列号管理（设备/服务器一物一码，耗材按数量）
    - `safety_stock` / `reorder_point` / `max_stock`：安全库存与再订货点（ROP）
    - `abc_class`：帕累托 ABC 分类，决定盘点频次与管控强度
    - `unit_price` / `latest_cost`：标准价与移动加权平均成本
    - `warranty_months`：保修期月数，到期前可提前预警
    """

    __tablename__ = "inventory_materials"
    __table_args__ = (
        Index("ix_inv_material_category", "category_id"),
        Index("ix_inv_material_abc", "abc_class"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="物料编码 SKU")
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_material_categories.id", ondelete="SET NULL"), nullable=True
    )
    spec: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="规格型号")
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="台")
    vendor: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True, comment="型号")
    is_serialized: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否序列号管理（一物一码）"
    )
    safety_stock: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="安全库存下限（低于则告警）"
    )
    reorder_point: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="再订货点（低于则建议补货）"
    )
    max_stock: Mapped[float] = mapped_column(Float, nullable=False, default=0, comment="最大库存（超储告警）")
    abc_class: Mapped[str] = mapped_column(
        String(8), nullable=False, default="C", comment="ABC 分类：A 高值高频 / B 一般 / C 低值低频"
    )
    unit_price: Mapped[float] = mapped_column(Float, nullable=False, default=0, comment="标准单价")
    latest_cost: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="移动加权平均成本（随入库滚动重算）"
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    lead_time_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, comment="采购提前期（天），用于提前期需求计算"
    )
    warranty_months: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    min_stock: Mapped[float] = mapped_column(Float, nullable=False, default=0, comment="最低库存（低于则禁止出库）")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    category: Mapped["MaterialCategory | None"] = relationship(back_populates="materials")
    units: Mapped[list["InventoryUnit"]] = relationship(
        back_populates="material", cascade="all, delete-orphan", lazy="selectin"
    )


class InventoryUnit(Base, TimestampMixin):
    """库存单元：序列号级实物（一物一码）。

    仅当物料 `is_serialized=True` 时使用。设备入库即建单元，出库领用时更新状态。
    `device_id` 与既有设备资产表建立单向关联：设备领用上架后可回指已登记设备，
    但不改动 `devices` 表结构，避免污染其"可达状态"语义。
    """

    __tablename__ = "inventory_units"
    __table_args__ = (
        UniqueConstraint("material_id", "serial_no", name="uq_inv_unit_material_serial"),
        Index("ix_inv_unit_material_status", "material_id", "status"),
        Index("ix_inv_unit_location", "location_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    material_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_materials.id", ondelete="CASCADE"), nullable=False
    )
    serial_no: Mapped[str] = mapped_column(String(128), nullable=False, comment="序列号")
    asset_no: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True, comment="资产编号")
    warehouse_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_warehouses.id", ondelete="SET NULL"), nullable=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_storage_locations.id", ondelete="SET NULL"), nullable=True
    )
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, comment="关联已登记设备（领用上架后回指）"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="in_stock", index=True,
        comment="库存状态：in_stock 在库 / lent 已借出 / deployed 已发放 / repair 维修中 / scrapped 已报废",
    )
    condition: Mapped[str] = mapped_column(
        String(16), nullable=False, default="new", comment="成色：new 全新 / good 良好 / fair 一般 / damaged 待修"
    )
    inbound_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    warranty_expire_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    location_text: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="位置快照（冗余，便于展示）")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    material: Mapped["Material"] = relationship(back_populates="units")


class StockMovement(Base, TimestampMixin):
    """出入库流水（不可变台账）：库存数量的唯一变更来源。

    采用「单据 + 行项」模型：一张单据（`doc_no`）可含多条流水行，
    `movement_type` 记录业务动作，`direction` 记录数量增减方向。
    任何时点库存 = 入库累计 - 出库累计，恒可回溯到具体单据。
    """

    __tablename__ = "inventory_stock_movements"
    __table_args__ = (
        Index("ix_inv_move_material_time", "material_id", "occurred_at"),
        Index("ix_inv_move_doc", "doc_no"),
        Index("ix_inv_move_type", "movement_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True, comment="单据号")
    movement_type: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True,
        comment="业务类型：purchase_in 采购入库 / return_in 退料入库 / issue_out 领用出库 / "
                "loan_out 借出 / loan_return 归还 / scrap_out 报废出库 / adjust 盘点调整 / "
                "transfer_in 调拨入库 / transfer_out 调拨出库",
    )
    direction: Mapped[str] = mapped_column(String(8), nullable=False, comment="方向：in 入 / out 出")
    material_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_materials.id", ondelete="CASCADE"), nullable=False
    )
    unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_units.id", ondelete="SET NULL"), nullable=True, comment="序列号单元（仅一物一码物料）"
    )
    warehouse_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_warehouses.id", ondelete="SET NULL"), nullable=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_storage_locations.id", ondelete="SET NULL"), nullable=True
    )
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    amount: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    handler: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="经办人")
    receiver: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="领用人 / 借用人")
    department: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="业务发生时间")
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="关联单据类型")
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="关联单据 ID")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class StockRequisition(Base, TimestampMixin):
    """领用单：物资领用申请与审批流。

    对标 ServiceNow Request / Oracle Purchase Requisition 的申请-审批-发放三段式：
    `draft` 草稿 → `submitted` 待审批 → `approved` 已批准 → `issued` 已发放，
    任一环节可 `rejected` 驳回或 `cancelled` 取消。
    """

    __tablename__ = "inventory_requisitions"
    __table_args__ = (
        Index("ix_inv_req_status", "status"),
        Index("ix_inv_req_requester", "requester"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    material_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_materials.id", ondelete="CASCADE"), nullable=False
    )
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    requester: Mapped[str] = mapped_column(String(64), nullable=False)
    department: Mapped[str | None] = mapped_column(String(64), nullable=True)
    purpose: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="用途")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", index=True,
        comment="状态：draft 草稿 / submitted 待审批 / approved 已批准 / issued 已发放 / rejected 已驳回 / cancelled 已取消",
    )
    approver: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    warehouse_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_warehouses.id", ondelete="SET NULL"), nullable=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_storage_locations.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class StockLoan(Base, TimestampMixin):
    """借用单：设备外借与归还，逾期自动识别。

    对标 ServiceNow CMDB 的 Assignment 概念：借出时记录借用人、应还日期；
    超期未归还标记 `overdue`，并可关联工单跟踪维修。
    """

    __tablename__ = "inventory_loans"
    __table_args__ = (
        Index("ix_inv_loan_status", "status"),
        Index("ix_inv_loan_due", "due_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    material_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_materials.id", ondelete="CASCADE"), nullable=False
    )
    unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_units.id", ondelete="SET NULL"), nullable=True
    )
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    borrower: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    department: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", index=True,
        comment="状态：active 借出中 / returned 已归还 / overdue 已逾期 / lost 已遗失",
    )
    loaned_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="应还时间")
    returned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approver: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 借出时所在库位，归还时回冲入库到同一位置
    loaned_location_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_storage_locations.id", ondelete="SET NULL"), nullable=True
    )


class Stocktake(Base, TimestampMixin):
    """盘点单：周期盘点与全盘任务。

    对标 WMS 的 Cycle Count：按 ABC 分类驱动盘点频次（A 类月盘 / B 类季盘 / C 类半年盘）。
    `scope` 支持全仓盘点或按分类/物料范围盘点；`status` 记录盘点生命周期。
    """

    __tablename__ = "inventory_stocktakes"
    __table_args__ = (
        Index("ix_inv_stocktake_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    scope: Mapped[str] = mapped_column(
        String(32), nullable=False, default="all",
        comment="盘点范围：all 全仓 / category 按分类 / material 按物料 / location 按库位",
    )
    scope_value: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="范围取值（分类编码/物料编码/库位编码）")
    warehouse_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_warehouses.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", index=True,
        comment="状态：draft 草稿 / counting 盘点中 / completed 已完成 / cancelled 已取消",
    )
    counted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    diff_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class StocktakeLine(Base, TimestampMixin):
    """盘点明细：逐物料记录账面数与实盘数。

    差异调整遵循 WMS 惯例——盘盈生成 `adjust` 入库流水、盘亏生成 `adjust` 出库流水，
    保证账面与实物最终一致，且调整全过程可审计。
    """

    __tablename__ = "inventory_stocktake_lines"
    __table_args__ = (
        UniqueConstraint("stocktake_id", "material_id", "location_id", name="uq_inv_take_line"),
        Index("ix_inv_take_line_stocktake", "stocktake_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stocktake_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_stocktakes.id", ondelete="CASCADE"), nullable=False
    )
    material_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_materials.id", ondelete="CASCADE"), nullable=False
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_storage_locations.id", ondelete="SET NULL"), nullable=True
    )
    book_quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0, comment="账面数量")
    counted_quantity: Mapped[float | None] = mapped_column(Float, nullable=True, comment="实盘数量（未盘为空）")
    diff_quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0, comment="差异数量")
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)


__all__ = [
    "Warehouse",
    "StorageLocation",
    "MaterialCategory",
    "Material",
    "InventoryUnit",
    "StockMovement",
    "StockRequisition",
    "StockLoan",
    "Stocktake",
    "StocktakeLine",
]
