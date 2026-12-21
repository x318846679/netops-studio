"""机房机柜 API：站点 / 机房 / 机柜 / U 位 / 上架 / PDU。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.racks import (
    InstallationCreate, InstallationOut, InstallationUpdate, PowerConnectionCreate,
    PowerUnitCreate, PowerUnitOut, RackCreate, RackDeleteCheck, RackOut, RackUpdate,
    RackView, RoomCreate, RoomOut, RoomUpdate,
)
from app.services import rack_service

router = APIRouter(prefix="/racks", tags=["机房机柜"])


# ---------- 站点 ----------

@router.get("/sites", summary="站点层级列表")
def list_sites(db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> list[dict]:
    return rack_service.list_sites_with_counts(db)


# ---------- 机房 ----------

@router.get("/rooms", response_model=list[RoomOut], summary="机房列表")
def list_rooms(
    site_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[RoomOut]:
    return rack_service.list_rooms(db, site_id=site_id)


@router.post("/rooms", response_model=RoomOut, summary="新建机房")
def create_room(
    payload: RoomCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> RoomOut:
    room = rack_service.create_room(db, payload)
    log_action(db, "room.create", user_id=user.id, username=user.username,
               target_type="room", target_id=room.id, after=payload.model_dump())
    db.commit()
    return rack_service._room_to_out(db, room)


@router.put("/rooms/{room_id}", response_model=RoomOut, summary="编辑机房")
def update_room(
    room_id: int, payload: RoomUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> RoomOut:
    room = rack_service.update_room(db, room_id, payload)
    log_action(db, "room.update", user_id=user.id, username=user.username,
               target_type="room", target_id=room_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return rack_service._room_to_out(db, room)


@router.delete("/rooms/{room_id}", summary="删除机房")
def delete_room(
    room_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> dict[str, str]:
    rack_service.delete_room(db, room_id)
    log_action(db, "room.delete", user_id=user.id, username=user.username,
               target_type="room", target_id=room_id)
    db.commit()
    return {"message": "机房已删除"}


# ---------- 机柜 ----------

@router.get("", response_model=list[RackOut], summary="机柜列表")
def list_racks(
    site_id: int | None = None,
    room_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[RackOut]:
    return rack_service.list_racks(db, site_id=site_id, room_id=room_id)


@router.post("", response_model=RackOut, summary="新建机柜")
def create_rack(
    payload: RackCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> RackOut:
    rack = rack_service.create_rack(db, payload)
    log_action(db, "rack.create", user_id=user.id, username=user.username,
               target_type="rack", target_id=rack.id, after=payload.model_dump())
    db.commit()
    return rack_service._rack_to_out(db, rack)


@router.get("/{rack_id}", response_model=RackView, summary="机柜 U 位视图")
def get_rack(
    rack_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> RackView:
    return rack_service.rack_view(db, rack_id)


@router.put("/{rack_id}", response_model=RackOut, summary="编辑机柜")
def update_rack(
    rack_id: int, payload: RackUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> RackOut:
    rack = rack_service.update_rack(db, rack_id, payload)
    log_action(db, "rack.update", user_id=user.id, username=user.username,
               target_type="rack", target_id=rack_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return rack_service._rack_to_out(db, rack)


@router.get("/{rack_id}/delete-check", response_model=RackDeleteCheck, summary="机柜删除前检查")
def delete_check(
    rack_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> RackDeleteCheck:
    return rack_service.rack_delete_check(db, rack_id)


@router.delete("/{rack_id}", summary="删除机柜")
def delete_rack(
    rack_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> dict[str, str]:
    rack_service.delete_rack(db, rack_id)
    log_action(db, "rack.delete", user_id=user.id, username=user.username,
               target_type="rack", target_id=rack_id)
    db.commit()
    return {"message": "机柜已删除"}


# ---------- 上架 ----------

@router.get("/{rack_id}/installations", response_model=list[InstallationOut], summary="上架设备列表")
def list_installations(
    rack_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[InstallationOut]:
    return rack_service.list_installations(db, rack_id)


@router.post("/{rack_id}/installations", response_model=InstallationOut, summary="设备上架")
def install_device(
    rack_id: int,
    payload: InstallationCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> InstallationOut:
    if payload.rack_id != rack_id:
        payload.rack_id = rack_id
    inst = rack_service.install_device(db, payload)
    log_action(db, "rack.install", user_id=user.id, username=user.username,
               target_type="rack_installation", target_id=inst.id, after=payload.model_dump())
    db.commit()
    return rack_service._installation_to_out(db, inst)


@router.put("/{rack_id}/installations/{inst_id}", response_model=InstallationOut, summary="调整上架位置")
def update_installation(
    rack_id: int, inst_id: int, payload: InstallationUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> InstallationOut:
    inst = rack_service.update_installation(db, inst_id, payload)
    log_action(db, "rack.installation.update", user_id=user.id, username=user.username,
               target_type="rack_installation", target_id=inst_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return rack_service._installation_to_out(db, inst)


@router.delete("/{rack_id}/installations/{inst_id}", summary="设备下架")
def uninstall_device(
    rack_id: int, inst_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> dict[str, str]:
    rack_service.uninstall_device(db, inst_id)
    log_action(db, "rack.uninstall", user_id=user.id, username=user.username,
               target_type="rack_installation", target_id=inst_id)
    db.commit()
    return {"message": "设备已下架"}


# ---------- PDU ----------

@router.get("/{rack_id}/power-units", response_model=list[PowerUnitOut], summary="PDU 列表")
def list_power_units(
    rack_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[PowerUnitOut]:
    return rack_service.list_power_units(db, rack_id)


@router.post("/{rack_id}/power-units", response_model=PowerUnitOut, summary="新建 PDU")
def create_power_unit(
    rack_id: int, payload: PowerUnitCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> PowerUnitOut:
    if payload.rack_id != rack_id:
        payload.rack_id = rack_id
    pdu = rack_service.create_power_unit(db, payload)
    log_action(db, "rack.pdu.create", user_id=user.id, username=user.username,
               target_type="power_unit", target_id=pdu.id, after=payload.model_dump())
    db.commit()
    return rack_service.list_power_units(db, rack_id)[-1]


@router.delete("/{rack_id}/power-units/{pdu_id}", summary="删除 PDU")
def delete_power_unit(
    rack_id: int, pdu_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> dict[str, str]:
    rack_service.delete_power_unit(db, pdu_id)
    log_action(db, "rack.pdu.delete", user_id=user.id, username=user.username,
               target_type="power_unit", target_id=pdu_id)
    db.commit()
    return {"message": "PDU 已删除"}


@router.post("/{rack_id}/power-connections", summary="设备接入 PDU")
def add_power_connection(
    rack_id: int, payload: PowerConnectionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> dict:
    conn = rack_service.add_power_connection(db, payload)
    log_action(db, "rack.power_connection.create", user_id=user.id, username=user.username,
               target_type="power_connection", target_id=conn.id, after=payload.model_dump())
    db.commit()
    return {"id": conn.id, "device_id": conn.device_id, "feed": conn.feed}


@router.delete("/{rack_id}/power-connections/{conn_id}", summary="断开 PDU 连接")
def delete_power_connection(
    rack_id: int, conn_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("rack:write")),
) -> dict[str, str]:
    rack_service.delete_power_connection(db, conn_id)
    log_action(db, "rack.power_connection.delete", user_id=user.id, username=user.username,
               target_type="power_connection", target_id=conn_id)
    db.commit()
    return {"message": "供电连接已断开"}
