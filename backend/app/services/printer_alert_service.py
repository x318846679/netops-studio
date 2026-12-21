"""打印机告警：按打印机+故障键去重，并通过企微/钉钉机器人推送。"""
from __future__ import annotations

from datetime import datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.core.logging import logger
from app.models.printers import PrinterAlert, PrinterAlertSetting
from app.schemas.printers import PrinterAlertSettingIn
from app.services.printer_collector import now_text

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


def get_setting(db: Session) -> PrinterAlertSetting:
    setting = db.scalar(select(PrinterAlertSetting).where(PrinterAlertSetting.id == 1))
    if setting is None:
        setting = PrinterAlertSetting(id=1)
        db.add(setting)
        db.flush()
    return setting


def upsert_setting(db: Session, payload: PrinterAlertSettingIn) -> PrinterAlertSetting:
    setting = get_setting(db)
    for key, value in payload.model_dump().items():
        setattr(setting, key, value)
    db.flush()
    return setting


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def push_webhook(db: Session, message: str) -> tuple[bool, str]:
    """实际推送；未配置时返回 (False, 原因)，不抛给调用方。"""
    setting = get_setting(db)
    if not setting.enabled or not setting.webhook_url:
        return False, "未启用告警推送或未配置 Webhook"
    payload = {"msgtype": "text", "text": {"content": message}}
    try:
        response = httpx.post(
            setting.webhook_url, json=payload, timeout=setting.timeout_seconds
        )
        data = response.json() if response.content else {}
        if response.status_code != 200 or data.get("errcode") not in (0, None):
            return False, f"Webhook 返回异常：{str(data)[:200]}"
        return True, "推送成功"
    except Exception as exc:
        logger.warning("打印机告警推送失败：%s", exc)
        return False, f"推送失败：{exc}"


def record_alert(
    db: Session,
    printer,
    alert_key: str,
    message: str,
    level: str = "warning",
    *,
    allow_repush_minutes: int | None = None,
) -> PrinterAlert | None:
    """记录告警；连续确认达到阈值后才推送，闪断在待确认阶段即被关闭。"""
    setting = get_setting(db)
    limit = max(1, int(setting.require_confirmations or 2))
    alert = db.scalar(
        select(PrinterAlert).where(
            PrinterAlert.printer_id == printer.id, PrinterAlert.alert_key == alert_key
        )
    )
    now = now_text()
    should_push = False
    if alert is None:
        alert = PrinterAlert(
            printer_id=printer.id, alert_key=alert_key, level=level, message=message,
            count=1, confirmations=1 if limit > 1 else limit,
            pending_since=now if limit > 1 else None,
            first_at=now, last_at=now,
        )
        db.add(alert)
        db.flush()
        should_push = limit <= 1
    else:
        last = _parse(alert.last_at)
        previous_message = alert.message
        if alert.resolved_at:
            alert.resolved_at = None
            alert.count = 0
            alert.confirmations = 0
            alert.pending_since = now
            alert.pushed_at = None
        alert.message = message
        alert.level = level
        alert.count += 1
        alert.last_at = now
        if not alert.pushed_at:
            alert.confirmations = (alert.confirmations or 0) + 1
            if alert.confirmations < limit:
                db.flush()
                return None
            alert.pending_since = None
            should_push = True
        else:
            window = allow_repush_minutes
            if window is None:
                window = setting.dedup_minutes
            if last and datetime.now() - last < timedelta(minutes=window) and previous_message == message:
                db.flush()
                return None
            should_push = True

    if should_push:
        ok, _detail = push_webhook(
            db, f"【打印机告警】{printer.name}（{printer.ip}）\n{message}\n时间：{now}"
        )
        if ok:
            alert.pushed_at = now
    db.flush()
    return alert


def resolve_alert(db: Session, alert_id: int) -> PrinterAlert:
    alert = db.get(PrinterAlert, alert_id)
    if alert is None:
        raise NotFoundError(f"告警记录不存在：{alert_id}")
    alert.resolved_at = now_text()
    alert.pending_since = None
    alert.confirmations = 0
    db.flush()
    return alert


def resolve_printer_alerts(db: Session, printer_id: int) -> int:
    """故障恢复后自动关闭该设备仍未解决的告警（含未推送的待确认项）。"""
    alerts = db.scalars(
        select(PrinterAlert).where(
            PrinterAlert.printer_id == printer_id, PrinterAlert.resolved_at.is_(None)
        )
    ).all()
    now = now_text()
    for alert in alerts:
        alert.resolved_at = now
        alert.pending_since = None
        alert.confirmations = 0
    db.flush()
    return len(alerts)


def require_webhook(db: Session) -> str:
    setting = get_setting(db)
    if not setting.enabled or not setting.webhook_url:
        raise ConflictError("请先在打印机告警设置中启用推送并填写 Webhook 地址")
    return setting.webhook_url
