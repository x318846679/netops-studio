"""IT 工单定时自动推送企业微信智能表格的调度器。

与 ARP 探测、数据备份调度器一致：在 FastAPI 生命周期内启动一个轻量后台线程，
按固定节拍检查是否达到配置的推送间隔，到期则复用 ``sync_tickets`` 执行增量推送。
单次推送失败只记录状态与日志，不会中断后续调度。
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.tickets import WecomIntegrationSetting
from app.services.wecom_config_service import effective_config, get_config

logger = logging.getLogger("netops.ticket_wecom_scheduler")

#: 调度器检查间隔（秒）
CHECK_INTERVAL_SECONDS = 60

_thread: threading.Thread | None = None
_stop_event = threading.Event()
_fallback_last_attempt: datetime | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _is_due(
    interval_minutes: int, row: WecomIntegrationSetting | None, now: datetime,
) -> bool:
    interval = max(int(interval_minutes or 0), 1)
    if row is not None:
        last = _parse_time(row.last_auto_sync_at)
    else:
        last = _fallback_last_attempt
    if last is None:
        return True
    return (now - last).total_seconds() >= interval * 60


def run_due_sync(db: Session, now: datetime | None = None) -> bool:
    """到期则执行一次自动推送；返回本轮是否实际执行。"""
    from app.services import ticket_wecom_service

    current = now or _now()
    cfg = effective_config(db)
    if not cfg.enabled or not cfg.auto_sync_enabled or not cfg.effective_webhook:
        return False
    row = get_config(db)
    if not _is_due(cfg.auto_sync_interval_minutes, row, current):
        return False
    if row is None:
        # 仅通过 YAML/环境变量配置时也落一条配置行，用于持久化最近推送状态
        row = WecomIntegrationSetting(
            id=1,
            enabled=cfg.enabled,
            text_field=cfg.text_field,
            urgency_field=cfg.urgency_field,
            status_field=cfg.status_field,
            start_field=cfg.start_field,
            end_field=cfg.end_field,
            assignee_field=cfg.assignee_field,
            minutes_field=cfg.minutes_field,
            merge_group_field=cfg.merge_group_field,
            related_field=cfg.related_field,
            timeout_seconds=cfg.timeout_seconds,
            auto_sync_enabled=cfg.auto_sync_enabled,
            auto_sync_interval_minutes=cfg.auto_sync_interval_minutes,
        )
        db.add(row)
        db.commit()

    message: str
    try:
        result = ticket_wecom_service.sync_tickets(db)
        message = result.message
        if result.failed:
            logger.warning("企微定时推送部分失败：%s", message)
        else:
            logger.info("企微定时推送完成：%s", message)
    except Exception as exc:
        db.rollback()
        message = f"自动推送失败：{exc}"[:500]
        logger.warning("企微定时推送失败：%s", exc)

    stamp = current.isoformat()
    stored = db.get(WecomIntegrationSetting, 1)
    if stored is not None:
        stored.last_auto_sync_at = stamp
        stored.last_auto_sync_message = message[:500]
        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("记录企微定时推送状态失败")
    else:
        global _fallback_last_attempt
        _fallback_last_attempt = current
    return True


def _loop() -> None:
    from app.core.database import SessionLocal

    while not _stop_event.is_set():
        db = SessionLocal()
        try:
            run_due_sync(db)
        except Exception:
            logger.exception("企微定时推送调度轮次异常")
            db.rollback()
        finally:
            db.close()
        _stop_event.wait(CHECK_INTERVAL_SECONDS)


def start_scheduler() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, name="ticket-wecom-scheduler", daemon=True)
    _thread.start()
    logger.info("企微工单定时推送调度器已启动，检查间隔 %s 秒", CHECK_INTERVAL_SECONDS)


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


__all__ = [
    "CHECK_INTERVAL_SECONDS",
    "run_due_sync",
    "scheduler_status",
    "start_scheduler",
    "stop_scheduler",
]
