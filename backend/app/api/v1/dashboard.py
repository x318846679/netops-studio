"""首页仪表盘 API（第一阶段：仅返回真实数据库统计）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.auth import User
from app.models.assets import Device, Rack, RackInstallation
from app.models.network import AuditLog, IpAddress, IpPrefix, Link

router = APIRouter(prefix="/dashboard", tags=["仪表盘"])


def _count_active(db: Session, model, status_value: str) -> int:
    return db.query(model).filter(model.status == status_value).count()


@router.get("/summary", summary="仪表盘统计")
def summary(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, object]:
    devices_total = db.query(Device).count()
    links_total = db.query(Link).count()
    prefixes_total = db.query(IpPrefix).count()
    racks_total = db.query(Rack).count()

    ip_total = db.query(IpAddress).count()
    ip_used = db.query(IpAddress).filter(IpAddress.status.in_(["allocated", "used", "reserved"])).count()
    ip_usage = round(ip_used / ip_total * 100, 1) if ip_total else 0.0

    rack_capacity = sum(r.total_u for r in db.query(Rack).all())
    rack_used = sum(inst.height_u for inst in db.query(RackInstallation).all())
    rack_usage = round(rack_used / rack_capacity * 100, 1) if rack_capacity else 0.0

    recent = (
        db.query(AuditLog)
        .order_by(AuditLog.id.desc())
        .limit(8)
        .all()
    )

    return {
        "devices_total": devices_total,
        "devices_online": _count_active(db, Device, "online"),
        "devices_offline": _count_active(db, Device, "offline"),
        "links_total": links_total,
        "links_fault": db.query(Link).filter(Link.status == "down").count(),
        "prefixes_total": prefixes_total,
        "ip_total": ip_total,
        "ip_usage_percent": ip_usage,
        "racks_total": racks_total,
        "rack_usage_percent": rack_usage,
        "recent_activities": [
            {
                "id": r.id,
                "username": r.username,
                "action": r.action,
                "result": r.result,
                "created_at": r.created_at,
            }
            for r in recent
        ],
    }
