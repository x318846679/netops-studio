"""公开首页 API：无需登录，仅返回已公开发布的模块内容。"""
from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.audit.service import log_action
from app.core.config import settings
from app.models.printers import PrinterDriver
from app.models.tasks import ModulePublication
from app.schemas.tasks import IT_TASK_MODULE_KEY, PublicHomeOut, PublicModuleOut
from app.schemas.tickets import GuestTicketCreate, GuestTicketReceipt
from app.services import printer_service, task_service, ticket_service

router = APIRouter(prefix="/public", tags=["公开首页"])

DEFAULT_PUBLIC_TITLE = "IT 项目管理进度"
GUEST_RATE_LIMIT_PER_HOUR = 10
_GUEST_SUBMISSIONS: dict[str, list[float]] = {}
_GUEST_LOCK = threading.Lock()


def _guard_guest_rate(request: Request) -> str:
    """轻量 IP 限流，避免公开入口被刷单；重启后计数清空。"""
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    with _GUEST_LOCK:
        recent = [stamp for stamp in _GUEST_SUBMISSIONS.get(client_ip, []) if now - stamp < 3600]
        if len(recent) >= GUEST_RATE_LIMIT_PER_HOUR:
            raise HTTPException(status_code=429, detail="提交过于频繁，请稍后再试")
        recent.append(now)
        _GUEST_SUBMISSIONS[client_ip] = recent
    return client_ip


@router.post("/tickets", response_model=GuestTicketReceipt, summary="游客发起工单")
def create_guest_ticket(
    payload: GuestTicketCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> GuestTicketReceipt:
    client_ip = _guard_guest_rate(request)
    receipt = ticket_service.create_guest_ticket(db, payload)
    log_action(
        db, "ticket.guest_create", username="guest", client_ip=client_ip,
        target_type="it_ticket", target_id=receipt.id,
        after={"code": receipt.code, "status": receipt.status},
        commit=False,
    )
    db.commit()
    return receipt


@router.get("/home", response_model=PublicHomeOut, summary="公开首页数据")
def public_home(db: Session = Depends(get_db)) -> PublicHomeOut:
    """返回已公开发布的模块内容；未发布的模块不会出现在响应中。"""
    modules: list[PublicModuleOut] = []
    publication = db.get(ModulePublication, IT_TASK_MODULE_KEY)
    if publication is not None and publication.published:
        modules.append(
            PublicModuleOut(
                module_key=publication.module_key,
                title=publication.title or DEFAULT_PUBLIC_TITLE,
                tasks=task_service.public_tasks(db, IT_TASK_MODULE_KEY),
            )
        )
    return PublicHomeOut(
        app_name=settings.app.name,
        published=modules,
        ticket_board=ticket_service.public_ticket_board(db),
    )


@router.get("/printers/{printer_id}", summary="员工自助：打印机公开信息")
def public_printer(printer_id: int, db: Session = Depends(get_db)):
    """扫码后获取的最小必要信息，不包含管理密码与 SNMP Community。"""
    printer = printer_service._get_printer(db, printer_id)
    driver = db.get(PrinterDriver, printer.driver_id) if printer.driver_id else None
    return {
        "id": printer.id,
        "name": printer.name,
        "code": printer.code,
        "brand": printer.brand,
        "model": printer.model,
        "location": printer.location,
        "ip": printer.ip,
        "status": printer.status,
        "driver": (
            {"id": driver.id, "name": driver.name, "file_name": driver.file_name}
            if driver else None
        ),
    }


@router.get("/printers/{printer_id}/connect.ps1", summary="员工自助：一键直连脚本")
def public_printer_connect(printer_id: int, request: Request, db: Session = Depends(get_db)):
    printer = printer_service._get_printer(db, printer_id)
    path = printer_service.generate_config_package(db, printer_id, str(request.base_url))
    return FileResponse(path, filename=f"{printer.name}_一键直连.ps1", media_type="text/plain")
