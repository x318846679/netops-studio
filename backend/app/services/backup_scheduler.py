"""站点共享目录自动备份调度器。

按站点配置的周期检查到期备份，执行与手动备份完全相同的本地快照 + 共享目录
复制链路。单个站点失败不影响其他站点。
"""
from __future__ import annotations

import logging
import threading

from sqlalchemy.orm import Session

logger = logging.getLogger("netops.backup_scheduler")

CHECK_INTERVAL_SECONDS = 60

_thread: threading.Thread | None = None
_stop_event = threading.Event()


def _run_once(db: Session) -> int:
    from app.services import data_backup_service

    try:
        due = data_backup_service.due_configs(db)
    except Exception:
        logger.exception("读取到期备份配置失败")
        db.rollback()
        return 0

    executed = 0
    for site_id in due:
        try:
            result = data_backup_service.backup_site(db, site_id, trigger="auto")
            executed += 1
            logger.info("自动备份完成：站点 #%s -> %s", site_id, result.file_path)
        except Exception as exc:
            db.rollback()
            logger.warning("自动备份失败：站点 #%s %s", site_id, exc)
    return executed


def _loop() -> None:
    from app.core.database import SessionLocal

    while not _stop_event.is_set():
        db = SessionLocal()
        try:
            _run_once(db)
        except Exception:
            logger.exception("自动备份调度轮次异常")
        finally:
            db.close()
        _stop_event.wait(CHECK_INTERVAL_SECONDS)


def start_scheduler() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, name="data-backup-scheduler", daemon=True)
    _thread.start()
    logger.info("站点共享目录备份调度器已启动，检查间隔 %s 秒", CHECK_INTERVAL_SECONDS)


def stop_scheduler() -> None:
    global _thread
    _stop_event.set()
    thread = _thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=5)
    _thread = None


def scheduler_status() -> dict[str, object]:
    return {
        "running": _thread is not None and _thread.is_alive(),
        "check_interval_seconds": CHECK_INTERVAL_SECONDS,
    }


__all__ = ["CHECK_INTERVAL_SECONDS", "scheduler_status", "start_scheduler", "stop_scheduler"]
