"""IT 物资出入库业务逻辑 —— 面向内部 IT 团队自用的轻量版。

保留的核心不变式：
- **库存数量永不直接改写**，只能由出入库流水推导（入库累计 − 出库累计），
  任何时点的库存都可回溯到具体单据。
- **库存按物料聚合**：内部 IT 自用不需要仓库—库位两级结构，一行一物料即可。
- **借用闭环**：借出即扣库存并留痕，归还回冲入库，超期自动标记逾期。
- **库存告警**：低于最低 / 安全库存与超储在库存列表直接标红提示。

刻意去掉的企业级复杂度（表结构保留，仅简化使用面）：
仓库—库位两级结构与容量管控、序列号一物一码、领用审批流、周期盘点、
ABC 帕累托分类、ROP 再订货建议、移动加权平均成本。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.inventory import (
    Material,
    MaterialCategory,
    StockLoan,
    StockMovement,
)
from app.schemas.inventory import (
    INBOUND_TYPES,
    MOVEMENT_TYPES,
    OUTBOUND_TYPES,
    InventoryAiMovementDraft,
    InventoryStockRow,
    InventorySummary,
    MaterialCreate,
    StockLoanCreate,
    StockLoanReturn,
    StockMovementCreate,
)
from app.services import ai_service

_LOAN_GRACE_DAYS = 1

# 借用产生的流水类型（不出现在用户可选的登记类型中）
LOAN_MOVEMENT_TYPES = ("loan_out", "loan_return")


def _utc_now() -> datetime:
    """当前 UTC 时间（naive），与数据库 CURRENT_TIMESTAMP 口径一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_utc(dt: datetime | None) -> datetime | None:
    """把入参时间统一成 naive UTC。

    客户端可能带时区偏移（如 ``2026-12-02T08:00:00+08:00``），
    而 SQLite 读回的是 naive 值；统一归一化后才能安全比较。
    """
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _next_doc_no(db: Session, prefix: str) -> str:
    """生成单据号，形如 ``IN202612020001``。"""
    today = _utc_now().strftime("%Y%m%d")
    like = f"{prefix}{today}%"
    latest = db.scalar(
        select(func.max(StockMovement.doc_no)).where(StockMovement.doc_no.like(like))
    )
    seq = 0
    if latest:
        tail = latest[len(prefix) + len(today):]
        if tail.isdigit():
            seq = int(tail)
    return f"{prefix}{today}{seq + 1:04d}"


def _next_loan_no(db: Session) -> str:
    today = _utc_now().strftime("%Y%m%d")
    like = f"LN{today}%"
    latest = db.scalar(select(func.max(StockLoan.doc_no)).where(StockLoan.doc_no.like(like)))
    seq = 0
    if latest:
        tail = latest[2 + len(today):]
        if tail.isdigit():
            seq = int(tail)
    return f"LN{today}{seq + 1:04d}"


# ---------------------------------------------------------------- 初始种子

# 首次启动时写入的最小可用演示数据：5 个分类 + 10 种物料 + 30 条入库流水。
# 种子是幂等的——分类按编码补齐，物料与流水仅在完全为空时才写入，
# 避免覆盖用户在界面上录入的真实数据。
_DEFAULT_CATEGORIES: tuple[tuple[str, str, int], ...] = (
    ("NW", "网络设备", 10),
    ("SRV", "服务器与存储", 20),
    ("CPE", "终端与外设", 30),
    ("CAB", "线缆与配件", 40),
    ("PWR", "电源与电池", 50),
)

# (编码, 名称, 分类编码, 规格, 单位, 供应商, 单价, 安全库存, 最大库存, 初始入库数量)
_DEFAULT_MATERIALS: tuple[tuple[str, str, str, str, str, str, float, float, float, float], ...] = (
    ("SW-5720-28X", "28口千兆交换机", "NW", "S5720-28X", "台", "华为", 3200, 3, 20, 6),
    ("SW-5700-52X", "52口千兆交换机", "NW", "S5700-52X", "台", "华为", 5800, 2, 12, 6),
    ("RUG-2000", "核心路由器", "NW", "NE40E-X8", "台", "华为", 86000, 1, 4, 6),
    ("SRV-R740", "机架式服务器", "SRV", "PowerEdge R740", "台", "Dell", 25800, 2, 8, 6),
    ("DISK-4T", "企业级硬盘", "SRV", "HUA723040AL", "块", "华为", 680, 20, 200, 60),
    ("RAM-32G", "32G内存条", "SRV", "DDR4 3200", "条", "金士顿", 520, 40, 400, 60),
    ("CAB-CAT6", "超六类网线", "CAB", "UTP-CAT6", "箱", "安普", 320, 10, 80, 60),
    ("RJ45-CRIMP", "水晶头", "CAB", "Cat6e 非屏蔽", "盒", "安普", 85, 15, 120, 60),
    ("PSU-650W", "冗余电源模块", "PWR", "650W 铂金", "个", "长城", 980, 8, 64, 60),
    ("BAT-12V", "电池组", "PWR", "12V 7Ah", "组", "华为", 320, 10, 60, 60),
)

_SEED_HANDLER = "仓储管理员"


def ensure_inventory_defaults(db: Session) -> None:
    """写入库存模块的初始演示数据（幂等）。

    分类按编码补齐缺失项；物料与入库流水仅在对应表为空时写入，
    保证已有真实数据的实例不会被演示数据污染。
    """
    category_ids: dict[str, int] = {}
    for code, name, sort_order in _DEFAULT_CATEGORIES:
        row = db.scalar(select(MaterialCategory).where(MaterialCategory.code == code))
        if row is None:
            row = MaterialCategory(code=code, name=name, sort_order=sort_order, enabled=True)
            db.add(row)
            db.flush()
        category_ids[code] = row.id

    if db.scalar(select(func.count()).select_from(Material)) == 0:
        for code, name, cat_code, spec, unit, vendor, price, safety, max_stock, qty in _DEFAULT_MATERIALS:
            db.add(Material(
                code=code,
                name=name,
                category_id=category_ids.get(cat_code),
                spec=spec,
                unit=unit,
                vendor=vendor,
                unit_price=price,
                safety_stock=safety,
                max_stock=max_stock,
                min_stock=0,
                enabled=True,
            ))
        db.flush()

    if db.scalar(select(func.count()).select_from(StockMovement)) == 0:
        materials = {m.code: m for m in db.scalars(select(Material).order_by(Material.id))}
        occurred = _utc_now()
        seq = 0
        for code, *_rest, qty in _DEFAULT_MATERIALS:
            material = materials.get(code)
            if material is None:
                continue
            seq += 1
            db.add(StockMovement(
                doc_no=f"IN{occurred.strftime('%Y%m%d')}{seq:04d}",
                movement_type="purchase_in",
                direction="in",
                material_id=material.id,
                quantity=qty,
                unit_price=material.unit_price,
                amount=round(material.unit_price * qty, 4),
                handler=_SEED_HANDLER,
                occurred_at=occurred,
                remark="初始建账入库",
            ))
        db.flush()


# ---------------------------------------------------------------- 物料分类

def list_categories(db: Session) -> list[MaterialCategory]:
    return list(db.scalars(select(MaterialCategory).order_by(MaterialCategory.sort_order, MaterialCategory.id)))


def get_category(db: Session, category_id: int) -> MaterialCategory:
    row = db.get(MaterialCategory, category_id)
    if row is None:
        raise NotFoundError("物料分类不存在")
    return row


def create_category(db: Session, payload) -> MaterialCategory:
    if db.scalar(select(MaterialCategory).where(MaterialCategory.code == payload.code)):
        raise ConflictError(f"分类编码已存在：{payload.code}")
    row = MaterialCategory(**payload.model_dump())
    db.add(row)
    db.flush()
    return row


def update_category(db: Session, category_id: int, payload) -> MaterialCategory:
    row = get_category(db, category_id)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"]:
        dup = db.scalar(
            select(MaterialCategory).where(
                MaterialCategory.code == data["code"], MaterialCategory.id != category_id
            )
        )
        if dup is not None:
            raise ConflictError(f"分类编码已存在：{data['code']}")
    for key, value in data.items():
        setattr(row, key, value)
    db.flush()
    return row


def delete_category(db: Session, category_id: int) -> None:
    row = get_category(db, category_id)
    used = db.scalar(
        select(func.count()).select_from(Material).where(Material.category_id == category_id)
    ) or 0
    if used:
        raise ConflictError(f"该分类下仍有 {used} 种物料，无法删除")
    children = db.scalar(
        select(func.count()).select_from(MaterialCategory).where(MaterialCategory.parent_id == category_id)
    ) or 0
    if children:
        raise ConflictError("该分类下仍有子分类，无法删除")
    db.delete(row)
    db.flush()


# ---------------------------------------------------------------- 物料主数据

def list_materials(
    db: Session,
    *,
    keyword: str | None = None,
    category_id: int | None = None,
    enabled: bool | None = None,
) -> list[Material]:
    stmt = select(Material)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(Material.name.like(like), Material.code.like(like), Material.spec.like(like))
        )
    if category_id is not None:
        stmt = stmt.where(Material.category_id == category_id)
    if enabled is not None:
        stmt = stmt.where(Material.enabled.is_(enabled))
    return list(db.scalars(stmt.order_by(Material.code)))


def get_material(db: Session, material_id: int) -> Material:
    row = db.get(Material, material_id)
    if row is None:
        raise NotFoundError("物料不存在")
    return row


def create_material(db: Session, payload) -> Material:
    if db.scalar(select(Material).where(Material.code == payload.code)):
        raise ConflictError(f"物料编码已存在：{payload.code}")
    row = Material(**payload.model_dump())
    db.add(row)
    db.flush()
    return row


def update_material(db: Session, material_id: int, payload) -> Material:
    row = get_material(db, material_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("code"):
        dup = db.scalar(
            select(Material).where(Material.code == data["code"], Material.id != material_id)
        )
        if dup is not None:
            raise ConflictError(f"物料编码已存在：{data['code']}")
    for key, value in data.items():
        setattr(row, key, value)
    db.flush()
    return row


def delete_material(db: Session, material_id: int) -> None:
    row = get_material(db, material_id)
    quantity = _material_quantity(db, material_id)
    if abs(quantity) > 1e-9:
        raise ConflictError(f"物料 {row.code} 仍有库存 {quantity:g} {row.unit}，请先清空库存")
    db.delete(row)
    db.flush()


# ---------------------------------------------------------------- 库存台账

def _material_quantity(db: Session, material_id: int) -> float:
    """由流水推导某物料的当前库存数量（Σ入 − Σ出）。"""
    inbound = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0.0)).where(
            StockMovement.material_id == material_id, StockMovement.direction == "in"
        )
    ) or 0.0
    outbound = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0.0)).where(
            StockMovement.material_id == material_id, StockMovement.direction == "out"
        )
    ) or 0.0
    return round(inbound - outbound, 4)


def _stock_status(material: Material, quantity: float) -> tuple[str, str]:
    """库存健康状态：低于最低库存 / 低于安全库存 / 超储 / 正常。"""
    if material.min_stock and quantity < material.min_stock:
        return "below_min", "低于最低库存"
    if material.safety_stock and quantity < material.safety_stock:
        return "low", "低于安全库存"
    if material.max_stock and quantity > material.max_stock:
        return "over", "超出最大库存"
    return "normal", "正常"


def stock_rows(
    db: Session,
    *,
    keyword: str | None = None,
    category_id: int | None = None,
    stock_status: str | None = None,
) -> list[InventoryStockRow]:
    """库存查询：按物料聚合，一行一物料。"""
    materials = list_materials(db, keyword=keyword, category_id=category_id)
    if not materials:
        return []

    material_ids = [m.id for m in materials]
    # 一次性取回全部流水，按物料聚合，避免 N+1 查询
    moves = list(db.scalars(
        select(StockMovement).where(StockMovement.material_id.in_(material_ids))
    ))
    buckets: dict[int, float] = {}
    for mv in moves:
        delta = mv.quantity if mv.direction == "in" else -mv.quantity
        buckets[mv.material_id] = buckets.get(mv.material_id, 0.0) + delta

    categories = {c.id: c for c in db.scalars(select(MaterialCategory))}
    rows: list[InventoryStockRow] = []
    for material in materials:
        quantity = round(buckets.get(material.id, 0.0), 4)
        status, label = _stock_status(material, quantity)
        if stock_status and status != stock_status:
            continue
        price = material.unit_price
        rows.append(InventoryStockRow(
            material_id=material.id,
            material_code=material.code,
            material_name=material.name,
            category_name=categories[material.category_id].name
            if material.category_id in categories else None,
            spec=material.spec,
            unit=material.unit,
            quantity=quantity,
            unit_price=round(price, 4),
            total_value=round(price * quantity, 2),
            min_stock=material.min_stock,
            safety_stock=material.safety_stock,
            max_stock=material.max_stock,
            stock_status=status,
            status_label=label,
        ))
    return rows


def inventory_summary(db: Session) -> InventorySummary:
    """库存总览统计。"""
    rows = stock_rows(db)
    summary = InventorySummary(material_count=len(rows))
    for row in rows:
        summary.total_quantity += row.quantity
        summary.total_value += row.total_value
        if row.stock_status in {"below_min", "low"}:
            summary.low_stock_count += 1
        elif row.stock_status == "over":
            summary.over_stock_count += 1

    refresh_loan_overdue(db)
    summary.active_loan_count = db.scalar(
        select(func.count()).select_from(StockLoan).where(StockLoan.status.in_(["active", "overdue"]))
    ) or 0
    summary.overdue_loan_count = db.scalar(
        select(func.count()).select_from(StockLoan).where(StockLoan.status == "overdue")
    ) or 0

    since = _utc_now() - timedelta(days=30)
    summary.inbound_count_30d = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0.0)).where(
            StockMovement.direction == "in", StockMovement.occurred_at >= since
        )
    ) or 0.0
    summary.outbound_count_30d = db.scalar(
        select(func.coalesce(func.sum(StockMovement.quantity), 0.0)).where(
            StockMovement.direction == "out", StockMovement.occurred_at >= since
        )
    ) or 0.0
    return summary


# ---------------------------------------------------------------- 出入库业务

def _record_movement(
    db: Session,
    *,
    doc_no: str,
    movement_type: str,
    material: Material,
    quantity: float,
    unit_price: float | None = None,
    direction: str,
    handler: str | None = None,
    receiver: str | None = None,
    department: str | None = None,
    occurred_at: datetime | None = None,
    ref_type: str | None = None,
    ref_id: int | None = None,
    remark: str | None = None,
) -> StockMovement:
    """写入一条不可变流水。"""
    price = material.unit_price if unit_price is None else unit_price
    row = StockMovement(
        doc_no=doc_no,
        movement_type=movement_type,
        direction=direction,
        material_id=material.id,
        quantity=round(quantity, 4),
        unit_price=round(float(price), 4),
        amount=round(float(price) * quantity, 4),
        handler=handler,
        receiver=receiver,
        department=department,
        occurred_at=_to_utc(occurred_at) or _utc_now(),
        ref_type=ref_type,
        ref_id=ref_id,
        remark=remark,
    )
    db.add(row)
    db.flush()
    return row


def register_movement(db: Session, payload: StockMovementCreate) -> StockMovement:
    """登记入库 / 出库。

    校验链：物料存在且启用 → 出库校验可用库存 → 出库后不得低于最低库存。
    """
    material = get_material(db, payload.material_id)
    if not material.enabled:
        raise ConflictError(f"物料 {material.code} 已停用，不可出入库")

    is_out = payload.movement_type in ("issue_out", "scrap_out")
    if is_out:
        available = _material_quantity(db, material.id)
        if available < payload.quantity:
            raise ConflictError(
                f"库存不足：当前 {available:g} {material.unit}，本次出库 {payload.quantity:g}"
            )
        if material.min_stock and available - payload.quantity < material.min_stock:
            raise ConflictError(
                f"出库后将低于最低库存：当前 {available:g}，出库 {payload.quantity:g}，"
                f"最低库存 {material.min_stock:g}"
            )

    doc_no = _next_doc_no(db, "OUT" if is_out else "IN")
    row = _record_movement(
        db,
        doc_no=doc_no,
        movement_type=payload.movement_type,
        material=material,
        quantity=payload.quantity,
        unit_price=payload.unit_price,
        direction="out" if is_out else "in",
        handler=payload.handler,
        receiver=payload.receiver,
        department=payload.department,
        occurred_at=payload.occurred_at,
        remark=payload.remark,
    )
    db.flush()
    return row


def delete_movement(db: Session, movement_id: int) -> None:
    """删除误登记的流水（借用产生的流水不可单独删除）。"""
    row = db.get(StockMovement, movement_id)
    if row is None:
        raise NotFoundError("出入库记录不存在")
    if row.ref_type:
        raise ConflictError("该记录由借用流程产生，请通过借用归还处理")
    db.delete(row)
    db.flush()


def list_movements(
    db: Session,
    *,
    keyword: str | None = None,
    material_id: int | None = None,
    movement_type: str | None = None,
    direction: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[StockMovement]:
    stmt = select(StockMovement)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(StockMovement.doc_no.like(like), StockMovement.handler.like(like),
                StockMovement.receiver.like(like), StockMovement.remark.like(like))
        )
    if material_id is not None:
        stmt = stmt.where(StockMovement.material_id == material_id)
    if movement_type:
        stmt = stmt.where(StockMovement.movement_type == movement_type)
    if direction:
        stmt = stmt.where(StockMovement.direction == direction)
    if start is not None:
        stmt = stmt.where(StockMovement.occurred_at >= start)
    if end is not None:
        stmt = stmt.where(StockMovement.occurred_at <= end)
    return list(db.scalars(stmt.order_by(StockMovement.occurred_at.desc(), StockMovement.id.desc())))


# ---------------------------------------------------------------- 借用

def list_loans(
    db: Session, *, status: str | None = None, borrower: str | None = None,
    material_id: int | None = None,
) -> list[StockLoan]:
    refresh_loan_overdue(db)
    stmt = select(StockLoan)
    if status:
        stmt = stmt.where(StockLoan.status == status)
    if borrower:
        stmt = stmt.where(StockLoan.borrower.like(f"%{borrower.strip()}%"))
    if material_id is not None:
        stmt = stmt.where(StockLoan.material_id == material_id)
    return list(db.scalars(stmt.order_by(StockLoan.id.desc())))


def get_loan(db: Session, loan_id: int) -> StockLoan:
    row = db.get(StockLoan, loan_id)
    if row is None:
        raise NotFoundError("借用记录不存在")
    return row


def create_loan(db: Session, payload: StockLoanCreate) -> StockLoan:
    """创建借用记录并立即出库（借出动作）。"""
    material = get_material(db, payload.material_id)
    if not material.enabled:
        raise ConflictError(f"物料 {material.code} 已停用，不可借用")
    available = _material_quantity(db, material.id)
    if available < payload.quantity:
        raise ConflictError(f"库存不足：当前 {available:g} {material.unit}，借用 {payload.quantity:g}")

    loaned_at = _utc_now()
    row = StockLoan(
        doc_no=_next_loan_no(db),
        material_id=material.id,
        quantity=payload.quantity,
        borrower=payload.borrower,
        department=payload.department,
        status="active",
        loaned_at=loaned_at,
        due_at=_to_utc(payload.due_at),
        notes=payload.notes,
    )
    db.add(row)
    db.flush()

    _record_movement(
        db, doc_no=row.doc_no, movement_type="loan_out", material=material,
        quantity=payload.quantity, direction="out",
        receiver=payload.borrower, department=payload.department,
        occurred_at=loaned_at, remark=payload.notes,
        ref_type="loan", ref_id=row.id,
    )
    db.flush()
    return row


def return_loan(db: Session, loan_id: int, payload: StockLoanReturn) -> StockLoan:
    """归还借用：入库回冲，库存恢复。"""
    row = get_loan(db, loan_id)
    if row.status not in {"active", "overdue"}:
        raise ConflictError(f"借用记录当前状态为「{row.status}」，不可归还")
    material = get_material(db, row.material_id)
    returned_at = _to_utc(payload.returned_at) or _utc_now()

    _record_movement(
        db, doc_no=row.doc_no, movement_type="loan_return", material=material,
        quantity=row.quantity, direction="in",
        receiver=row.borrower, department=row.department,
        occurred_at=returned_at, remark=payload.remark,
        ref_type="loan", ref_id=row.id,
    )
    row.status = "returned"
    row.returned_at = returned_at
    if payload.remark:
        row.notes = payload.remark
    db.flush()
    return row


def refresh_loan_overdue(db: Session) -> int:
    """把超期未还的借用记录标记为 overdue（查询时惰性刷新）。"""
    now = _utc_now()
    overdue = db.scalar(
        select(func.count()).select_from(StockLoan).where(
            StockLoan.status == "active",
            StockLoan.due_at.is_not(None),
            StockLoan.due_at < now,
        )
    ) or 0
    if overdue:
        db.execute(
            StockLoan.__table__.update()
            .where(
                StockLoan.status == "active",
                StockLoan.due_at.is_not(None),
                StockLoan.due_at < now,
            )
            .values(status="overdue")
        )
        db.flush()
    return overdue


def loan_overdue_days(loan: StockLoan, now: datetime | None = None) -> int:
    """逾期天数（未逾期返回 0）。"""
    if loan.due_at is None or loan.status in {"returned", "lost"}:
        return 0
    ref = _to_utc(now) or _utc_now()
    due = _to_utc(loan.due_at)
    assert due is not None
    if due >= ref:
        return 0
    return max((ref - due).days - _LOAN_GRACE_DAYS, 0)


# ---------------------------------------------------------------- AI 辅助登记

_MOVEMENT_KEYWORDS = {
    "purchase_in": ("采购", "购入", "进货", "入库"),
    "return_in": ("退料", "退货", "退回", "返库"),
    "issue_out": ("领用", "发放", "出库", "借出"),
    "scrap_out": ("报废", "损耗", "丢弃"),
}

_BULK_QUANTITY_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _split_bulk_row(line: str) -> list[str]:
    """拆分一行清单：优先制表符，其次用「末尾数量」反推名称与规格。"""
    text = line.strip().lstrip("\ufeff")
    if not text:
        return []
    if "\t" in text:
        parts = [part.strip() for part in text.split("\t") if part.strip()]
        if len(parts) >= 2 and _BULK_QUANTITY_RE.fullmatch(parts[-1].replace(",", "")):
            return parts

    match = re.search(r"(?:^|\s)([+-]?\d+(?:\.\d+)?)\s*$", text)
    if match is None:
        return []
    quantity = match.group(1)
    rest = text[:match.start()].strip()
    if not rest:
        return []
    parts = re.split(r"\s{2,}|[|｜]|　+", rest, maxsplit=1)
    if len(parts) < 2:
        parts = rest.split(maxsplit=1)
    return [part.strip() for part in parts if part.strip()] + [quantity]


def _parse_bulk_rows(text: str) -> list[tuple[str, str | None, float, str]]:
    """解析“名称 / 规格 / 数量”多行清单，返回原始行信息。"""
    rows: list[tuple[str, str | None, float, str]] = []
    for raw in text.splitlines():
        parts = _split_bulk_row(raw)
        if len(parts) < 2:
            continue
        quantity_text = parts[-1].replace(",", "")
        if not _BULK_QUANTITY_RE.fullmatch(quantity_text):
            continue
        quantity = float(quantity_text)
        if quantity < 0:
            continue
        name = parts[0].strip()[:128]
        if not name:
            continue
        spec = " ".join(parts[1:-1]).strip()[:255] or None
        rows.append((name, spec, quantity, raw.strip()))
    return rows


def is_bulk_manifest_text(text: str) -> bool:
    """至少 3 行带数量的清单才走批量通道，避免误拦普通问答。"""
    return len(_parse_bulk_rows(text)) >= 3


def _bulk_material_code(name: str, spec: str | None) -> str:
    digest = hashlib.sha1(f"{name}\x00{spec or ''}".encode("utf-8")).hexdigest()[:12].upper()
    return f"AI-{digest}"


def _bulk_material_unit(name: str) -> str:
    if any(keyword in name for keyword in ("交换机", "控制器", "显示器", "电话", "摄像头", "打印机", "主板", "显卡", "风扇", "投屏器")):
        return "台"
    if "线" in name:
        return "根"
    if "卡" in name:
        return "张"
    return "个"


def bulk_inbound_text(db: Session, text: str, *, remark: str = "AI 批量入库") -> dict[str, object]:
    """按表格清单批量建物料并入库。

    - 以「名称 + 规格」作为物料去重键，重复行自动合并数量；
    - 数量 > 0 生成 `purchase_in` 流水，数量 = 0 仅建物料；
    - 编码由名称+规格生成稳定哈希，重复导入不会重复建档。
    """
    rows = _parse_bulk_rows(text)
    if not rows:
        raise ConflictError("未识别到批量物资清单：请按“名称 / 规格 / 数量”每行一条粘贴")
    if len(rows) > 500:
        raise ConflictError("单次批量入库最多 500 行，请拆分后再导入")

    totals: dict[tuple[str, str], float] = {}
    order: list[tuple[str, str]] = []
    for name, spec, quantity, _raw in rows:
        key = (name, spec or "")
        if key not in totals:
            totals[key] = 0.0
            order.append(key)
        totals[key] += quantity

    materials = list(db.scalars(select(Material)))
    by_code = {material.code: material for material in materials}
    by_key = {(material.name, material.spec or ""): material for material in materials}

    items: list[dict[str, object]] = []
    errors: list[str] = []
    created = 0
    reused = 0
    skipped = 0
    movements = 0
    total_quantity = 0.0

    for name, spec_key in order:
        spec = spec_key or None
        quantity = round(totals[(name, spec_key)], 4)
        material = by_key.get((name, spec_key))
        material_created = False
        if material is None:
            code = _bulk_material_code(name, spec)
            material = by_code.get(code)
            if material is None:
                payload = MaterialCreate(
                    code=code,
                    name=name,
                    spec=spec,
                    unit=_bulk_material_unit(name),
                    notes="由 AI 批量入库自动创建",
                )
                material = create_material(db, payload)
                by_code[code] = material
                material_created = True
                created += 1
            else:
                reused += 1
            by_key[(name, spec_key)] = material
        else:
            reused += 1

        if not material.enabled:
            skipped += 1
            errors.append(f"{name}{f' / {spec}' if spec else ''}：物料已停用")
            continue

        movement = None
        if quantity > 0:
            movement = register_movement(
                db,
                StockMovementCreate(
                    material_id=material.id,
                    movement_type="purchase_in",
                    quantity=quantity,
                    remark=remark,
                ),
            )
            movements += 1
            total_quantity += quantity

        items.append({
            "material_id": material.id,
            "material_code": material.code,
            "material_name": material.name,
            "spec": material.spec,
            "unit": material.unit,
            "quantity": quantity,
            "movement_id": movement.id if movement else None,
            "doc_no": movement.doc_no if movement else None,
            "material_created": material_created,
        })

    message = (
        f"批量登记完成：识别 {len(rows)} 行，合并为 {len(order)} 种物料；"
        f"新建物料 {created} 个、复用 {reused} 个；入库 {movements} 笔，合计 {total_quantity:g}。"
    )
    if skipped:
        message += f" 跳过 {skipped} 行。"
        if errors:
            message += " " + "；".join(errors[:3])
    return {
        "message": message,
        "rows": len(rows),
        "materials_created": created,
        "materials_reused": reused,
        "movements_created": movements,
        "total_quantity": total_quantity,
        "skipped": skipped,
        "items": items,
        "errors": errors,
    }


def _rule_parse_movement(db: Session, text: str, direction: str | None) -> dict[str, object]:
    """无 AI 时的关键词解析：只生成草稿，不写库存。"""
    normalized = text.strip()
    lowered = normalized.lower()
    movement_type: str | None = None
    for candidate, keywords in _MOVEMENT_KEYWORDS.items():
        if any(keyword in lowered for keyword in keywords):
            movement_type = candidate
            break
    if direction == "in" and movement_type not in INBOUND_TYPES:
        movement_type = "purchase_in"
    elif direction == "out" and movement_type not in OUTBOUND_TYPES:
        movement_type = "issue_out"
    if movement_type is None:
        movement_type = "issue_out" if direction == "out" else "purchase_in"

    quantity_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:台|个|件|套|箱|本|条|瓶|包|只|张)?", normalized)
    price_match = re.search(r"(?:单价|价格|@|¥)\s*[:：]?\s*(\d+(?:\.\d+)?)", normalized)
    materials = list_materials(db, enabled=True)
    material = next(
        (
            item for item in sorted(
                materials, key=lambda m: max(len(m.code or ""), len(m.name or "")), reverse=True
            )
            if (item.code and item.code.lower() in lowered)
            or (item.name and item.name in normalized)
            or (item.spec and item.spec in normalized)
        ),
        None,
    )

    def _pick(pattern: str) -> str | None:
        found = re.search(pattern, normalized)
        return found.group(1).strip()[:64] if found else None

    return {
        "movement_type": movement_type,
        "material_id": material.id if material else None,
        "quantity": float(quantity_match.group(1)) if quantity_match else None,
        "unit_price": float(price_match.group(1)) if price_match else None,
        "handler": _pick(r"(?:经办人?|经手人?|由)\s*([^\s，,；;：:]+)"),
        "receiver": _pick(r"(?:领用人?|领取人?|交给?)\s*([^\s，,；;：:]+)"),
        "department": _pick(r"(?:部门|来自)\s*([^\s，,；;：:]+)"),
        "remark": normalized[:2000],
        "confidence": 0.35,
        "explanation": "AI 未启用或不可用，已按关键词规则解析，请人工核对后再登记。",
    }


def ai_parse_movement(db: Session, text: str, direction: str | None = None) -> InventoryAiMovementDraft:
    """把一句话解析成出入库草稿；AI 不可用时降级为关键词规则。"""
    normalized = text.strip()
    materials = list_materials(db, enabled=True)
    stock_quantities = {row.material_id: row.quantity for row in stock_rows(db)}
    fallback = _rule_parse_movement(db, normalized, direction)
    context = {
        "text": normalized,
        "direction": direction,
        "allowed_types": list(MOVEMENT_TYPES),
        "inbound_types": list(INBOUND_TYPES),
        "outbound_types": list(OUTBOUND_TYPES),
        "materials": [
            {
                "id": item.id,
                "code": item.code,
                "name": item.name,
                "spec": item.spec,
                "unit": item.unit,
                "unit_price": item.unit_price,
                "stock_quantity": stock_quantities.get(item.id, 0),
            }
            for item in materials[:100]
        ],
    }
    system_prompt = (
        "你是 IT 物资出入库登记助手。只返回 JSON 对象，不要输出 Markdown 或解释文字。"
        "字段：movement_type(purchase_in/return_in/issue_out/scrap_out)、material_id(整数)、"
        "material_code、material_name、quantity(大于 0 的数字)、unit_price(大于等于 0 的数字)、"
        "handler、receiver、department、remark、confidence(0 到 1)、explanation(中文)。"
        "material_id 必须从给定物料清单中选择，不得编造；若清单中没有匹配，"
        "请把识别到的新物料编码/名称填入 material_code/material_name，并让 material_id 为 null，"
        "平台会提示用户确认新建。识别不出物料时三个物料字段都填 null。"
        "direction=in 时 movement_type 只能是 purchase_in 或 return_in；"
        "direction=out 时只能是 issue_out 或 scrap_out。"
    )
    data, source = ai_service.structured_assist("物资出入库解析", system_prompt, context, fallback)

    allowed_types = OUTBOUND_TYPES if direction == "out" else INBOUND_TYPES if direction == "in" else MOVEMENT_TYPES
    movement_type = data.get("movement_type")
    if movement_type not in allowed_types:
        movement_type = fallback["movement_type"]
    material_id = data.get("material_id")
    try:
        material_id = int(material_id) if material_id is not None else None
    except (TypeError, ValueError):
        material_id = None
    material = next((item for item in materials if item.id == material_id), None)

    def _number(value: object, *, positive: bool = False) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number != number or number < (0.000001 if positive else 0):
            return None
        return number

    def _text(value: object, limit: int) -> str | None:
        if value is None:
            return None
        return str(value).strip()[:limit] or None

    confidence = _number(data.get("confidence")) or 0.0
    return InventoryAiMovementDraft(
        movement_type=str(movement_type),
        material_id=material.id if material else None,
        material_code=(
            material.code if material else _text(data.get("material_code"), 64)
        ),
        material_name=(
            material.name if material else _text(data.get("material_name"), 128)
        ),
        quantity=_number(data.get("quantity"), positive=True),
        unit_price=_number(data.get("unit_price")),
        handler=_text(data.get("handler"), 64),
        receiver=_text(data.get("receiver"), 64),
        department=_text(data.get("department"), 64),
        remark=_text(data.get("remark"), 2000) or normalized[:2000],
        source=source,
        confidence=min(confidence, 1.0),
        explanation=_text(data.get("explanation"), 500) or "请核对草稿内容后再登记。",
    )


__all__ = [
    "ensure_inventory_defaults",
    "list_categories", "get_category", "create_category", "update_category", "delete_category",
    "list_materials", "get_material", "create_material", "update_material", "delete_material",
    "stock_rows", "inventory_summary",
    "register_movement", "delete_movement", "list_movements",
    "ai_parse_movement", "bulk_inbound_text", "is_bulk_manifest_text",
    "list_loans", "get_loan", "create_loan", "return_loan",
    "refresh_loan_overdue", "loan_overdue_days",
    "INBOUND_TYPES", "LOAN_MOVEMENT_TYPES",
]
