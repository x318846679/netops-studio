"""清空 IT 工单、IT 物资出入库与 IT 项目管理模块的业务数据。

保留内容：
- 表结构（不 DROP TABLE）
- 权限配置（permissions / roles / role_permissions / user_roles）
- 系统基线配置：sla_policies、working_calendars（服务启动时会自动补齐基线）
- 站点 / 设备 / 链路 / 机柜 / IPAM 等其它模块数据
- audit_logs 审计流水（仅供追溯，不影响业务列表）

用法：
    python scripts/clear_business_data.py --yes          # 先备份再清空
    python scripts/clear_business_data.py --dry-run      # 只打印将执行的删除
    python scripts/clear_business_data.py --yes --no-backup
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.core.config import settings  # noqa: E402

# 需要清空的业务表（子表在前、父表在后，保证外键顺序合法）
BUSINESS_TABLES: tuple[str, ...] = (
    # ---- IT 项目管理 ----
    "task_progress_entries",
    "task_dependencies",
    "work_tasks",
    # ---- IT 工单 ----
    "it_tickets",
    # ---- IT 物资出入库 ----
    "inventory_stock_movements",
    "inventory_stocktake_lines",
    "inventory_loans",
    "inventory_requisitions",
    "inventory_units",
    "inventory_stocktakes",
    "inventory_storage_locations",
    "inventory_materials",
    "inventory_material_categories",
    "inventory_warehouses",
)

# 明确保留的表（系统基线 / 权限配置 / 其它模块）
PRESERVED_TABLES: tuple[str, ...] = (
    "sla_policies",
    "working_calendars",
    "permissions",
    "roles",
    "role_permissions",
    "user_roles",
    "users",
    "audit_logs",
    "module_publications",
    "sites",
    "devices",
    "ip_addresses",
    "ip_prefixes",
    "links",
    "racks",
    "rooms",
    "topologies",
)

# 自引用外键：删除前先置空，避免父行删除时触发级联顺序问题
SELF_REFERENCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("work_tasks", "parent_id"),
    ("inventory_material_categories", "parent_id"),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


def backup_database(source_path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target_path = source_path.parent / "backups" / f"netops_before_clear_{stamp}.db"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source_path) as source, sqlite3.connect(target_path) as target:
        source.backup(target)
    return target_path


def main() -> int:
    parser = argparse.ArgumentParser(description="清空 NetOps Studio 物资与工作任务业务数据")
    parser.add_argument("--yes", action="store_true", help="确认执行（否则仅打印计划）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不落任何改动")
    parser.add_argument("--no-backup", action="store_true", help="跳过备份（不推荐）")
    args = parser.parse_args()

    db_path = settings.database.resolved_path
    if not db_path.exists():
        print(f"[失败] 数据库不存在：{db_path}")
        return 1

    conn = sqlite3.connect(db_path)
    conn.isolation_level = None  # 关闭隐式事务，由脚本显式控制
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        targets = [t for t in BUSINESS_TABLES if _table_exists(conn, t)]
        missing = [t for t in BUSINESS_TABLES if t not in targets]
        if missing:
            print(f"[提示] 以下表不存在，已跳过：{', '.join(missing)}")

        before = {t: _count(conn, t) for t in targets}
        print("=" * 60)
        print("清空前各表行数：")
        for table in targets:
            print(f"  {table:34s} {before[table]:>6d}")
        print("=" * 60)

        if not args.yes or args.dry_run:
            print("[计划] 以上数据将被清空；加 --yes 并去掉 --dry-run 后执行。")
            return 0

        if not args.no_backup:
            backup_path = backup_database(db_path)
            print(f"[备份] 已生成备份：{backup_path}")

        conn.execute("BEGIN")
        try:
            for table, column in SELF_REFERENCE_COLUMNS:
                if _table_exists(conn, table):
                    conn.execute(
                        f'UPDATE "{table}" SET "{column}" = NULL WHERE "{column}" IS NOT NULL'
                    )

            for table in targets:
                conn.execute(f'DELETE FROM "{table}"')

            # 重置自增序列，使新增数据 id 从 1 开始
            seq_row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'"
            ).fetchone()
            if seq_row:
                for table in targets:
                    conn.execute("DELETE FROM sqlite_sequence WHERE name=?", (table,))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        after = {t: _count(conn, t) for t in targets}
        print("=" * 60)
        print("清空后各表行数：")
        for table in targets:
            flag = "OK" if after[table] == 0 else "未清空"
            print(f"  {table:34s} {after[table]:>6d}  [{flag}]")

        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        print("=" * 60)
        print(f"外键一致性检查：{'通过' if not fk_errors else f'发现 {len(fk_errors)} 处问题'}")
        print(f"数据库完整性检查：{integrity}")

        print("保留的系统基线 / 配置表：")
        for table in PRESERVED_TABLES:
            if _table_exists(conn, table):
                print(f"  {table:34s} {_count(conn, table):>6d}")
        return 0 if not fk_errors else 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
