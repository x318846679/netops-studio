"""打印机自动巡检：状态刷新、异常汇总与巡检报告入库。"""
from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.core.logging import logger
from app.models.printers import Printer, PrinterAlert, PrinterInspection
from app.services import printer_collector, printer_service


def run_inspection(db: Session, trigger: str = "scheduler") -> PrinterInspection:
    """执行一轮巡检并入库；设备侧逐台复用统一采集与告警链路。"""
    printers = list(db.scalars(
        select(Printer).where(Printer.enabled.is_(True)).order_by(Printer.id)
    ).all())
    started_at = printer_collector.now_text()
    counts: Counter[str] = Counter()
    low_toner = 0
    details: list[dict] = []

    for printer in printers:
        item = {
            "printer_id": printer.id, "printer_name": printer.name,
            "ip": printer.ip, "status": "unknown", "reason": None,
            "toner_percent": None, "total_pages": printer.total_pages,
            "diagnosis_summary": "未采集",
        }
        try:
            result = printer_service.refresh_printer(db, printer.id, source="inspection")
            status = result["status"]
            counts[status] += 1
            toner = result.get("toner_percent")
            if toner is not None and toner <= 10:
                low_toner += 1
            item.update({
                "status": status,
                "reason": result.get("last_error"),
                "toner_percent": toner,
                "total_pages": result.get("total_pages") or printer.total_pages,
                "snmp_ok": result.get("snmp_ok", False),
                "print_port_open": result.get("print_port_open", False),
            })
            if status in ("error", "offline", "unknown"):
                report = printer_collector.diagnose(printer)
                item["diagnosis_summary"] = report["summary"]
                item["findings"] = report["findings"][:3]
            else:
                item["diagnosis_summary"] = "设备侧检查正常"
        except Exception as exc:
            logger.warning("打印机 %s 巡检失败：%s", printer.id, exc)
            counts["unknown"] += 1
            item["reason"] = str(exc)[:200]
        details.append(item)

    open_alerts = db.scalar(
        select(func.count()).select_from(PrinterAlert).where(
            PrinterAlert.resolved_at.is_(None)
        )
    ) or 0
    summary = "；".join([
        f"巡检 {len(printers)} 台",
        f"在线/打印中 {counts['online'] + counts['printing']} 台",
        f"故障 {counts['error']} 台",
        f"离线 {counts['offline']} 台",
        f"碳粉偏低 {low_toner} 台",
        f"未关闭告警 {open_alerts} 条",
    ])
    report = PrinterInspection(
        trigger=trigger, total=len(printers),
        online=counts["online"], printing=counts["printing"],
        error=counts["error"], offline=counts["offline"], unknown=counts["unknown"],
        low_toner=low_toner, fault_count=counts["error"] + counts["offline"],
        open_alerts=open_alerts, started_at=started_at,
        finished_at=printer_collector.now_text(), summary=summary, details=details,
    )
    db.add(report)
    db.flush()
    return report


def list_reports(db: Session, limit: int = 50) -> list[PrinterInspection]:
    return list(db.scalars(
        select(PrinterInspection).order_by(PrinterInspection.id.desc()).limit(limit)
    ).all())


def get_report(db: Session, report_id: int) -> PrinterInspection:
    report = db.get(PrinterInspection, report_id)
    if report is None:
        raise NotFoundError(f"巡检报告不存在：{report_id}")
    return report
