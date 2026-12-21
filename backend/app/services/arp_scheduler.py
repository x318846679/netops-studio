"""ARP 在线探测的定时调度器。

项目不引入 APScheduler 等外部调度框架，而是在 FastAPI 生命周期内启动一个
轻量后台线程：按固定节拍检查哪些 ARP 探测配置已到期，到期则执行一次探测。

设计要点：
- **只读约束**：探测命令走 :mod:`app.services.collector_service` 的执行入口，
  命令必须通过只读白名单校验，绝不改写设备配置。
- **失败隔离**：单个配置探测失败只记录状态，不影响其它配置，也不中断调度循环。
- **可停止**：应用关闭时通过 :func:`stop_scheduler` 干净退出，不留残留线程。
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from sqlalchemy.orm import Session

logger = logging.getLogger("netops.arp_scheduler")

#: 调度器检查间隔（秒）
CHECK_INTERVAL_SECONDS = 60

_thread: threading.Thread | None = None
_stop_event = threading.Event()


def _run_once(db: Session) -> int:
    """执行一轮到期探测，返回成功执行的配置数。"""
    from app.services import arp_probe_service

    executed = 0
    try:
        configs = arp_probe_service.due_configs(db)
    except Exception:
        logger.exception("读取到期 ARP 探测配置失败")
        return 0

    for config in configs:
        try:
            result = arp_probe_service.run_probe(db, config, apply_to_ipam=True)
            db.commit()
            executed += 1
            logger.info(
                "ARP 探测完成：配置 #%s 范围 %s，观测 %s 条，在线 %s，离线 %s，设备成功/失败 %s/%s",
                config.id, result.get("scope", "device"), result["total"], result["online"],
                result["offline"], result.get("devices_succeeded", 1), result.get("devices_failed", 0),
            )
        except Exception as exc:
            db.rollback()
            try:
                config.last_run_at = datetime.now(timezone.utc).isoformat()
                config.last_status = "failed"
                config.last_message = str(exc)[:255]
                db.commit()
            except Exception:
                db.rollback()
            logger.warning("ARP 探测失败：配置 #%s %s", config.id, exc)
    return executed


def _loop() -> None:
    from app.core.database import SessionLocal

    while not _stop_event.is_set():
        db = SessionLocal()
        try:
            _run_once(db)
        except Exception:
            logger.exception("ARP 调度轮次异常")
        finally:
            db.close()
        _stop_event.wait(CHECK_INTERVAL_SECONDS)


def start_scheduler() -> None:
    """启动后台调度线程（幂等）。"""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, name="arp-probe-scheduler", daemon=True)
    _thread.start()
    logger.info("ARP 在线探测调度器已启动，检查间隔 %s 秒", CHECK_INTERVAL_SECONDS)


def stop_scheduler() -> None:
    """停止后台调度线程。"""
    global _thread
    _stop_event.set()
    thread = _thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=5)
    _thread = None


def scheduler_status() -> dict[str, object]:
    """调度器运行状态（供前端展示）。"""
    running = _thread is not None and _thread.is_alive()
    return {
        "running": running,
        "check_interval_seconds": CHECK_INTERVAL_SECONDS,
    }


__all__ = [
    "CHECK_INTERVAL_SECONDS",
    "scheduler_status",
    "start_scheduler",
    "stop_scheduler",
]
