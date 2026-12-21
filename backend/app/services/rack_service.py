"""机房机柜业务逻辑：站点/机房/机柜/U 位/上架/PDU。"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import (
    Device, IconRegistry, PowerConnection, PowerUnit, Rack, RackInstallation,
    RackUnit, Room, Site,
)
from app.schemas.racks import (
    InstallationCreate, InstallationUpdate, PowerConnectionCreate,
    PowerUnitCreate, RackCreate, RackUpdate, RoomCreate, RoomUpdate,
)


# ---------- 站点 ----------

def list_sites_with_counts(db: Session) -> list[dict]:
    sites = list(db.scalars(select(Site).order_by(Site.id)))
    result = []
    for site in sites:
        room_count = db.scalar(select(func.count()).select_from(Room).where(Room.site_id == site.id)) or 0
        rack_count = db.scalar(
            select(func.count()).select_from(Rack).join(Room).where(Room.site_id == site.id)
        ) or 0
        result.append({
            "id": site.id, "name": site.name, "code": site.code,
            "description": site.description, "room_count": room_count, "rack_count": rack_count,
        })
    return result


# ---------- 机房 ----------

def _room_to_out(db: Session, room: Room):
    from app.schemas.racks import RoomOut

    site = db.get(Site, room.site_id)
    rack_count = db.scalar(select(func.count()).select_from(Rack).where(Rack.room_id == room.id)) or 0
    data = RoomOut.model_validate(room).model_dump()
    data.update({"site_name": site.name if site else None, "rack_count": rack_count})
    return RoomOut(**data)


def list_rooms(db: Session, site_id: int | None = None) -> list:
    query = select(Room)
    if site_id is not None:
        query = query.where(Room.site_id == site_id)
    return [_room_to_out(db, room) for room in db.scalars(query.order_by(Room.site_id, Room.name))]


def create_room(db: Session, payload: RoomCreate) -> Room:
    if db.get(Site, payload.site_id) is None:
        raise NotFoundError("站点不存在")
    exists = db.scalar(
        select(Room).where(Room.site_id == payload.site_id, Room.name == payload.name)
    )
    if exists:
        raise ConflictError(f"机房名称已存在：{payload.name}")
    room = Room(**payload.model_dump())
    db.add(room)
    db.flush()
    return room


def update_room(db: Session, room_id: int, payload: RoomUpdate) -> Room:
    room = db.get(Room, room_id)
    if room is None:
        raise NotFoundError("机房不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(room, key, value)
    db.flush()
    return room


def delete_room(db: Session, room_id: int) -> None:
    room = db.get(Room, room_id)
    if room is None:
        raise NotFoundError("机房不存在")
    rack_count = db.scalar(select(func.count()).select_from(Rack).where(Rack.room_id == room_id)) or 0
    if rack_count:
        raise ConflictError(f"机房下还有 {rack_count} 个机柜，请先清理")
    db.delete(room)
    db.flush()


# ---------- 机柜 ----------

def _rack_to_out(db: Session, rack: Rack):
    from app.schemas.racks import RackOut

    room = db.get(Room, rack.room_id)
    site = db.get(Site, room.site_id) if room else None
    installations = list(db.scalars(
        select(RackInstallation).where(RackInstallation.rack_id == rack.id)
    ))
    installed_u = sum(i.height_u for i in installations)
    free_u = max(0, rack.total_u - installed_u)
    utilization = round(installed_u / rack.total_u * 100, 2) if rack.total_u else 0.0
    data = RackOut.model_validate(rack).model_dump()
    data.update({
        "room_name": room.name if room else None,
        "site_id": site.id if site else None,
        "site_name": site.name if site else None,
        "installed_u": installed_u,
        "free_u": free_u,
        "utilization": utilization,
        "device_count": len(installations),
    })
    return RackOut(**data)


def list_racks(db: Session, site_id: int | None = None, room_id: int | None = None) -> list:
    query = select(Rack)
    if room_id is not None:
        query = query.where(Rack.room_id == room_id)
    elif site_id is not None:
        room_ids = [r.id for r in db.scalars(select(Room).where(Room.site_id == site_id))]
        query = query.where(Rack.room_id.in_(room_ids)) if room_ids else query.where(False)
    return [_rack_to_out(db, rack) for rack in db.scalars(query.order_by(Rack.room_id, Rack.name))]


def get_rack(db: Session, rack_id: int) -> Rack:
    rack = db.get(Rack, rack_id)
    if rack is None:
        raise NotFoundError("机柜不存在")
    return rack


def create_rack(db: Session, payload: RackCreate) -> Rack:
    if db.get(Room, payload.room_id) is None:
        raise NotFoundError("机房不存在")
    exists = db.scalar(
        select(Rack).where(Rack.room_id == payload.room_id, Rack.name == payload.name)
    )
    if exists:
        raise ConflictError(f"机柜名称已存在：{payload.name}")
    rack = Rack(**payload.model_dump())
    db.add(rack)
    db.flush()
    return rack


def update_rack(db: Session, rack_id: int, payload: RackUpdate) -> Rack:
    rack = get_rack(db, rack_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("total_u") is not None:
        max_occupied_u = db.scalar(
            select(func.max(RackInstallation.start_u + RackInstallation.height_u - 1)).where(
                RackInstallation.rack_id == rack_id
            )
        ) or 0
        if data["total_u"] < max_occupied_u:
            raise ConflictError(f"新容量 {data['total_u']}U 小于已占用最高 U 位 {max_occupied_u}")
    for key, value in data.items():
        setattr(rack, key, value)
    db.flush()
    return rack


def rack_delete_check(db: Session, rack_id: int):
    from app.schemas.racks import RackDeleteCheck

    get_rack(db, rack_id)
    reasons: list[str] = []
    install_count = db.scalar(
        select(func.count()).select_from(RackInstallation).where(RackInstallation.rack_id == rack_id)
    ) or 0
    if install_count:
        reasons.append(f"机柜内有 {install_count} 台设备上架")
    pdu_count = db.scalar(
        select(func.count()).select_from(PowerUnit).where(PowerUnit.rack_id == rack_id)
    ) or 0
    if pdu_count:
        reasons.append(f"机柜内有 {pdu_count} 个 PDU")
    return RackDeleteCheck(can_delete=not reasons, reasons=reasons)


def delete_rack(db: Session, rack_id: int) -> None:
    check = rack_delete_check(db, rack_id)
    if not check.can_delete:
        raise ConflictError("机柜未清空，无法删除：" + "；".join(check.reasons))
    rack = get_rack(db, rack_id)
    db.delete(rack)
    db.flush()


def rack_view(db: Session, rack_id: int):
    from app.schemas.racks import RackView, RackUnitOut

    rack = get_rack(db, rack_id)
    units_by_pos: dict[int, RackUnit] = {
        u.position: u for u in db.scalars(select(RackUnit).where(RackUnit.rack_id == rack_id))
    }
    installations = list(db.scalars(select(RackInstallation).where(RackInstallation.rack_id == rack_id)))

    units: list[RackUnitOut] = []
    for pos in range(1, rack.total_u + 1):
        unit = units_by_pos.get(pos)
        installation = next(
            (i for i in installations if i.start_u <= pos < i.start_u + i.height_u), None
        )
        device = db.get(Device, installation.device_id) if installation else None
        outlet = RackUnitOut(
            id=unit.id if unit else 0,
            rack_id=rack_id,
            position=pos,
            front_occupied=unit.front_occupied if unit else bool(installation and installation.face == "front"),
            rear_occupied=unit.rear_occupied if unit else bool(installation and installation.face == "rear"),
            device_id=installation.device_id if installation else None,
            device_name=device.name if device else None,
            installation_id=installation.id if installation else None,
        )
        units.append(outlet)
    return RackView(rack=_rack_to_out(db, rack), units=units)


# ---------- 上架 ----------

def _installation_to_out(db: Session, inst: RackInstallation):
    from app.schemas.racks import InstallationOut

    data = InstallationOut.model_validate(inst).model_dump()
    device = db.get(Device, inst.device_id)
    if device:
        data["device_name"] = device.name
        data["device_ip"] = device.management_ip
        data["device_type"] = device.device_type
        if device.icon_id:
            icon = db.get(IconRegistry, device.icon_id)
            data["icon_path"] = icon.file_path if icon else None
    return InstallationOut(**data)


def list_installations(db: Session, rack_id: int) -> list:
    get_rack(db, rack_id)
    return [
        _installation_to_out(db, inst)
        for inst in db.scalars(
            select(RackInstallation).where(RackInstallation.rack_id == rack_id).order_by(RackInstallation.start_u)
        )
    ]


def _check_u_range(db: Session, rack_id: int, start_u: int, height_u: int, exclude_id: int | None = None) -> None:
    rack = get_rack(db, rack_id)
    if start_u < 1 or start_u + height_u - 1 > rack.total_u:
        raise ConflictError(f"U 位范围 {start_u}-{start_u + height_u - 1} 超出机柜容量 {rack.total_u}U")
    query = select(RackInstallation).where(RackInstallation.rack_id == rack_id)
    if exclude_id is not None:
        query = query.where(RackInstallation.id != exclude_id)
    for existing in db.scalars(query):
        overlap = (
            start_u < existing.start_u + existing.height_u
            and existing.start_u < start_u + height_u
        )
        if overlap:
            raise ConflictError(
                f"U 位 {start_u}-{start_u + height_u - 1} 与已有设备占用 {existing.start_u}-{existing.start_u + existing.height_u - 1} 冲突"
            )


def install_device(db: Session, payload: InstallationCreate) -> RackInstallation:
    if db.get(Device, payload.device_id) is None:
        raise NotFoundError("设备不存在")
    _check_u_range(db, payload.rack_id, payload.start_u, payload.height_u)
    exists = db.scalar(
        select(RackInstallation).where(RackInstallation.device_id == payload.device_id)
    )
    if exists:
        raise ConflictError("该设备已上架，请先下架")

    inst = RackInstallation(**payload.model_dump())
    db.add(inst)
    # 同步设备上的机柜/位置冗余字段
    device = db.get(Device, payload.device_id)
    rack = get_rack(db, payload.rack_id)
    room = db.get(Room, rack.room_id)
    device.rack_id = payload.rack_id
    device.room_id = room.id if room else None
    device.location = f"{room.name}-{rack.name}-U{payload.start_u}" if room else f"{rack.name}-U{payload.start_u}"
    db.flush()
    return inst


def update_installation(db: Session, inst_id: int, payload: InstallationUpdate) -> RackInstallation:
    inst = db.scalar(select(RackInstallation).where(RackInstallation.id == inst_id))
    if inst is None:
        raise NotFoundError("上架记录不存在")
    data = payload.model_dump(exclude_unset=True)
    start_u = data.get("start_u", inst.start_u)
    height_u = data.get("height_u", inst.height_u)
    _check_u_range(db, inst.rack_id, start_u, height_u, exclude_id=inst_id)
    for key, value in data.items():
        setattr(inst, key, value)
    db.flush()
    return inst


def uninstall_device(db: Session, inst_id: int) -> None:
    inst = db.scalar(select(RackInstallation).where(RackInstallation.id == inst_id))
    if inst is None:
        raise NotFoundError("上架记录不存在")
    device = db.get(Device, inst.device_id)
    if device:
        device.rack_id = None
        device.location = None
    db.delete(inst)
    db.flush()


# ---------- PDU ----------

def list_power_units(db: Session, rack_id: int) -> list:
    get_rack(db, rack_id)
    result = []
    for pdu in db.scalars(select(PowerUnit).where(PowerUnit.rack_id == rack_id)):
        from app.schemas.racks import PowerConnectionOut, PowerUnitOut

        data = PowerUnitOut.model_validate(pdu).model_dump()
        conns = []
        for conn in db.scalars(select(PowerConnection).where(PowerConnection.power_unit_id == pdu.id)):
            cdata = PowerConnectionOut.model_validate(conn).model_dump()
            device = db.get(Device, conn.device_id)
            cdata["device_name"] = device.name if device else None
            conns.append(PowerConnectionOut(**cdata))
        data["connections"] = [c.model_dump() for c in conns]
        result.append(PowerUnitOut(**data))
    return result


def create_power_unit(db: Session, payload: PowerUnitCreate) -> PowerUnit:
    get_rack(db, payload.rack_id)
    pdu = PowerUnit(**payload.model_dump())
    db.add(pdu)
    db.flush()
    return pdu


def delete_power_unit(db: Session, pdu_id: int) -> None:
    pdu = db.get(PowerUnit, pdu_id)
    if pdu is None:
        raise NotFoundError("PDU 不存在")
    db.delete(pdu)
    db.flush()


def add_power_connection(db: Session, payload: PowerConnectionCreate) -> PowerConnection:
    pdu = db.get(PowerUnit, payload.power_unit_id)
    if pdu is None:
        raise NotFoundError("PDU 不存在")
    if db.get(Device, payload.device_id) is None:
        raise NotFoundError("设备不存在")
    existing = db.scalar(
        select(PowerConnection).where(
            PowerConnection.device_id == payload.device_id,
            PowerConnection.power_unit_id == payload.power_unit_id,
        )
    )
    if existing:
        raise ConflictError("该设备已连接此 PDU")
    conn = PowerConnection(**payload.model_dump())
    db.add(conn)
    db.flush()
    return conn


def delete_power_connection(db: Session, conn_id: int) -> None:
    conn = db.get(PowerConnection, conn_id)
    if conn is None:
        raise NotFoundError("供电连接不存在")
    db.delete(conn)
    db.flush()
