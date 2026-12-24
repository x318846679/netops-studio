"""数据完整性体检与自愈：清理历史遗留的外键孤儿引用。

背景：部分历史库在「外键约束未开启」时期写入过孤儿引用
（例如设备已删除但拓扑节点仍指向它）。这类脏数据不会立刻报错，
却会让备份快照的 foreign_key_check 失败，导致备份被阻断。

本模块提供：
- check_integrity()：只读体检，列出所有外键不一致明细；
- repair_integrity()：按外键的删除规则分类自愈：
    - SET NULL 列：把孤儿引用置空（保留主记录）；
    - CASCADE 表：先删除子记录，再由主记录级联清理；
    - RESTRICT 列：置空或删除子记录，避免误删主数据。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import ConflictError
from app.core.logging import logger


def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=30)
    con.execute("PRAGMA foreign_keys=OFF")
    return con


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def collect_violations(path: Path) -> list[dict[str, Any]]:
    """列出外键不一致明细（只读，不修改数据）。"""
    if not path.exists():
        raise ConflictError(f"数据库文件不存在：{path}")
    con = _connect(path)
    try:
        try:
            rows = list(con.execute("PRAGMA foreign_key_check"))
        except sqlite3.DatabaseError as exc:
            raise ConflictError(f"数据库文件无法读取：{exc}") from exc
        if not rows:
            return []

        # 预先缓存每张表的外键定义，避免逐条查询
        fk_cache: dict[str, list[tuple]] = {}
        for table in {str(row[0]) for row in rows}:
            try:
                fk_cache[table] = list(con.execute(f'PRAGMA foreign_key_list("{table}")'))
            except sqlite3.DatabaseError:
                fk_cache[table] = []

        violations: list[dict[str, Any]] = []
        for table, rowid, parent, fkid in rows:
            column = ""
            parent_column = "id"
            on_delete = "NO ACTION"
            for fk in fk_cache.get(str(table), []):
                if int(fk[0]) == int(fkid):
                    column = str(fk[3])
                    parent_column = str(fk[4])
                    on_delete = str(fk[6]).upper()
                    break
            value = None
            missing = None
            if column:
                try:
                    found = con.execute(
                        f'SELECT "{column}" FROM "{table}" WHERE rowid = ?', (rowid,)
                    ).fetchone()
                except sqlite3.DatabaseError:
                    found = None
                if found:
                    value = found[0]
                    if value is not None and parent and _table_exists(con, str(parent)):
                        exists = con.execute(
                            f'SELECT 1 FROM "{parent}" WHERE "{parent_column}" = ?', (value,)
                        ).fetchone()
                        if exists is None:
                            missing = value
            violations.append({
                "table": table,
                "rowid": rowid,
                "column": column,
                "parent_table": parent,
                "parent_column": parent_column,
                "value": value,
                "missing": missing,
                "on_delete": on_delete,
            })
        return violations
    finally:
        con.close()


def check_integrity() -> dict[str, Any]:
    """体检当前运行库的数据完整性。"""
    path = settings.database.resolved_path
    violations = collect_violations(path)
    return {
        "healthy": not violations,
        "count": len(violations),
        "violations": violations,
    }


def _backup_before_repair(path: Path) -> str:
    """修复前保存一份原始快照，避免误删无法回溯。

    这里刻意不复用备份模块的校验型快照：待修复的库本身就有外键不一致，
    校验会直接失败，所以直接走 SQLite backup API 原样拷贝。
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"pre_integrity_repair_{stamp}.db"
    src = sqlite3.connect(str(path), timeout=30)
    dst = sqlite3.connect(str(target), timeout=30)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(target)


def _resolve_action(violation: dict[str, Any]) -> str:
    """按外键删除规则决定自愈动作。"""
    on_delete = str(violation.get("on_delete") or "NO ACTION").upper()
    if on_delete == "SET NULL":
        return "set_null"
    if on_delete == "CASCADE":
        return "delete_child"
    # RESTRICT / NO ACTION：优先删除子记录，保留主数据
    return "delete_child"


def repair_integrity(*, dry_run: bool = True) -> dict[str, Any]:
    """修复外键孤儿引用。

    dry_run=True 时只给出将要执行的修复计划，不修改数据。
    """
    path = settings.database.resolved_path
    violations = collect_violations(path)
    if not violations:
        return {
            "healthy": True,
            "repaired": 0,
            "planned": 0,
            "actions": [],
            "dry_run": dry_run,
        }

    # 按 (表, 行) 归并，避免同一行被重复处理
    actions: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for violation in violations:
        key = (violation["table"], int(violation["rowid"]))
        if key in seen:
            continue
        seen.add(key)
        action = _resolve_action(violation)
        actions.append({
            "action": action,
            "table": violation["table"],
            "rowid": violation["rowid"],
            "column": violation["column"],
            "value": violation["value"],
            "parent_table": violation["parent_table"],
            "on_delete": violation["on_delete"],
        })

    if dry_run:
        return {
            "healthy": False,
            "repaired": 0,
            "planned": len(actions),
            "actions": actions,
            "dry_run": True,
        }

    safety_path = _backup_before_repair(path)
    con = _connect(path)
    repaired = 0
    try:
        con.execute("BEGIN IMMEDIATE")
        for item in actions:
            table = str(item["table"])
            column = str(item["column"])
            rowid = int(item["rowid"])
            if not column or not _table_exists(con, table):
                continue
            if item["action"] == "set_null":
                cursor = con.execute(
                    f'UPDATE "{table}" SET "{column}" = NULL WHERE rowid = ?', (rowid,)
                )
            else:
                cursor = con.execute(f'DELETE FROM "{table}" WHERE rowid = ?', (rowid,))
            if cursor.rowcount:
                repaired += 1
        con.commit()
    except sqlite3.DatabaseError as exc:
        con.rollback()
        raise ConflictError(f"修复外键不一致失败：{exc}") from exc
    finally:
        con.close()

    remaining = collect_violations(path)
    logger.info("外键自愈完成：修复 %d 处，剩余 %d 处", repaired, len(remaining))
    return {
        "healthy": not remaining,
        "repaired": repaired,
        "planned": len(actions),
        "actions": actions,
        "remaining": len(remaining),
        "safety_backup_path": safety_path,
        "dry_run": False,
    }


__all__ = ["check_integrity", "collect_violations", "repair_integrity"]
