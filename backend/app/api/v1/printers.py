"""打印机管理 API。"""
from __future__ import annotations

import threading

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.core.errors import ConflictError, NotFoundError
from app.models.auth import User
from app.schemas.printers import (
    ConsumableChangeIn, ConsumableIn, DriverBindIn, PrinterAiDiagnosisOut,
    PrinterAlertSettingIn, PrinterCreate, PrinterDiagnosisOut, PrinterInspectionOut,
    PrinterOidApplyIn, PrinterOidProbeIn, PrinterOidProbeOut, PrinterOut,
    PrinterQueueOut, PrinterReliabilityOverviewOut, PrinterTimelineOut, PrinterUpdate,
)
from app.services import (
    printer_ai_service, printer_alert_service, printer_collector,
    printer_history_service, printer_inspection_service, printer_scheduler,
    printer_service,
)

router = APIRouter(prefix="/printers", tags=["打印机管理"])

READ = require_permission("printer:read")
WRITE = require_permission("printer:write")


def _audit_payload(payload) -> dict:
    """审计日志脱敏：不记录 PJL 作业密码明文。"""
    data = payload.model_dump(exclude_unset=True)
    if data.get("pjl_password") is not None:
        data["pjl_password"] = "***" if data["pjl_password"] else "(已清除)"
    return data


@router.get("", summary="打印机列表", response_model=list[PrinterOut])
def list_printers(keyword: str | None = None, status: str | None = None,
                  brand: str | None = None, db: Session = Depends(get_db),
                  _user: User = Depends(READ)):
    return printer_service.list_printers(db, keyword, status, brand)


@router.post("", summary="新增打印机", response_model=PrinterOut)
def create_printer(payload: PrinterCreate, db: Session = Depends(get_db),
                   user: User = Depends(WRITE)):
    printer = printer_service.create_printer(db, payload, user.id)
    log_action(db, "printer.create", user_id=user.id, username=user.username,
               target_type="printer", target_id=printer.id,
               after=_audit_payload(payload), commit=False)
    db.commit()
    db.refresh(printer)
    return printer


@router.get("/dashboard", summary="状态看板")
def dashboard(db: Session = Depends(get_db), _user: User = Depends(READ)):
    return printer_service.get_dashboard(db)


@router.get("/reliability", summary="打印机可靠性趋势总览",
            response_model=PrinterReliabilityOverviewOut)
def reliability_overview(days: int = Query(30, ge=1, le=90),
                         db: Session = Depends(get_db), _user: User = Depends(READ)):
    return printer_history_service.build_overview(db, days)


@router.post("/inspections/run", summary="立即执行一轮巡检",
             response_model=PrinterInspectionOut)
def run_inspection(db: Session = Depends(get_db), _user: User = Depends(WRITE)):
    report = printer_inspection_service.run_inspection(db, "manual")
    db.commit()
    db.refresh(report)
    return report


@router.get("/inspections", summary="巡检报告列表",
            response_model=list[PrinterInspectionOut])
def list_inspections(limit: int = Query(50, ge=1, le=200),
                     db: Session = Depends(get_db), _user: User = Depends(READ)):
    return printer_inspection_service.list_reports(db, limit)


@router.get("/inspections/{report_id}", summary="巡检报告详情",
            response_model=PrinterInspectionOut)
def get_inspection(report_id: int, db: Session = Depends(get_db),
                   _user: User = Depends(READ)):
    return printer_inspection_service.get_report(db, report_id)


@router.get("/alerts", summary="告警记录")
def list_alerts(db: Session = Depends(get_db), _user: User = Depends(READ)):
    alerts = printer_service.get_dashboard(db)["open_alerts"]
    from sqlalchemy import select
    from app.models.printers import Printer, PrinterAlert
    rows = db.execute(
        select(PrinterAlert, Printer.name)
        .join(Printer, Printer.id == PrinterAlert.printer_id)
        .order_by(PrinterAlert.id.desc()).limit(100)
    ).all()
    return {
        "open_alerts": alerts,
        "items": [
            {**{k: getattr(item, k) for k in (
                "id", "printer_id", "alert_key", "level", "message", "count",
                "confirmations", "pending_since",
                "first_at", "last_at", "pushed_at", "resolved_at",
            )}, "printer_name": name}
            for item, name in rows
        ],
    }


@router.post("/alerts/{alert_id}/resolve", summary="关闭告警")
def resolve_alert(alert_id: int, db: Session = Depends(get_db),
                  _user: User = Depends(WRITE)):
    item = printer_alert_service.resolve_alert(db, alert_id)
    db.commit()
    return item


@router.get("/settings", summary="告警推送设置")
def get_alert_setting(db: Session = Depends(get_db), _user: User = Depends(READ)):
    return printer_alert_service.get_setting(db)


@router.put("/settings", summary="保存告警推送设置")
def update_alert_setting(payload: PrinterAlertSettingIn, db: Session = Depends(get_db),
                         _user: User = Depends(WRITE)):
    setting = printer_alert_service.upsert_setting(db, payload)
    db.commit()
    db.refresh(setting)
    return setting


@router.post("/refresh-all", summary="刷新全部打印机状态")
def refresh_all(db: Session = Depends(get_db), _user: User = Depends(WRITE)):
    count = printer_service.refresh_all(db)
    db.commit()
    return {"refreshed": count}


@router.get("/scheduler", summary="采集调度状态")
def scheduler_state(_user: User = Depends(READ)):
    return printer_scheduler.scheduler_status()


@router.get("/test-prints", summary="测试打印记录")
def list_test_prints(printer_id: int | None = None, db: Session = Depends(get_db),
                     _user: User = Depends(READ)):
    return printer_service.list_test_prints(db, printer_id)


@router.get("/drivers", summary="驱动库列表")
def list_drivers(db: Session = Depends(get_db), _user: User = Depends(READ)):
    return printer_service.list_drivers(db)


@router.post("/drivers/upload", summary="上传驱动包")
def upload_driver(name: str = Form(..., description="驱动名称"),
                  brand: str = Form(..., description="品牌"),
                  model: str | None = Form(default=None),
                  os_type: str = Form(default="windows"),
                  version: str | None = Form(default=None),
                  notes: str | None = Form(default=None),
                  file: UploadFile = File(..., description="驱动包文件"),
                  db: Session = Depends(get_db), user: User = Depends(WRITE)):
    from app.models.printers import PrinterDriver
    content = file.file.read(201 * 1024 * 1024)
    filename, display_name = printer_service.save_driver_file(content, file.filename or "")
    driver = PrinterDriver(
        name=name, brand=brand, model=model, os_type=os_type, version=version,
        file_name=display_name, file_path=filename, file_size=len(content),
        notes=notes, uploaded_by_id=user.id,
    )
    db.add(driver)
    db.flush()
    db.commit()
    db.refresh(driver)
    return driver


@router.get("/drivers/{driver_id}/download", summary="下载驱动包")
def download_driver(driver_id: int, db: Session = Depends(get_db),
                    _user: User = Depends(READ)):
    from app.models.printers import PrinterDriver
    driver = db.get(PrinterDriver, driver_id)
    if driver is None:
        raise NotFoundError(f"驱动不存在：{driver_id}")
    path = printer_service.DRIVER_DIR / driver.file_path
    if not path.exists():
        raise ConflictError("驱动文件已丢失，请重新上传")
    return FileResponse(path, filename=driver.file_name)


@router.delete("/drivers/{driver_id}", summary="删除驱动包")
def delete_driver(driver_id: int, db: Session = Depends(get_db),
                  _user: User = Depends(WRITE)):
    from app.models.printers import PrinterDriver
    driver = db.get(PrinterDriver, driver_id)
    if driver is None:
        raise ConflictError("驱动不存在")
    path = printer_service.DRIVER_DIR / driver.file_path
    db.delete(driver)
    db.flush()
    db.commit()
    if path.exists():
        path.unlink(missing_ok=True)
    return {"ok": True}


@router.get("/{printer_id}", summary="打印机详情", response_model=PrinterOut)
def get_printer(printer_id: int, db: Session = Depends(get_db),
                _user: User = Depends(READ)):
    return printer_service._get_printer(db, printer_id)


@router.put("/{printer_id}", summary="更新打印机", response_model=PrinterOut)
def update_printer(printer_id: int, payload: PrinterUpdate, db: Session = Depends(get_db),
                   user: User = Depends(WRITE)):
    printer = printer_service.update_printer(db, printer_id, payload)
    log_action(db, "printer.update", user_id=user.id, username=user.username,
               target_type="printer", target_id=printer.id,
               after=_audit_payload(payload), commit=False)
    db.commit()
    db.refresh(printer)
    return printer


@router.delete("/{printer_id}", summary="删除打印机")
def delete_printer(printer_id: int, db: Session = Depends(get_db),
                   user: User = Depends(WRITE)):
    printer_service.delete_printer(db, printer_id)
    log_action(db, "printer.delete", user_id=user.id, username=user.username,
               target_type="printer", target_id=printer_id, commit=False)
    db.commit()
    return {"ok": True}


@router.post("/{printer_id}/refresh", summary="立即采集单台状态")
def refresh_printer(printer_id: int, db: Session = Depends(get_db),
                    _user: User = Depends(WRITE)):
    result = printer_service.refresh_printer(db, printer_id, source="manual")
    db.commit()
    return result


@router.get("/{printer_id}/timeline", summary="故障时间线与可靠性统计",
            response_model=PrinterTimelineOut)
def printer_timeline(printer_id: int, days: int = Query(30, ge=1, le=90),
                     db: Session = Depends(get_db), _user: User = Depends(READ)):
    return printer_history_service.build_timeline(db, printer_id, days)


@router.post("/{printer_id}/diagnose", summary="一键诊断（设备侧）",
             response_model=PrinterDiagnosisOut)
def diagnose_printer(printer_id: int, db: Session = Depends(get_db),
                     _user: User = Depends(WRITE)):
    return printer_service.diagnose_printer(db, printer_id)


@router.post("/{printer_id}/ai-diagnose", summary="AI 兼容诊断（不可用时规则降级）",
             response_model=PrinterAiDiagnosisOut)
def ai_diagnose_printer(printer_id: int, db: Session = Depends(get_db),
                        user: User = Depends(WRITE)):
    printer = printer_service._get_printer(db, printer_id)
    report = printer_service.diagnose_printer(db, printer_id)
    probe = printer_collector.probe_compatibility(printer)
    result = printer_ai_service.analyze(report, probe)
    log_action(db, "printer.ai_diagnose", user_id=user.id, username=user.username,
               target_type="printer", target_id=printer_id,
               after={"source": result["source"], "score": result["compatibility_score"]},
               commit=False)
    db.commit()
    return {"printer_id": printer.id, "printer_name": printer.name, **result}


@router.post("/{printer_id}/probe-oid", summary="验证单个 SNMP OID",
             response_model=PrinterOidProbeOut)
def probe_oid(printer_id: int, payload: PrinterOidProbeIn,
              db: Session = Depends(get_db), user: User = Depends(WRITE)):
    printer = printer_service._get_printer(db, printer_id)
    result = printer_collector.probe_oid(
        printer.ip, payload.oid, printer.snmp_community or "public",
        float(printer.snmp_timeout or 2.0),
    )
    log_action(db, "printer.oid_probe", user_id=user.id, username=user.username,
               target_type="printer", target_id=printer_id,
               after={"oid": result["oid"], "ok": result["ok"]}, commit=False)
    db.commit()
    return result


@router.post("/{printer_id}/apply-oid", summary="应用经确认的 OID 覆盖",
             response_model=PrinterOut)
def apply_oid(printer_id: int, payload: PrinterOidApplyIn,
              db: Session = Depends(get_db), user: User = Depends(WRITE)):
    printer = printer_service.apply_oid_override(
        db, printer_id, payload.key, payload.oid
    )
    applied = printer.oid_overrides[payload.key]
    log_action(db, "printer.oid_override.apply", user_id=user.id,
               username=user.username, target_type="printer", target_id=printer_id,
               after={payload.key: applied}, commit=False)
    db.commit()
    db.refresh(printer)
    return printer


@router.get("/{printer_id}/consumables", summary="耗材列表")
def list_consumables(printer_id: int, db: Session = Depends(get_db),
                     _user: User = Depends(READ)):
    return printer_service.list_consumables(db, printer_id)


@router.post("/{printer_id}/consumables", summary="新增耗材型号")
def add_consumable(printer_id: int, payload: ConsumableIn, db: Session = Depends(get_db),
                   _user: User = Depends(WRITE)):
    item = printer_service.add_consumable(db, printer_id, payload)
    db.commit()
    db.refresh(item)
    return item


@router.delete("/{printer_id}/consumables/{consumable_id}", summary="删除耗材型号")
def delete_consumable(printer_id: int, consumable_id: int, db: Session = Depends(get_db),
                      _user: User = Depends(WRITE)):
    printer_service.delete_consumable(db, printer_id, consumable_id)
    db.commit()
    return {"ok": True}


@router.post("/{printer_id}/consumables/changes", summary="登记耗材更换")
def add_consumable_change(printer_id: int, payload: ConsumableChangeIn,
                          db: Session = Depends(get_db), _user: User = Depends(WRITE)):
    change = printer_service.add_consumable_change(db, printer_id, payload)
    db.commit()
    db.refresh(change)
    return change


@router.get("/{printer_id}/cost", summary="耗材成本统计")
def printer_cost(printer_id: int, db: Session = Depends(get_db),
                 _user: User = Depends(READ)):
    data = printer_service.printer_cost(db, printer_id)
    return {**data, "changes": data["changes"]}


@router.post("/{printer_id}/bind-driver", summary="绑定驱动")
def bind_driver(printer_id: int, payload: DriverBindIn, db: Session = Depends(get_db),
                _user: User = Depends(WRITE)):
    printer = printer_service.bind_driver(db, printer_id, payload.driver_id)
    db.commit()
    db.refresh(printer)
    return printer


@router.get("/{printer_id}/queue", summary="查看设备内部打印队列",
            response_model=PrinterQueueOut)
def get_queue(printer_id: int, db: Session = Depends(get_db),
              _user: User = Depends(READ)):
    printer_service._get_printer(db, printer_id)
    return printer_service.get_queue(printer_id)


@router.post("/{printer_id}/clear-jobs", summary="远程清空打印队列")
def clear_jobs(printer_id: int, db: Session = Depends(get_db),
               _user: User = Depends(WRITE)):
    printer_service._get_printer(db, printer_id)
    try:
        message = printer_service.clear_jobs(printer_id)
        return {"ok": True, "message": message}
    except Exception as exc:
        return {"ok": False, "message": "远程清理失败", "detail": str(exc)}


@router.post("/{printer_id}/test-print", summary="发起测试打印")
def test_print(printer_id: int, db: Session = Depends(get_db),
               user: User = Depends(WRITE)):
    record = printer_service.send_test_print(db, printer_id, user.id)
    db.commit()
    db.refresh(record)
    threading.Thread(
        target=printer_service.track_test_print,
        args=(printer_id, record.id), daemon=True,
    ).start()
    return record


@router.get("/{printer_id}/config-package", summary="下载一键直连配置包")
def config_package(printer_id: int, request: Request, db: Session = Depends(get_db),
                   _user: User = Depends(READ)):
    printer = printer_service._get_printer(db, printer_id)
    path = printer_service.generate_config_package(db, printer_id, str(request.base_url))
    return FileResponse(path, filename=f"{printer.name}_一键直连.ps1", media_type="text/plain")


@router.get("/{printer_id}/qrcode", summary="自助配置二维码")
def qrcode(printer_id: int, request: Request, db: Session = Depends(get_db),
           _user: User = Depends(READ)):
    printer_service._get_printer(db, printer_id)
    path = printer_service.generate_qrcode(db, printer_id, str(request.base_url))
    return Response(content=path.read_bytes(), media_type="image/svg+xml")
