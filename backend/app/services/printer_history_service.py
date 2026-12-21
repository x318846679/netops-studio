"""打印机状态事件、故障时间线与可靠性统计。"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models.printers import Printer, PrinterStatusEvent
from app.services.printer_collector import now_text

FAULT_STATUSES = {"error", "offline"}
STATUS_LABELS = {
    "online": "在线", "printing": "打印中", "error": "故障",
    "offline": "离线", "unknown": "未知", "maintenance": "维护",
}


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _minutes(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds() / 60)


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def record_event(db: Session, printer: Printer, result: dict,
                 source: str = "poll") -> PrinterStatusEvent | None:
    """状态或故障原因变化才落事件，避免定时轮询产生无意义记录。"""
    reason = result.get("last_error") or None
    last = db.scalar(
        select(PrinterStatusEvent)
        .where(PrinterStatusEvent.printer_id == printer.id)
        .order_by(PrinterStatusEvent.id.desc())
    )
    if (last is not None and last.status == result["status"]
            and (last.reason or None) == reason):
        return None
    event = PrinterStatusEvent(
        printer_id=printer.id, status=result["status"], reason=reason,
        total_pages=result.get("total_pages") or 0, source=source,
        occurred_at=now_text(),
    )
    db.add(event)
    db.flush()
    return event


def _event_out(event: PrinterStatusEvent) -> dict:
    return {
        "id": event.id,
        "printer_id": event.printer_id,
        "status": event.status,
        "status_label": STATUS_LABELS.get(event.status, event.status),
        "reason": event.reason,
        "total_pages": event.total_pages,
        "source": event.source,
        "occurred_at": event.occurred_at,
    }


def _intervals(events: list[PrinterStatusEvent], start: datetime,
               end: datetime) -> list[dict]:
    result: list[dict] = []
    for index, event in enumerate(events):
        event_start = _parse(event.occurred_at)
        if event_start is None:
            continue
        event_start = max(event_start, start)
        if index + 1 < len(events):
            event_end = _parse(events[index + 1].occurred_at) or end
            is_open = False
        else:
            event_end = end
            is_open = True
        event_end = min(event_end, end)
        if event_end > event_start:
            result.append({
                "start": event_start, "end": event_end, "status": event.status,
                "reason": event.reason, "open": is_open and event_end == end,
            })
    return result


def _episodes(intervals: list[dict]) -> list[dict]:
    episodes: list[dict] = []
    for item in intervals:
        if item["status"] not in FAULT_STATUSES:
            continue
        if episodes:
            previous = episodes[-1]
            if abs((item["start"] - previous["_end"]).total_seconds()) <= 1:
                previous["_end"] = item["end"]
                previous["status"] = item["status"]
                previous["reason"] = item["reason"] or previous["reason"]
                previous["open"] = item["open"]
                continue
        episodes.append({
            "_start": item["start"], "_end": item["end"], "status": item["status"],
            "reason": item["reason"], "open": item["open"],
        })
    return episodes


def _split_by_day(start: datetime, end: datetime):
    cursor = start
    while cursor < end:
        next_midnight = datetime.combine(cursor.date() + timedelta(days=1), datetime.min.time())
        day_end = min(end, next_midnight)
        yield cursor.date().isoformat(), _minutes(cursor, day_end)
        cursor = day_end


def _empty_trend(start: datetime, end: datetime) -> dict[str, dict]:
    days = min((end.date() - start.date()).days + 1, 366)
    return {
        (start.date() + timedelta(days=index)).isoformat(): {
            "date": (start.date() + timedelta(days=index)).isoformat(),
            "faults": 0, "downtime_minutes": 0.0, "events": 0,
        }
        for index in range(days)
    }


def _trend_list(trend: dict[str, dict]) -> list[dict]:
    return [
        {**item, "downtime_minutes": _rounded(item["downtime_minutes"])}
        for item in trend.values()
    ]


def build_timeline(db: Session, printer_id: int, days: int = 30) -> dict:
    """按状态事件重建故障时间线、可用率、MTTR 与每日趋势。"""
    printer = db.get(Printer, printer_id)
    if printer is None:
        raise NotFoundError(f"打印机不存在：{printer_id}")

    end = datetime.now()
    start = end - timedelta(days=days)
    events = list(db.scalars(
        select(PrinterStatusEvent)
        .where(
            PrinterStatusEvent.printer_id == printer_id,
            PrinterStatusEvent.occurred_at >= _iso(start),
        )
        .order_by(PrinterStatusEvent.occurred_at, PrinterStatusEvent.id)
    ).all())

    spans = _intervals(events, start, end)
    faults = _episodes(spans)
    trend = _empty_trend(start, end)
    for event in events:
        day = trend.get(event.occurred_at[:10])
        if day is not None:
            day["events"] += 1
    for fault in faults:
        day = trend.get(_iso(fault["_start"])[:10])
        if day is not None:
            day["faults"] += 1
    for span in spans:
        if span["status"] not in FAULT_STATUSES:
            continue
        for day_key, minutes in _split_by_day(span["start"], span["end"]):
            if day_key in trend:
                trend[day_key]["downtime_minutes"] += minutes

    observed = sum(_minutes(item["start"], item["end"]) for item in spans)
    downtime = sum(_minutes(item["_start"], item["_end"]) for item in faults)
    completed = [_minutes(item["_start"], item["_end"]) for item in faults if not item["open"]]
    mttr = sum(completed) / len(completed) if completed else None
    availability = (observed - downtime) * 100 / observed if observed > 0 else None

    episode_items = [
        {
            "started_at": _iso(item["_start"]),
            "ended_at": None if item["open"] else _iso(item["_end"]),
            "duration_minutes": _rounded(_minutes(item["_start"], item["_end"])),
            "status": item["status"],
            "status_label": STATUS_LABELS.get(item["status"], item["status"]),
            "reason": item["reason"],
            "ongoing": item["open"],
        }
        for item in faults
    ]
    return {
        "printer_id": printer.id,
        "printer_name": printer.name,
        "events": [_event_out(event) for event in events],
        "episodes": episode_items,
        "stats": {
            "window_days": days,
            "window_start": _iso(start),
            "window_end": _iso(end),
            "fault_count": len(faults),
            "mttr_minutes": _rounded(mttr),
            "downtime_minutes": _rounded(downtime),
            "availability_percent": _rounded(availability),
            "fault_rate_per_day": round(len(faults) / max(days, 1), 2),
            "observed_minutes": _rounded(observed),
            "trend": _trend_list(trend),
        },
    }


def build_overview(db: Session, days: int = 30) -> dict:
    """全部启用打印机的可靠性概览，用于运维周报视图。"""
    printers = list(db.scalars(
        select(Printer).where(Printer.enabled.is_(True)).order_by(Printer.id)
    ).all())
    items: list[dict] = []
    trend: dict[str, dict] = {}
    for printer in printers:
        data = build_timeline(db, printer.id, days)
        stats = data["stats"]
        items.append({
            "printer_id": printer.id,
            "printer_name": printer.name,
            "ip": printer.ip,
            "status": printer.status,
            "status_label": STATUS_LABELS.get(printer.status, printer.status),
            "stats": stats,
        })
        if not trend:
            trend = {item["date"]: dict(item) for item in stats["trend"]}
            continue
        for item in stats["trend"]:
            current = trend.get(item["date"])
            if current is None:
                continue
            current["faults"] += item["faults"]
            current["events"] += item["events"]
            current["downtime_minutes"] += item["downtime_minutes"] or 0

    mttr_values = [
        item["stats"]["mttr_minutes"] for item in items
        if item["stats"]["mttr_minutes"] is not None
    ]
    availability_values = [
        item["stats"]["availability_percent"] for item in items
        if item["stats"]["availability_percent"] is not None
    ]
    summary = {
        "printer_count": len(items),
        "fault_count": sum(item["stats"]["fault_count"] for item in items),
        "downtime_minutes": _rounded(sum(item["stats"]["downtime_minutes"] for item in items)),
        "mttr_minutes": (
            _rounded(sum(mttr_values) / len(mttr_values)) if mttr_values else None
        ),
        "availability_percent": (
            _rounded(sum(availability_values) / len(availability_values))
            if availability_values else None
        ),
    }
    return {
        "days": days,
        "items": items,
        "summary": summary,
        "trend": _trend_list(trend),
    }
