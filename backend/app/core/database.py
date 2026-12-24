"""数据库引擎与会话工厂，统一配置 SQLite WAL / 外键 / busy_timeout。"""
from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

db_path = settings.database.resolved_path
connect_args: dict[str, Any] = {"check_same_thread": False, "timeout": 30}

engine = create_engine(
    f"sqlite:///{db_path}",
    connect_args=connect_args,
    echo=settings.database.echo,
    future=True,
)


@event.listens_for(engine, "connect")
def _configure_sqlite(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """以 Alembic 基线统一建表与 schema 升级，再执行历史数据修复。"""
    from app.core.config import PROJECT_ROOT

    alembic_ini = PROJECT_ROOT / "backend" / "alembic.ini"
    if alembic_ini.is_file():
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(alembic_ini))
        cfg.set_main_option("script_location", str(alembic_ini.parent / "alembic"))
        command.upgrade(cfg, "head")
    else:
        from app import models  # noqa: F401  确保模型被注册

        Base.metadata.create_all(bind=engine)
        _ensure_columns()
    # 历史数据去重/约束修复与 schema 版本无关，启动时幂等执行
    _migrate_arp_probe_configs_device_nullable()
    _migrate_arp_probe_records_dedupe()


# 旧版本数据库新增列清单；(table, column) -> SQLite DDL。
# Alembic 基线迁移与启动补列共用此清单，避免两处漂移。
REQUIRED_COLUMNS: dict[str, dict[str, str]] = {
        "devices": {
            "icon_id": "INTEGER REFERENCES icon_registry(id) ON DELETE SET NULL",
            "management_url": "VARCHAR(255)",
            "rdp_port": "INTEGER",
            "rdp_username": "VARCHAR(64)",
        },
        "it_tickets": {"related_ticket_ids": "TEXT"},
        "work_tasks": {
            "task_type": "TEXT NOT NULL DEFAULT 'task'",
            "parent_id": "INTEGER REFERENCES work_tasks(id) ON DELETE CASCADE",
            "start_date": "DATE",
            "estimate_hours": "REAL",
            "spent_hours": "REAL",
            "impact": "INTEGER",
            "urgency": "INTEGER",
            "labels": "TEXT",
            "blocked_reason": "TEXT",
            "first_responded_at": "DATETIME",
            "resolved_at": "DATETIME",
            "sla_paused_at": "DATETIME",
            "sla_paused_minutes": "INTEGER NOT NULL DEFAULT 0",
            "baseline_start_date": "DATE",
            "baseline_due_date": "DATE",
            "duration_days": "REAL",
            "is_milestone": "BOOLEAN NOT NULL DEFAULT 0",
            "calendar_key": "TEXT",
            "actual_start_at": "DATETIME",
            "actual_end_at": "DATETIME",
        },
        "task_progress_entries": {
            "entry_type": "TEXT NOT NULL DEFAULT 'progress'",
        },
        "task_dependencies": {
            "dep_type": "TEXT NOT NULL DEFAULT 'FS'",
            "buffer_days": "REAL NOT NULL DEFAULT 0",
        },
        "inventory_loans": {
            "loaned_location_id": "INTEGER REFERENCES inventory_storage_locations(id) ON DELETE SET NULL",
        },
        "device_interfaces": {
            "admin_status": "VARCHAR(32)",
            "if_index": "INTEGER",
            "source": "TEXT NOT NULL DEFAULT 'manual'",
            "last_synced_at": "VARCHAR(64)",
            "manual_fields": "TEXT",
        },
        "collection_tasks": {
            "device_ids": "TEXT",
            "credential_ids": "TEXT",
        },
        "device_credentials": {
            "protocol": "VARCHAR(16) NOT NULL DEFAULT 'ssh'",
        },
        "ip_addresses": {
            "online_status": "VARCHAR(16) NOT NULL DEFAULT 'unknown'",
            "last_probe_at": "VARCHAR(64)",
            "last_probe_mac": "VARCHAR(32)",
        },
        "backup_records": {
            "scope": "VARCHAR(16) NOT NULL DEFAULT 'database'",
        },
        "site_backup_configs": {
            "scope": "VARCHAR(16) NOT NULL DEFAULT 'full'",
        },
        "arp_probe_configs": {
            "scope": "VARCHAR(16) NOT NULL DEFAULT 'device'",
        },
        "arp_probe_records": {
            "source_device_ids": "TEXT",
        },
        "wecom_integration_settings": {
            "auto_sync_enabled": "BOOLEAN NOT NULL DEFAULT 1",
            "auto_sync_interval_minutes": "INTEGER NOT NULL DEFAULT 10",
            "last_auto_sync_at": "VARCHAR(64)",
            "last_auto_sync_message": "TEXT",
        },
        "topology_nodes": {
            "width": "FLOAT",
            "height": "FLOAT",
            "node_type": "VARCHAR(16) NOT NULL DEFAULT 'device'",
            "printer_id": "INTEGER REFERENCES printers(id) ON DELETE SET NULL",
            "config_note": "TEXT",
        },
        "topologies": {
            "design_intro": "TEXT",
            "revision": "INTEGER NOT NULL DEFAULT 1",
        },
        "topology_edges": {
            "line_style": "VARCHAR(16) NOT NULL DEFAULT 'straight'",
            "link_role": "VARCHAR(16) NOT NULL DEFAULT 'auto'",
        },
        "printer_alerts": {
            "confirmations": "INTEGER NOT NULL DEFAULT 0",
            "pending_since": "VARCHAR(64)",
        },
        "printer_alert_settings": {
            "require_confirmations": "INTEGER NOT NULL DEFAULT 2",
        },
        "printers": {
            "pjl_password_cipher": "VARCHAR(512)",
            "pjl_password_nonce": "VARCHAR(128)",
            "pjl_password_key_source": "VARCHAR(32)",
        },
}


def _ensure_columns() -> None:
    """为旧版本数据库补充新增列，避免重建导致数据丢失。"""
    with engine.begin() as conn:
        for table, columns in REQUIRED_COLUMNS.items():
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    # 全量设备模式的 device_id 允许为空；旧库该列是 NOT NULL，需要轻量重建。
    _migrate_arp_probe_configs_device_nullable()
    _migrate_arp_probe_records_dedupe()


def _migrate_arp_probe_records_dedupe() -> None:
    """旧版按采集设备逐条落库；启动时合并为同配置同 IP 一条。"""
    import json

    with engine.begin() as conn:
        rows = conn.exec_driver_sql(
            "SELECT id, config_id, address, device_id, source_device_ids "
            "FROM arp_probe_records ORDER BY id"
        ).fetchall()
        groups: dict[tuple[int | None, str], list[tuple]] = {}
        for row in rows:
            groups.setdefault((row[1], row[2]), []).append(row)

        for group in groups.values():
            keep = group[-1]
            ids: set[int] = set()
            for row in group:
                if row[3] is not None:
                    ids.add(int(row[3]))
                raw = row[4]
                if raw:
                    try:
                        data = json.loads(raw)
                    except (TypeError, ValueError):
                        data = None
                    if isinstance(data, list):
                        for value in data:
                            try:
                                ids.add(int(value))
                            except (TypeError, ValueError):
                                continue
            ordered = sorted(ids)
            if len(group) > 1 or keep[4] is None:
                conn.exec_driver_sql(
                    "UPDATE arp_probe_records SET device_id=?, source_device_ids=? WHERE id=?",
                    (ordered[0] if ordered else None, json.dumps(ordered), keep[0]),
                )
            for row in group[:-1]:
                conn.exec_driver_sql(
                    "DELETE FROM arp_probe_records WHERE id=?", (row[0],)
                )


def _migrate_arp_probe_configs_device_nullable() -> None:
    """把旧版 ``arp_probe_configs.device_id`` 的 NOT NULL 约束去掉。

    SQLite 不支持 ``ALTER COLUMN``，因此用「建新表 → 拷数据 → 换名」的方式
    迁移；只在旧约束仍存在时执行，且临时关闭外键检查以保住子表引用。
    """
    import re
    import sqlite3

    conn = sqlite3.connect(str(settings.database.resolved_path), timeout=30, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        columns = {row[1]: row for row in conn.execute("PRAGMA table_info(arp_probe_configs)")}
        if not columns or not columns["device_id"][3]:
            conn.execute("COMMIT")
            return

        if "scope" not in columns:
            conn.execute(
                "ALTER TABLE arp_probe_configs "
                "ADD COLUMN scope VARCHAR(16) NOT NULL DEFAULT 'device'"
            )
            columns = {row[1]: row for row in conn.execute("PRAGMA table_info(arp_probe_configs)")}

        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='arp_probe_configs'"
        ).fetchone()
        if row is None or not row[0]:
            conn.execute("COMMIT")
            return
        create_sql = str(row[0])
        # 只放开 device_id 的非空约束，其余列/默认值/外键保持原样。
        create_sql = re.sub(
            r'("?device_id"?\s+INTEGER)\s+NOT NULL',
            r"\1",
            create_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        create_sql = re.sub(
            r'CREATE\s+TABLE\s+"?arp_probe_configs"?',
            "CREATE TABLE arp_probe_configs__migrate",
            create_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        extras = list(conn.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE tbl_name='arp_probe_configs' AND type IN ('index', 'trigger') AND sql IS NOT NULL"
        ))

        conn.execute("DROP TABLE IF EXISTS arp_probe_configs__migrate")
        conn.execute(create_sql)
        names = [name for name in columns if name != "device_id"] + ["device_id"]
        quoted = ", ".join(f'"{name}"' for name in names)
        conn.execute(
            f"INSERT INTO arp_probe_configs__migrate ({quoted}) "
            f"SELECT {quoted} FROM arp_probe_configs"
        )
        conn.execute("DROP TABLE arp_probe_configs")
        conn.execute("ALTER TABLE arp_probe_configs__migrate RENAME TO arp_probe_configs")
        for _type, _name, sql in extras:
            conn.execute(str(sql))
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        try:
            conn.execute("PRAGMA foreign_keys=ON")
        finally:
            conn.close()
