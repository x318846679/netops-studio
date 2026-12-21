"""手动灌入 IT 物资出入库演示数据（分类 / 物料 / 初始入库流水）。

启动时不再自动灌入（见 ``config/settings.yaml`` 的 ``inventory.seed_demo_data``），
需要演示数据时手动执行本脚本。

脚本是幂等的：分类按编码补齐，物料与入库流水仅在对应表为空时写入。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.core.database import SessionLocal, init_db  # noqa: E402
from app.services.inventory_service import ensure_inventory_defaults  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="灌入库存模块演示数据")
    parser.add_argument("--force", action="store_true", help="即使已有数据也强制补齐分类")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        ensure_inventory_defaults(db)
        db.commit()
        from sqlalchemy import func, select

        from app.models.inventory import Material, MaterialCategory, StockMovement

        cats = db.scalar(select(func.count()).select_from(MaterialCategory))
        mats = db.scalar(select(func.count()).select_from(Material))
        moves = db.scalar(select(func.count()).select_from(StockMovement))
        print(f"[成功] 演示数据已就绪：分类 {cats} 条，物料 {mats} 条，出入库流水 {moves} 条")
        if args.force:
            print("[提示] --force 目前仅做补齐分类，物料与流水仍遵循「为空才写入」规则。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
