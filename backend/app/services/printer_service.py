"""打印机管理业务层：台账、状态刷新、耗材/驱动、远程操作与测试打印。"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import PROJECT_ROOT
from app.core.database import SessionLocal
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import logger
from app.models.printers import (
    Printer, PrinterAlert, PrinterConsumable, PrinterConsumableChange,
    PrinterDriver, PrinterTestPrint,
)
from app.schemas.printers import ConsumableChangeIn, ConsumableIn, PrinterCreate, PrinterUpdate
from app.security import credential_vault
from app.services import printer_alert_service, printer_collector, printer_history_service, printer_ipp

PRINTER_DIR = PROJECT_ROOT / "resources" / "printers"
DRIVER_DIR = PRINTER_DIR / "drivers"
PACKAGE_DIR = PRINTER_DIR / "packages"
QR_DIR = PRINTER_DIR / "qr"
for _dir in (PRINTER_DIR, DRIVER_DIR, PACKAGE_DIR, QR_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

ALLOWED_DRIVER_SUFFIXES = {".zip", ".exe", ".inf", ".cab", ".msi"}


def _get_printer(db: Session, printer_id: int) -> Printer:
    printer = db.get(Printer, printer_id)
    if printer is None:
        raise NotFoundError(f"打印机不存在：{printer_id}")
    return printer


def list_printers(db: Session, keyword: str | None = None, status: str | None = None,
                  brand: str | None = None) -> list[Printer]:
    stmt = select(Printer)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            Printer.name.like(like) | Printer.code.like(like) | Printer.ip.like(like)
            | Printer.model.like(like) | Printer.location.like(like)
        )
    if status:
        stmt = stmt.where(Printer.status == status)
    if brand:
        stmt = stmt.where(Printer.brand == brand)
    return list(db.scalars(stmt.order_by(Printer.id)).all())


def _apply_pjl_password(printer: Printer, password: str | None) -> None:
    """加密写入 PJL 作业密码；None 表示不改，空串表示清除。"""
    if password is None:
        return
    if password == "":
        printer.pjl_password_cipher = None
        printer.pjl_password_nonce = None
        printer.pjl_password_key_source = None
        return
    ciphertext, nonce, key_source = credential_vault.encrypt_secret(password)
    printer.pjl_password_cipher = ciphertext
    printer.pjl_password_nonce = nonce
    printer.pjl_password_key_source = key_source


def create_printer(db: Session, payload: PrinterCreate, user_id: int | None = None) -> Printer:
    if db.scalar(select(Printer).where(Printer.code == payload.code)):
        raise ConflictError(f"资产编号已存在：{payload.code}")
    data = payload.model_dump()
    pjl_password = data.pop("pjl_password", None)
    printer = Printer(**data, created_by_id=user_id)
    _apply_pjl_password(printer, pjl_password)
    db.add(printer)
    db.flush()
    return printer


def update_printer(db: Session, printer_id: int, payload: PrinterUpdate) -> Printer:
    printer = _get_printer(db, printer_id)
    data = payload.model_dump(exclude_unset=True)
    pjl_password = data.pop("pjl_password", None)
    if "code" in data and data["code"] != printer.code:
        if db.scalar(select(Printer).where(Printer.code == data["code"])):
            raise ConflictError(f"资产编号已存在：{data['code']}")
    for key, value in data.items():
        setattr(printer, key, value)
    _apply_pjl_password(printer, pjl_password)
    db.flush()
    return printer


def delete_printer(db: Session, printer_id: int) -> None:
    printer = _get_printer(db, printer_id)
    db.delete(printer)
    db.flush()


def get_dashboard(db: Session) -> dict:
    printers = list_printers(db)
    counts = {
        "online": sum(1 for p in printers if p.status in ("online", "printing")),
        "offline": sum(1 for p in printers if p.status == "offline"),
        "error": sum(1 for p in printers if p.status == "error"),
        "low_toner": sum(1 for p in printers if p.toner_percent is not None and p.toner_percent <= 20),
        "open_alerts": len(db.scalars(
            select(PrinterAlert).where(PrinterAlert.resolved_at.is_(None))
        ).all()),
    }
    return {"total": len(printers), **counts, "items": printers}


def refresh_printer(db: Session, printer_id: int, source: str = "poll") -> dict:
    """采集并落库单台打印机状态，同时记录状态事件与告警。"""
    printer = _get_printer(db, printer_id)
    result = printer_collector.collect(printer)
    # 首次采集时根据 sysDescr 自动识别品牌，减少手工录入
    if not printer.brand and result.get("sys_descr"):
        description = result["sys_descr"].lower()
        for keyword, brand in (
            ("hewlett", "HP"), ("hp ", "HP"), ("brother", "Brother"),
            ("kyocera", "京瓷"), ("canon", "Canon"), ("epson", "Epson"),
            ("lexmark", "Lexmark"), ("xerox", "Xerox"), ("ricoh", "理光"),
            ("samsung", "Samsung"), ("deli", "得力"),
        ):
            if keyword in description:
                printer.brand = brand
                break
    printer.status = result["status"]
    printer.toner_percent = result["toner_percent"]
    printer.drum_percent = result["drum_percent"]
    if result["total_pages"] is not None:
        printer.total_pages = result["total_pages"]
    printer.last_error = result["last_error"]
    printer.last_seen_at = result["last_seen_at"]
    db.flush()
    printer_history_service.record_event(db, printer, result, source)

    if result["error_codes"]:
        printer_alert_service.record_alert(
            db, printer, "fault:" + "|".join(result["error_codes"]),
            "、".join(result["error_codes"]), level="error",
        )
    else:
        printer_alert_service.resolve_printer_alerts(db, printer.id)

    if result["toner_percent"] is not None and result["toner_percent"] <= 10:
        printer_alert_service.record_alert(
            db, printer, "toner_low", f"碳粉/墨水剩余 {result['toner_percent']}%"
        )
    return result


def diagnose_printer(db: Session, printer_id: int) -> dict:
    """执行一键诊断（设备侧），只读取不写库。"""
    printer = _get_printer(db, printer_id)
    report = printer_collector.diagnose(printer)
    return {
        "printer_id": printer.id,
        "printer_name": printer.name,
        "oid_overrides": dict(printer.oid_overrides or {}),
        **report,
    }


def refresh_all(db: Session) -> int:
    count = 0
    for printer in list_printers(db):
        if not printer.enabled:
            continue
        try:
            refresh_printer(db, printer.id)
            count += 1
        except Exception as exc:  # 单台失败不影响其余设备
            logger.warning("打印机 %s 采集失败：%s", printer.id, exc)
            db.rollback()
    return count


# ---------- 耗材 ----------

def list_consumables(db: Session, printer_id: int) -> list[PrinterConsumable]:
    _get_printer(db, printer_id)
    return list(db.scalars(
        select(PrinterConsumable).where(PrinterConsumable.printer_id == printer_id)
    ).all())


def add_consumable(db: Session, printer_id: int, payload: ConsumableIn) -> PrinterConsumable:
    _get_printer(db, printer_id)
    item = PrinterConsumable(printer_id=printer_id, **payload.model_dump())
    db.add(item)
    db.flush()
    return item


def delete_consumable(db: Session, printer_id: int, consumable_id: int) -> None:
    item = db.get(PrinterConsumable, consumable_id)
    if item is None or item.printer_id != printer_id:
        raise NotFoundError(f"耗材记录不存在：{consumable_id}")
    db.delete(item)
    db.flush()


def add_consumable_change(db: Session, printer_id: int,
                          payload: ConsumableChangeIn) -> PrinterConsumableChange:
    printer = _get_printer(db, printer_id)
    change = PrinterConsumableChange(printer_id=printer_id, **payload.model_dump())
    if not change.changed_at:
        change.changed_at = printer_collector.now_text()
    db.add(change)
    db.flush()
    return change


def printer_cost(db: Session, printer_id: int) -> dict:
    printer = _get_printer(db, printer_id)
    changes = list(db.scalars(
        select(PrinterConsumableChange)
        .where(PrinterConsumableChange.printer_id == printer_id)
        .order_by(PrinterConsumableChange.created_at.desc())
    ).all())
    total_cost = sum(float(c.unit_cost) * c.quantity for c in changes)
    return {
        "printer_id": printer.id,
        "printer_name": printer.name,
        "total_pages": printer.total_pages,
        "consumable_cost": round(total_cost, 2),
        "cost_per_page": round(total_cost / printer.total_pages, 4) if printer.total_pages else None,
        "change_count": len(changes),
        "changes": changes,
    }


# ---------- 驱动 ----------

def list_drivers(db: Session) -> list[PrinterDriver]:
    return list(db.scalars(select(PrinterDriver).order_by(PrinterDriver.id)).all())


def save_driver_file(content: bytes, original_name: str) -> tuple[str, str]:
    suffix = Path(original_name or "").suffix.lower()
    if suffix not in ALLOWED_DRIVER_SUFFIXES:
        raise ConflictError("仅支持 zip/exe/inf/cab/msi 格式的驱动包")
    if len(content) > 200 * 1024 * 1024:
        raise ConflictError("驱动包不能超过 200 MB")
    filename = f"driver_{uuid.uuid4().hex[:12]}{suffix}"
    (DRIVER_DIR / filename).write_bytes(content)
    return filename, Path(original_name).name


def bind_driver(db: Session, printer_id: int, driver_id: int | None) -> Printer:
    printer = _get_printer(db, printer_id)
    if driver_id is not None and db.get(PrinterDriver, driver_id) is None:
        raise NotFoundError(f"驱动不存在：{driver_id}")
    printer.driver_id = driver_id
    db.flush()
    return printer


def apply_oid_override(db: Session, printer_id: int, key: str, oid: str) -> Printer:
    """人工确认后应用单个 OID 覆盖；其他覆盖项保持不变。"""
    allowed = {name for name, _oid, _label in printer_collector.COMPATIBILITY_OIDS}
    if key not in allowed:
        raise ConflictError(f"不支持覆盖该字段：{key}")
    normalized = printer_collector.normalize_oid(oid)
    printer = _get_printer(db, printer_id)
    overrides = dict(printer.oid_overrides or {})
    overrides[key] = normalized
    printer.oid_overrides = overrides
    db.flush()
    return printer


# ---------- 远程操作 ----------

def get_queue(printer_id: int) -> dict:
    """查询设备内部打印队列（IPP Get-Jobs，只读）。"""
    printer = _get_printer_for_io(printer_id)
    result = printer_ipp.get_jobs(printer.ip, timeout=float(printer.snmp_timeout or 3.0))
    result["printer_id"] = printer_id
    result["queried_at"] = printer_collector.now_text()
    return result


def clear_jobs(printer_id: int) -> str:
    printer = _get_printer_for_io(printer_id)
    pjl_password = None
    if printer.pjl_password_cipher:
        try:
            pjl_password = credential_vault.decrypt_secret(
                printer.pjl_password_cipher,
                printer.pjl_password_nonce or "",
                printer.pjl_password_key_source or "",
            )
        except credential_vault.CredentialVaultError:
            raise RuntimeError("PJL 作业密码无法解密，请检查凭据主密钥或在台账中重新录入密码")
    return printer_collector.clear_jobs(printer, pjl_password=pjl_password)


def send_test_print(db: Session, printer_id: int, operator_id: int | None) -> PrinterTestPrint:
    printer = _get_printer(db, printer_id)
    record = PrinterTestPrint(
        printer_id=printer.id, status="running", pages_before=printer.total_pages,
        started_at=printer_collector.now_text(), operator_id=operator_id,
        message="测试页已发送，正在追踪打印状态…",
    )
    db.add(record)
    db.flush()
    printer_collector.send_test_page(printer)
    return record


def _get_printer_for_io(printer_id: int) -> Printer:
    """独立 Session 读取，供后台线程/IO 操作使用。"""
    db = SessionLocal()
    try:
        return _get_printer(db, printer_id)
    finally:
        db.close()


def track_test_print(printer_id: int, record_id: int, timeout_seconds: int = 25) -> PrinterTestPrint:
    """后台追踪测试打印结果：页数 +1 且状态恢复就绪 => 成功。"""
    db = SessionLocal()
    try:
        record = db.get(PrinterTestPrint, record_id)
        printer = db.get(Printer, printer_id)
        if record is None or printer is None:
            return None
        deadline = time.monotonic() + timeout_seconds
        last_result = None
        while time.monotonic() < deadline:
            time.sleep(2)
            try:
                last_result = printer_collector.collect(printer)
            except Exception as exc:
                logger.warning("测试打印状态追踪失败：%s", exc)
                continue
            if last_result["error_codes"] and any(
                word in "、".join(last_result["error_codes"])
                for word in ("卡纸", "缺纸")
            ):
                record.status = "failed"
                record.message = (
                    f"测试打印失败：检测到【{'、'.join(last_result['error_codes'])}】，请继续排查"
                )
                break
            pages_after = last_result.get("total_pages")
            status_after = last_result.get("status")
            if pages_after and pages_after > record.pages_before and status_after in ("online", "unknown"):
                record.status = "success"
                record.message = "测试打印成功：设备已正常出纸，状态恢复就绪"
                record.pages_after = pages_after
                record.status_after = status_after
                break
        else:
            record.status = "failed"
            record.message = "测试打印失败：通信超时或未检测到出纸，请继续排查"
        if last_result:
            record.pages_after = last_result.get("total_pages")
            record.status_after = last_result.get("status")
        record.finished_at = printer_collector.now_text()
        db.commit()
        return record
    finally:
        db.close()


def list_test_prints(db: Session, printer_id: int | None = None) -> list[PrinterTestPrint]:
    stmt = select(PrinterTestPrint)
    if printer_id is not None:
        stmt = stmt.where(PrinterTestPrint.printer_id == printer_id)
    return list(db.scalars(stmt.order_by(PrinterTestPrint.id.desc()).limit(50)).all())


# ---------- 一键直连配置包 / 二维码 ----------

def self_service_url(printer: Printer, base_url: str) -> str:
    return f"{base_url.rstrip('/')}/printer-self-service/{printer.id}"


def config_script(printer: Printer, driver: PrinterDriver | None, base_url: str) -> str:
    """生成 Windows 一键直连 PowerShell 脚本（需以管理员身份运行）。"""
    port_name = f"IP_{printer.ip.replace('.', '_')}"
    driver_name = driver.name if driver else printer.model or printer.brand or "Generic / Text Only"
    download_line = ""
    if driver:
        file_url = f"{base_url.rstrip('/')}/api/v1/printers/drivers/{driver.id}/download"
        download_line = (
            f'Invoke-WebRequest -Uri "{file_url}" -OutFile "$env:TEMP\\{driver.file_name}"\n'
            f'Expand-Archive -Path "$env:TEMP\\{driver.file_name}" '
            f'-DestinationPath "$env:TEMP\\printer-driver-{driver.id}" -Force\n'
            f'Add-PrinterDriver -Name "{driver_name}" '
            f'-InfPath "$env:TEMP\\printer-driver-{driver.id}\\driver.inf" -ErrorAction SilentlyContinue\n'
        )
    return f"""# NetOps Studio 一键直连配置包 — {printer.name}
# 请以管理员身份运行 PowerShell；脚本自动创建 TCP/IP 端口、安装驱动并设为默认打印机
$ErrorActionPreference = 'Stop'
$portName = '{port_name}'
$printerName = '{printer.name}'
$driverName = '{driver_name}'
{download_line}
if (-not (Get-PrinterPort -Name $portName -ErrorAction SilentlyContinue)) {{
    Add-PrinterPort -Name $portName -PrinterHostAddress '{printer.ip}'
}}
if (-not (Get-PrinterDriver -Name $driverName -ErrorAction SilentlyContinue)) {{
    Add-PrinterDriver -Name $driverName
}}
if (-not (Get-Printer -Name $printerName -ErrorAction SilentlyContinue)) {{
    Add-Printer -Name $printerName -DriverName $driverName -PortName $portName
}}
RUNDLL32.EXE PRINTUI.DLL,PrintUIEntry /y /n "$printerName"
Write-Host "已配置并设为默认打印机：$printerName"
"""


def generate_config_package(db: Session, printer_id: int, base_url: str) -> Path:
    printer = _get_printer(db, printer_id)
    driver = db.get(PrinterDriver, printer.driver_id) if printer.driver_id else None
    filename = f"printer_{printer.id}_connect.ps1"
    path = PACKAGE_DIR / filename
    path.write_text(config_script(printer, driver, base_url), encoding="utf-8")
    return path


def generate_qrcode(db: Session, printer_id: int, base_url: str) -> Path:
    import qrcode
    import qrcode.image.svg

    printer = _get_printer(db, printer_id)
    path = QR_DIR / f"printer_{printer.id}.svg"
    image = qrcode.make(
        self_service_url(printer, base_url),
        image_factory=qrcode.image.svg.SvgPathImage,
        box_size=8, border=2,
    )
    image.save(str(path))
    return path
