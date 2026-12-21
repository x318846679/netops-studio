"""IT 物资出入库管理 —— 面向内部 IT 团队自用的轻量版 Pydantic 模型。

设计取舍（简化原则）：
- **只保留真正会用到的字段**：物料编码/名称/分类/规格/单位/单价/最低与安全库存；
- **不做存放位置建模**：内部 IT 自用无需仓库—库位两级结构与容量管控；
- **不做一物一码**：序列号级实物管理交由既有「设备资产」模块承担；
- **不做企业级审批与盘点**：领用即出库，登记即可，无需审批流与周期盘点；
- **库存数量仍由不可变流水推导**，保证任何时点库存可回溯到单据。
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MovementType = Literal["purchase_in", "return_in", "issue_out", "scrap_out"]

# 允许登记的出入库类型（借用相关的 loan_out / loan_return 由借用流程自动产生）
MOVEMENT_TYPES: tuple[str, ...] = ("purchase_in", "return_in", "issue_out", "scrap_out")

# 入库类 / 出库类
INBOUND_TYPES: tuple[str, ...] = ("purchase_in", "return_in")
OUTBOUND_TYPES: tuple[str, ...] = ("issue_out", "scrap_out")

StockStatus = Literal["below_min", "low", "over", "normal"]


# ==================== 物料分类 ====================

class MaterialCategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    parent_id: int | None
    sort_order: int
    enabled: bool
    notes: str | None
    material_count: int = 0


class MaterialCategoryCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    parent_id: int | None = None
    sort_order: int = 0
    enabled: bool = True
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("code")
    @classmethod
    def _clean_code(cls, value: str) -> str:
        code = value.strip().upper()
        if not code:
            raise ValueError("分类编码不能为空")
        return code


class MaterialCategoryUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=64)
    parent_id: int | None = None
    sort_order: int | None = None
    enabled: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)


# ==================== 物料主数据 ====================

class MaterialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    category_id: int | None
    category_name: str | None = None
    spec: str | None
    unit: str
    vendor: str | None
    model_name: str | None
    safety_stock: float
    max_stock: float
    min_stock: float
    unit_price: float
    currency: str
    enabled: bool
    notes: str | None
    created_at: datetime | None = None


class MaterialCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    category_id: int | None = None
    spec: str | None = Field(default=None, max_length=255)
    unit: str = Field(default="台", max_length=16)
    vendor: str | None = Field(default=None, max_length=64)
    model_name: str | None = Field(default=None, max_length=128)
    safety_stock: float = Field(default=0, ge=0)
    max_stock: float = Field(default=0, ge=0)
    min_stock: float = Field(default=0, ge=0)
    unit_price: float = Field(default=0, ge=0)
    currency: str = Field(default="CNY", max_length=8)
    enabled: bool = True
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("code")
    @classmethod
    def _clean_code(cls, value: str) -> str:
        code = value.strip().upper()
        if not code:
            raise ValueError("物料编码不能为空")
        return code


class MaterialUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=128)
    category_id: int | None = None
    spec: str | None = Field(default=None, max_length=255)
    unit: str | None = Field(default=None, max_length=16)
    vendor: str | None = Field(default=None, max_length=64)
    model_name: str | None = Field(default=None, max_length=128)
    safety_stock: float | None = Field(default=None, ge=0)
    max_stock: float | None = Field(default=None, ge=0)
    min_stock: float | None = Field(default=None, ge=0)
    unit_price: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=8)
    enabled: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)


# ==================== 出入库流水 ====================

class StockMovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doc_no: str
    movement_type: str
    direction: str
    material_id: int
    material_code: str | None = None
    material_name: str | None = None
    material_unit: str | None = None
    quantity: float
    unit_price: float
    amount: float
    handler: str | None
    receiver: str | None
    department: str | None
    occurred_at: datetime
    remark: str | None
    created_at: datetime | None = None


class StockMovementCreate(BaseModel):
    material_id: int
    movement_type: MovementType
    quantity: float = Field(gt=0)
    unit_price: float | None = Field(default=None, ge=0)
    handler: str | None = Field(default=None, max_length=64)
    receiver: str | None = Field(default=None, max_length=64)
    department: str | None = Field(default=None, max_length=64)
    occurred_at: datetime | None = None
    remark: str | None = Field(default=None, max_length=2000)


# ==================== 借用 ====================

LoanStatus = Literal["active", "returned", "overdue", "lost"]


class StockLoanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doc_no: str
    material_id: int
    material_code: str | None = None
    material_name: str | None = None
    material_unit: str | None = None
    quantity: float
    borrower: str
    department: str | None
    status: str
    loaned_at: datetime
    due_at: datetime | None
    returned_at: datetime | None
    notes: str | None
    overdue_days: int = 0
    created_at: datetime | None = None


class StockLoanCreate(BaseModel):
    material_id: int
    quantity: float = Field(gt=0)
    borrower: str = Field(min_length=1, max_length=64)
    department: str | None = Field(default=None, max_length=64)
    due_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=2000)


class StockLoanReturn(BaseModel):
    returned_at: datetime | None = None
    remark: str | None = Field(default=None, max_length=2000)


# ==================== 库存查询 ====================

class InventoryStockRow(BaseModel):
    """库存行：按物料聚合（一行一物料），不再按库位拆分。"""

    material_id: int
    material_code: str
    material_name: str
    category_name: str | None = None
    spec: str | None = None
    unit: str
    quantity: float
    unit_price: float
    total_value: float
    min_stock: float
    safety_stock: float
    max_stock: float
    stock_status: str = "normal"
    status_label: str = "正常"


class InventorySummary(BaseModel):
    """库存总览统计。"""

    material_count: int = 0
    total_quantity: float = 0.0
    total_value: float = 0.0
    low_stock_count: int = 0
    over_stock_count: int = 0
    active_loan_count: int = 0
    overdue_loan_count: int = 0
    inbound_count_30d: float = 0.0
    outbound_count_30d: float = 0.0


class InventoryAiParseIn(BaseModel):
    """自然语言登记出入库请求；direction 用于把 AI 限定在入库/出库方向。"""

    text: str = Field(min_length=1, max_length=2000)
    direction: Literal["in", "out"] | None = None


class InventoryAiMovementDraft(BaseModel):
    """AI 解析出的出入库草稿，只供前端审核确认，不直接写库。"""

    movement_type: MovementType | None = None
    material_id: int | None = None
    material_code: str | None = None
    material_name: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    handler: str | None = None
    receiver: str | None = None
    department: str | None = None
    remark: str | None = None
    source: Literal["ai", "rule"] = "rule"
    confidence: float = Field(default=0.0, ge=0, le=1)
    explanation: str = ""


class InventoryAiBulkIn(BaseModel):
    """批量物资清单文本：每行“名称 / 规格 / 数量”。"""

    text: str = Field(min_length=1, max_length=20000)


class InventoryAiBulkItem(BaseModel):
    material_id: int
    material_code: str
    material_name: str
    spec: str | None
    unit: str
    quantity: float
    movement_id: int | None = None
    doc_no: str | None = None
    material_created: bool = False


class InventoryAiBulkResult(BaseModel):
    message: str
    rows: int
    materials_created: int
    materials_reused: int
    movements_created: int
    total_quantity: float
    skipped: int
    items: list[InventoryAiBulkItem] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


__all__ = [
    "MOVEMENT_TYPES", "INBOUND_TYPES", "OUTBOUND_TYPES",
    "MaterialCategoryOut", "MaterialCategoryCreate", "MaterialCategoryUpdate",
    "MaterialOut", "MaterialCreate", "MaterialUpdate",
    "StockMovementOut", "StockMovementCreate",
    "StockLoanOut", "StockLoanCreate", "StockLoanReturn",
    "InventoryStockRow", "InventorySummary",
    "InventoryAiParseIn", "InventoryAiMovementDraft",
    "InventoryAiBulkIn", "InventoryAiBulkItem", "InventoryAiBulkResult",
]
