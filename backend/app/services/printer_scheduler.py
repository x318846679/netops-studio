"""打印机状态轮询调度器（轻量线程 + Event，与其他调度器保持一致）。"""
from __future__ import annotations

import os
import threading

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.logging import logger
from app.services import printer_inspection_service, printer_service

CHECK_INTERVAL_SECONDS = int(os.environ.get("NETOPS_PRINTER_POLL_SECONDS", "60"))
INSPECTION_INTERVAL_HOURS = max(
    1, int(os.environ.get("NETOPS_PRINTER_INSPECTION_HOURS", "6"))
)
INSPECTION_INTERVAL_SECONDS = INSPECTION_INTERVAL_HOURS * 3600
_thread: threading.Thread | None = None
_stop_event = threading.Event()
_inspection_thread: threading.Thread | None = None
_inspection_stop_event = threading.Event()


def _run_once(db: Session) -> int:
    return printer_service.refresh_all(db)


def run_once() -> int:
    db = SessionLocal()
    try:
        return _run_once(db)
    finally:
        db.close()


def _loop() -> None:
    while not _stop_event.is_set():
        db = SessionLocal()
        try:
            _run_once(db)
        except Exception:
            logger.exception("打印机状态轮询异常")
            db.rollback()
        finally:
            db.close()
        _stop_event.wait(CHECK_INTERVAL_SECONDS)


def _inspection_loop() -> None:
    while not _inspection_stop_event.is_set():
        # 启动后先等一个周期，避免服务刚启动就触发告警推送。
        if _inspection_stop_event.wait(INSPECTION_INTERVAL_SECONDS):
            break
        db = SessionLocal()
        try:
            report = printer_inspection_service.run_inspection(db, "scheduler")
            db.commit()
            logger.info("自动巡检完成：报告 %s，%s", report.id, report.summary)
        except Exception:
            logger.exception("打印机自动巡检异常")
            db.rollback()
        finally:
            db.close()


def start_scheduler() -> None:
    global _thread, _inspection_thread
    if _thread is None or not _thread.is_alive():
        _stop_event.clear()
        _thread = threading.Thread(target=_loop, name="printer-poll-scheduler", daemon=True)
        _thread.start()
    if _inspection_thread is None or not _inspection_thread.is_alive():
        _inspection_stop_event.clear()
        _inspection_thread = threading.Thread(
            target=_inspection_loop, name="printer-inspection-scheduler", daemon=True
        )
        _inspection_thread.start()


def stop_scheduler() -> None:
    global _thread, _inspection_thread
    _stop_event.set()
    _inspection_stop_event.set()
    for thread in (_thread, _inspection_thread):
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
    _thread = None
    _inspection_thread = None


def scheduler_status() -> dict:
    return {
        "running": bool(_thread and _thread.is_alive()),
        "check_interval_seconds": CHECK_INTERVAL_SECONDS,
        "inspection_running": bool(_inspection_thread and _inspection_thread.is_alive()),
        "inspection_interval_hours": INSPECTION_INTERVAL_HOURS,
    }
