"""IT 物资出入库管理 API（轻量版）：物料主数据、出入库流水、借用归还与库存统计。

面向内部 IT 团队自用，接口面收敛到「物料 → 出入库 → 借用」三条主线，
不再暴露仓库—库位、序列号单元、领用审批、周期盘点与 ABC/ROP 洞察。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.models.inventory import Material, MaterialCategory
from app.schemas.inventory import (
    InventoryAiBulkIn,
    InventoryAiBulkResult,
    InventoryAiMovementDraft,
    InventoryAiParseIn,
    InventoryStockRow,
    InventorySummary,
    MaterialCategoryCreate,
    MaterialCategoryOut,
    MaterialCategoryUpdate,
    MaterialCreate,
    MaterialOut,
    MaterialUpdate,
    StockLoanCreate,
    StockLoanOut,
    StockLoanReturn,
    StockMovementCreate,
    StockMovementOut,
)
from app.services import inventory_service

router = APIRouter(prefix="/inventory", tags=["IT 物资出入库"])


def _fill_movement(row, materials: dict[int, Material]) -> StockMovementOut:
    """把物料编码/名称补进出库流水响应体。"""
    item = StockMovementOut.model_validate(row)
    material = materials.get(row.material_id)
    if material:
        item.material_code = material.code
        item.material_name = material.name
        item.material_unit = material.unit
    return item


def _fill_loan(row, materials: dict[int, Material]) -> StockLoanOut:
    """把物料编码/名称补进借用响应体。"""
    item = StockLoanOut.model_validate(row)
    material = materials.get(row.material_id)
    if material:
        item.material_code = material.code
        item.material_name = material.name
        item.material_unit = material.unit
    item.overdue_days = inventory_service.loan_overdue_days(row)
    return item


# ---------- AI 辅助 ----------

@router.post("/ai/parse-movement", response_model=InventoryAiMovementDraft, summary="AI 解析出入库草稿")
def ai_parse_movement(
    payload: InventoryAiParseIn,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("inventory:write")),
) -> InventoryAiMovementDraft:
    """只返回结构化草稿，业务校验与写库仍由登记出入库接口完成。"""
    draft = inventory_service.ai_parse_movement(db, payload.text, payload.direction)
    log_action(
        db, "inventory.ai.parse_movement", username=_user.username,
        target_type="inventory", after={"source": draft.source, "movement_type": draft.movement_type},
        commit=False,
    )
    db.commit()
    return draft


@router.post("/ai/bulk-inbound", response_model=InventoryAiBulkResult, summary="批量物资清单建账入库")
def ai_bulk_inbound(
    payload: InventoryAiBulkIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> InventoryAiBulkResult:
    """解析“名称/规格/数量”多行清单，批量建物料并采购入库。"""
    result = inventory_service.bulk_inbound_text(db, payload.text)
    log_action(
        db, "inventory.ai.bulk_inbound", user_id=user.id, username=user.username,
        target_type="inventory",
        after={
            "rows": result["rows"],
            "materials_created": result["materials_created"],
            "movements_created": result["movements_created"],
        },
        commit=False,
    )
    db.commit()
    return InventoryAiBulkResult(**result)


# ---------- 库存总览 ----------

@router.get("/summary", response_model=InventorySummary, summary="库存总览统计")
def summary(db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> InventorySummary:
    return inventory_service.inventory_summary(db)


@router.get("/stock", response_model=list[InventoryStockRow], summary="库存清单（按物料聚合）")
def stock(
    keyword: str | None = None,
    category_id: int | None = None,
    stock_status: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[InventoryStockRow]:
    return inventory_service.stock_rows(
        db, keyword=keyword, category_id=category_id, stock_status=stock_status
    )


# ---------- 物料分类 ----------

@router.get("/categories", response_model=list[MaterialCategoryOut], summary="物料分类列表")
def list_categories(
    db: Session = Depends(get_db), _user: User = Depends(get_current_user)
) -> list[MaterialCategoryOut]:
    rows = inventory_service.list_categories(db)
    counts = {
        cid: count
        for cid, count in db.execute(
            select(Material.category_id, func.count())
            .where(Material.category_id.is_not(None))
            .group_by(Material.category_id)
        ).all()
    }
    out: list[MaterialCategoryOut] = []
    for row in rows:
        item = MaterialCategoryOut.model_validate(row)
        item.material_count = int(counts.get(row.id, 0))
        out.append(item)
    return out


@router.post("/categories", response_model=MaterialCategoryOut, summary="新建物料分类")
def create_category(
    payload: MaterialCategoryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> MaterialCategoryOut:
    row = inventory_service.create_category(db, payload)
    log_action(db, "inventory.category.create", user_id=user.id, username=user.username,
               target_type="material_category", target_id=row.id, after=payload.model_dump())
    db.commit()
    return MaterialCategoryOut.model_validate(row)


@router.put("/categories/{category_id}", response_model=MaterialCategoryOut, summary="编辑物料分类")
def update_category(
    category_id: int,
    payload: MaterialCategoryUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> MaterialCategoryOut:
    row = inventory_service.update_category(db, category_id, payload)
    log_action(db, "inventory.category.update", user_id=user.id, username=user.username,
               target_type="material_category", target_id=category_id,
               after=payload.model_dump(exclude_unset=True))
    db.commit()
    return MaterialCategoryOut.model_validate(row)


@router.delete("/categories/{category_id}", summary="删除物料分类")
def delete_category(
    category_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> dict[str, str]:
    inventory_service.delete_category(db, category_id)
    log_action(db, "inventory.category.delete", user_id=user.id, username=user.username,
               target_type="material_category", target_id=category_id)
    db.commit()
    return {"message": "物料分类已删除"}


# ---------- 物料主数据 ----------

@router.get("/materials", response_model=list[MaterialOut], summary="物料列表")
def list_materials(
    keyword: str | None = None,
    category_id: int | None = None,
    enabled: bool | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[MaterialOut]:
    rows = inventory_service.list_materials(
        db, keyword=keyword, category_id=category_id, enabled=enabled
    )
    categories = {c.id: c.name for c in db.scalars(select(MaterialCategory))}
    out: list[MaterialOut] = []
    for row in rows:
        item = MaterialOut.model_validate(row)
        item.category_name = categories.get(row.category_id)
        out.append(item)
    return out


@router.post("/materials", response_model=MaterialOut, summary="新建物料")
def create_material(
    payload: MaterialCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> MaterialOut:
    row = inventory_service.create_material(db, payload)
    log_action(db, "inventory.material.create", user_id=user.id, username=user.username,
               target_type="material", target_id=row.id, after=payload.model_dump())
    db.commit()
    return MaterialOut.model_validate(row)


@router.put("/materials/{material_id}", response_model=MaterialOut, summary="编辑物料")
def update_material(
    material_id: int,
    payload: MaterialUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> MaterialOut:
    row = inventory_service.update_material(db, material_id, payload)
    log_action(db, "inventory.material.update", user_id=user.id, username=user.username,
               target_type="material", target_id=material_id,
               after=payload.model_dump(exclude_unset=True))
    db.commit()
    return MaterialOut.model_validate(row)


@router.delete("/materials/{material_id}", summary="删除物料")
def delete_material(
    material_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> dict[str, str]:
    inventory_service.delete_material(db, material_id)
    log_action(db, "inventory.material.delete", user_id=user.id, username=user.username,
               target_type="material", target_id=material_id)
    db.commit()
    return {"message": "物料已删除"}


# ---------- 出入库流水 ----------

@router.get("/movements", response_model=list[StockMovementOut], summary="出入库记录")
def list_movements(
    keyword: str | None = None,
    material_id: int | None = None,
    movement_type: str | None = None,
    direction: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[StockMovementOut]:
    rows = inventory_service.list_movements(
        db, keyword=keyword, material_id=material_id, movement_type=movement_type,
        direction=direction, start=start, end=end,
    )
    materials = {m.id: m for m in db.scalars(select(Material))}
    return [_fill_movement(row, materials) for row in rows]


@router.post("/movements", response_model=StockMovementOut, summary="登记出入库")
def create_movement(
    payload: StockMovementCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> StockMovementOut:
    row = inventory_service.register_movement(db, payload)
    log_action(db, "inventory.movement.create", user_id=user.id, username=user.username,
               target_type="stock_movement", target_id=row.id,
               after={"doc_no": row.doc_no, "material_id": row.material_id,
                      "movement_type": row.movement_type, "quantity": row.quantity})
    db.commit()
    material = db.get(Material, row.material_id)
    return _fill_movement(row, {material.id: material} if material else {})


@router.delete("/movements/{movement_id}", summary="删除误登记的出入库记录")
def delete_movement(
    movement_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> dict[str, str]:
    inventory_service.delete_movement(db, movement_id)
    log_action(db, "inventory.movement.delete", user_id=user.id, username=user.username,
               target_type="stock_movement", target_id=movement_id)
    db.commit()
    return {"message": "出入库记录已删除"}


# ---------- 借用 ----------

@router.get("/loans", response_model=list[StockLoanOut], summary="借用记录")
def list_loans(
    status: str | None = None,
    borrower: str | None = None,
    material_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[StockLoanOut]:
    rows = inventory_service.list_loans(
        db, status=status, borrower=borrower, material_id=material_id
    )
    materials = {m.id: m for m in db.scalars(select(Material))}
    return [_fill_loan(row, materials) for row in rows]


@router.post("/loans", response_model=StockLoanOut, summary="新增借用（立即出库）")
def create_loan(
    payload: StockLoanCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> StockLoanOut:
    row = inventory_service.create_loan(db, payload)
    log_action(db, "inventory.loan.create", user_id=user.id, username=user.username,
               target_type="stock_loan", target_id=row.id,
               after={"doc_no": row.doc_no, "material_id": row.material_id,
                      "quantity": row.quantity, "borrower": row.borrower})
    db.commit()
    material = db.get(Material, row.material_id)
    return _fill_loan(row, {material.id: material} if material else {})


@router.post("/loans/{loan_id}/return", response_model=StockLoanOut, summary="归还借用")
def return_loan(
    loan_id: int,
    payload: StockLoanReturn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("inventory:write")),
) -> StockLoanOut:
    row = inventory_service.return_loan(db, loan_id, payload)
    log_action(db, "inventory.loan.return", user_id=user.id, username=user.username,
               target_type="stock_loan", target_id=loan_id,
               after={"returned_at": str(row.returned_at)})
    db.commit()
    material = db.get(Material, row.material_id)
    return _fill_loan(row, {material.id: material} if material else {})
