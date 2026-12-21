"""IPAM 业务逻辑：网段、IP 地址、冲突检测与统计。"""
from __future__ import annotations

import ipaddress
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.assets import Device, DeviceInterface, Site
from app.models.network import IpAddress, IpPrefix, Vlan, Vrf
from app.schemas.ipam import (
    AddressCreate,
    AddressUpdate,
    AutoAllocateRequest,
    PrefixCreate,
    VlanCreate,
    VrfCreate,
)

VALID_STATUSES = {"available", "allocated", "reserved", "used", "conflict", "unknown"}
ASSIGNED_STATUSES = {"allocated", "used", "reserved"}


def _validate_reference_ids(
    db: Session,
    *,
    site_id: int | None,
    device_id: int | None,
    interface_id: int | None,
    vlan_id: int | None,
    vrf_id: int | None,
) -> None:
    """校验 IP 地址归属引用是否存在且彼此一致。"""
    if site_id is not None and db.get(Site, site_id) is None:
        raise NotFoundError("站点不存在")
    if device_id is not None and db.get(Device, device_id) is None:
        raise NotFoundError("关联设备不存在")
    if interface_id is not None:
        if device_id is None:
            raise ConflictError("关联接口前必须选择关联设备")
        iface = db.get(DeviceInterface, interface_id)
        if iface is None:
            raise NotFoundError("关联接口不存在")
        if iface.device_id != device_id:
            raise ConflictError("关联接口不属于所选设备")
    if vlan_id is not None and db.get(Vlan, vlan_id) is None:
        raise NotFoundError("VLAN 不存在")
    if vrf_id is not None and db.get(Vrf, vrf_id) is None:
        raise NotFoundError("VRF 不存在")


# ---------- VRF / VLAN ----------

def list_vrfs(db: Session) -> list[Vrf]:
    return list(db.scalars(select(Vrf).order_by(Vrf.id)))


def create_vrf(db: Session, payload: VrfCreate) -> Vrf:
    if db.scalar(select(Vrf).where(Vrf.name == payload.name)):
        raise ConflictError(f"VRF 名称已存在：{payload.name}")
    vrf = Vrf(**payload.model_dump())
    db.add(vrf)
    db.flush()
    return vrf


def list_vlans(db: Session) -> list[Vlan]:
    return list(db.scalars(select(Vlan).order_by(Vlan.vlan_id)))


def create_vlan(db: Session, payload: VlanCreate) -> Vlan:
    exists = db.scalar(
        select(Vlan).where(Vlan.site_id.is_(payload.site_id), Vlan.vlan_id == payload.vlan_id)
    ) if payload.site_id is None else db.scalar(
        select(Vlan).where(Vlan.site_id == payload.site_id, Vlan.vlan_id == payload.vlan_id)
    )
    if exists:
        raise ConflictError(f"VLAN {payload.vlan_id} 已存在")
    vlan = Vlan(**payload.model_dump())
    db.add(vlan)
    db.flush()
    return vlan


def delete_vlan(db: Session, vlan_id: int) -> None:
    vlan = db.get(Vlan, vlan_id)
    if vlan is None:
        raise NotFoundError("VLAN 不存在")
    db.delete(vlan)
    db.flush()


def delete_vrf(db: Session, vrf_id: int) -> None:
    vrf = db.get(Vrf, vrf_id)
    if vrf is None:
        raise NotFoundError("VRF 不存在")
    db.delete(vrf)
    db.flush()


# ---------- 网段 ----------

def _prefix_to_out(db: Session, prefix: IpPrefix):
    from app.schemas.ipam import PrefixOut

    total = ipaddress.ip_network(prefix.cidr, strict=False).num_addresses
    used = db.scalar(
        select(func.count()).select_from(IpAddress).where(
            IpAddress.prefix_id == prefix.id,
            IpAddress.status.in_(ASSIGNED_STATUSES),
        )
    ) or 0
    utilization = round(used / total * 100, 2) if total else 0.0
    data = PrefixOut.model_validate(prefix).model_dump()
    data.update({"total_addresses": total, "used_addresses": used, "utilization": utilization})
    return PrefixOut(**data)


def list_prefixes(db: Session, site_id: int | None = None, vrf_id: int | None = None) -> list:
    query = select(IpPrefix)
    if site_id is not None:
        query = query.where(IpPrefix.site_id == site_id)
    if vrf_id is not None:
        query = query.where(IpPrefix.vrf_id == vrf_id)
    prefixes = list(db.scalars(query.order_by(IpPrefix.version, IpPrefix.cidr)))
    return [_prefix_to_out(db, p) for p in prefixes]


def get_prefix_detail(db: Session, prefix_id: int):
    from app.schemas.ipam import PrefixDetail

    prefix = db.get(IpPrefix, prefix_id)
    if prefix is None:
        raise NotFoundError("网段不存在")
    network = ipaddress.ip_network(prefix.cidr, strict=False)
    usable = list(network.hosts())
    out = _prefix_to_out(db, prefix)
    return PrefixDetail(
        prefix=out,
        network=str(network.network_address),
        netmask=str(network.netmask),
        broadcast=str(network.broadcast_address) if network.version == 4 else None,
        first_usable=str(usable[0]) if usable else None,
        last_usable=str(usable[-1]) if usable else None,
        total_addresses=network.num_addresses,
        usable_addresses=len(usable),
        gateway=prefix.gateway,
    )


def create_prefix(db: Session, payload: PrefixCreate) -> IpPrefix:
    network = ipaddress.ip_network(payload.cidr, strict=False)
    # 同 site + 同 VRF 下 CIDR 唯一
    dup_query = select(IpPrefix).where(IpPrefix.cidr == str(network))
    dup_query = dup_query.where(IpPrefix.site_id.is_(payload.site_id)) if payload.site_id is None else dup_query.where(IpPrefix.site_id == payload.site_id)
    dup_query = dup_query.where(IpPrefix.vrf_id.is_(payload.vrf_id)) if payload.vrf_id is None else dup_query.where(IpPrefix.vrf_id == payload.vrf_id)
    if db.scalar(dup_query):
        raise ConflictError(f"网段已存在：{payload.cidr}")

    # 网段重叠检测（同版本 + 同 VRF）
    overlaps = find_overlaps(db, payload.cidr, vrf_id=payload.vrf_id)
    if overlaps:
        names = ", ".join(p.cidr for p in overlaps[:3])
        raise ConflictError(f"网段与现有网段重叠：{names}")

    if payload.gateway:
        gw = ipaddress.ip_address(payload.gateway)
        if gw not in network:
            raise ConflictError(f"网关 {payload.gateway} 不在网段 {payload.cidr} 内")

    prefix = IpPrefix(
        site_id=payload.site_id,
        cidr=str(network),
        version=network.version,
        gateway=payload.gateway,
        vlan_id=payload.vlan_id,
        vrf_id=payload.vrf_id,
        description=payload.description,
    )
    db.add(prefix)
    db.flush()
    return prefix


def update_prefix(db: Session, prefix_id: int, payload: PrefixUpdate) -> IpPrefix:
    prefix = db.get(IpPrefix, prefix_id)
    if prefix is None:
        raise NotFoundError("网段不存在")
    data = payload.model_dump(exclude_unset=True)
    if data.get("gateway"):
        network = ipaddress.ip_network(prefix.cidr, strict=False)
        gw = ipaddress.ip_address(data["gateway"])
        if gw not in network:
            raise ConflictError("网关不在网段内")
    for key, value in data.items():
        setattr(prefix, key, value)
    db.flush()
    return prefix


def delete_prefix(db: Session, prefix_id: int) -> None:
    prefix = db.get(IpPrefix, prefix_id)
    if prefix is None:
        raise NotFoundError("网段不存在")
    addr_count = db.scalar(select(func.count()).select_from(IpAddress).where(IpAddress.prefix_id == prefix_id)) or 0
    if addr_count:
        raise ConflictError(f"网段下还有 {addr_count} 个 IP 地址，请先清理")
    db.delete(prefix)
    db.flush()


def find_overlaps(db: Session, cidr: str, exclude_prefix_id: int | None = None, vrf_id: int | None = None) -> list[IpPrefix]:
    network = ipaddress.ip_network(cidr, strict=False)
    query = select(IpPrefix).where(IpPrefix.version == network.version)
    if exclude_prefix_id is not None:
        query = query.where(IpPrefix.id != exclude_prefix_id)
    if vrf_id is None:
        query = query.where(IpPrefix.vrf_id.is_(None))
    else:
        query = query.where(IpPrefix.vrf_id == vrf_id)
    result = []
    for prefix in db.scalars(query):
        if ipaddress.ip_network(prefix.cidr, strict=False).overlaps(network):
            result.append(prefix)
    return result


# ---------- IP 地址 ----------

def _address_to_out(db: Session, address: IpAddress):
    from app.schemas.ipam import AddressOut

    data = AddressOut.model_validate(address).model_dump()
    if address.device_id:
        device = db.get(Device, address.device_id)
        data["device_name"] = device.name if device else None
    if address.interface_id:
        iface = db.get(DeviceInterface, address.interface_id)
        data["interface_name"] = iface.name if iface else None
    if address.prefix_id:
        prefix = db.get(IpPrefix, address.prefix_id)
        data["prefix_cidr"] = prefix.cidr if prefix else None
    return AddressOut(**data)


def list_addresses(
    db: Session,
    *,
    page: int,
    page_size: int,
    prefix_id: int | None = None,
    status: str | None = None,
    device_id: int | None = None,
    keyword: str | None = None,
) -> tuple[int, list]:
    query = select(IpAddress)
    count_query = select(func.count()).select_from(IpAddress)
    if prefix_id is not None:
        query = query.where(IpAddress.prefix_id == prefix_id)
        count_query = count_query.where(IpAddress.prefix_id == prefix_id)
    if status:
        query = query.where(IpAddress.status == status)
        count_query = count_query.where(IpAddress.status == status)
    if device_id is not None:
        query = query.where(IpAddress.device_id == device_id)
        count_query = count_query.where(IpAddress.device_id == device_id)
    if keyword:
        keyword = keyword.strip()
    if keyword:
        cond = IpAddress.address.like(f"%{keyword}%") | IpAddress.purpose.like(f"%{keyword}%")
        query = query.where(cond)
        count_query = count_query.where(cond)
    total = db.scalar(count_query) or 0
    addresses = list(db.scalars(
        query.order_by(IpAddress.version, IpAddress.id).offset((page - 1) * page_size).limit(page_size)
    ))
    return total, [_address_to_out(db, a) for a in addresses]


def _validate_status(status: str) -> None:
    if status not in VALID_STATUSES:
        raise ConflictError(f"无效的 IP 状态：{status}，允许值：{', '.join(sorted(VALID_STATUSES))}")


def create_address(db: Session, payload: AddressCreate) -> IpAddress:
    _validate_status(payload.status)
    data = payload.model_dump()
    ip = ipaddress.ip_address(data["address"])

    if data.get("prefix_id"):
        prefix = db.get(IpPrefix, data["prefix_id"])
        if prefix is None:
            raise NotFoundError("网段不存在")
        network = ipaddress.ip_network(prefix.cidr, strict=False)
        if ip not in network:
            raise ConflictError(f"IP {ip} 不在网段 {prefix.cidr} 内")
        data["version"] = network.version
        data["site_id"] = data.get("site_id") or prefix.site_id
        data["vlan_id"] = data.get("vlan_id") or prefix.vlan_id
        data["vrf_id"] = data.get("vrf_id") or prefix.vrf_id
    else:
        data["version"] = ip.version

    _validate_reference_ids(
        db,
        site_id=data.get("site_id"),
        device_id=data.get("device_id"),
        interface_id=data.get("interface_id"),
        vlan_id=data.get("vlan_id"),
        vrf_id=data.get("vrf_id"),
    )

    # 数据库分配冲突检测：同地址 + 已分配状态
    dup = db.scalar(
        select(IpAddress).where(
            IpAddress.address == str(ip),
            IpAddress.status.in_(ASSIGNED_STATUSES),
        )
    )
    if dup:
        dup_prefix = db.get(IpPrefix, dup.prefix_id) if dup.prefix_id else None
        raise ConflictError(
            f"IP {ip} 已被分配" + (f"（网段 {dup_prefix.cidr}）" if dup_prefix else "")
        )

    # 复用已释放（available）的同网段记录，避免唯一约束冲突
    if data.get("prefix_id"):
        released = db.scalar(
            select(IpAddress).where(
                IpAddress.prefix_id == data["prefix_id"],
                IpAddress.address == str(ip),
                IpAddress.status == "available",
            )
        )
        if released:
            for key, value in data.items():
                if key not in ("prefix_id", "address", "version"):
                    setattr(released, key, value)
            db.flush()
            return released

    address = IpAddress(**data)
    db.add(address)
    db.flush()
    return address


def _allocation_reserved_addresses(
    network: ipaddress.IPv4Network | ipaddress.IPv6Network,
    gateway: str | None,
) -> set[str]:
    """自动分配保留地址：显式网关、首个/末个可用地址与 IPv4 广播地址。

    首个可用地址（如 /24 的 .1）与末个可用地址（如 /24 的 .254）常被用作
    网关，自动分配不再占用；/30 等仅有两个可用地址的网段只保留首个地址，
    避免点对点网段无地址可分。
    """
    reserved: set[str] = set()
    if gateway:
        reserved.add(str(ipaddress.ip_address(gateway)))
    if network.version == 4 and network.prefixlen <= 30:
        broadcast = network.broadcast_address
        reserved.add(str(broadcast))
        reserved.add(str(network.network_address + 1))
        if network.prefixlen <= 29:
            reserved.add(str(broadcast - 1))
    return reserved


def auto_allocate(db: Session, payload: AutoAllocateRequest) -> list[IpAddress]:
    prefix = db.get(IpPrefix, payload.prefix_id)
    if prefix is None:
        raise NotFoundError("网段不存在")
    _validate_status(payload.status)
    network = ipaddress.ip_network(prefix.cidr, strict=False)
    existing_by_ip = {
        a.address: a
        for a in db.scalars(select(IpAddress).where(IpAddress.prefix_id == prefix.id))
    }
    # ARP 探测出的「在线但台账空闲」地址实际已被占用，自动分配时必须避开
    # （延迟导入避免 arp_probe_service 与本模块的循环依赖）
    from app.services.arp_probe_service import occupied_addresses

    occupied = (
        occupied_addresses(db, prefix.id)
        if payload.skip_occupied
        else set()
    )
    reserved = _allocation_reserved_addresses(network, prefix.gateway)
    allocated: list[IpAddress] = []
    for host in network.hosts():
        if len(allocated) >= payload.count:
            break
        if str(host) in reserved:
            continue
        if str(host) in occupied:
            continue
        existing = existing_by_ip.get(str(host))
        if existing and existing.status in ASSIGNED_STATUSES:
            continue
        if existing:  # available 记录：复用
            existing.status = payload.status
            existing.device_id = payload.device_id
            existing.purpose = payload.purpose
            existing.notes = payload.notes
            allocated.append(existing)
            continue
        address = IpAddress(
            prefix_id=prefix.id,
            address=str(host),
            version=network.version,
            status=payload.status,
            site_id=prefix.site_id,
            vlan_id=prefix.vlan_id,
            vrf_id=prefix.vrf_id,
            device_id=payload.device_id,
            purpose=payload.purpose,
            notes=payload.notes,
        )
        db.add(address)
        allocated.append(address)
    if not allocated:
        raise ConflictError("该网段没有可用的 IP 地址")
    db.flush()
    return allocated


def _check_address_conflict(
    db: Session,
    *,
    address_id: int,
    address_text: str,
    prefix_id: int | None,
    status: str,
) -> None:
    if prefix_id is not None:
        same = db.scalar(
            select(IpAddress).where(
                IpAddress.id != address_id,
                IpAddress.prefix_id == prefix_id,
                IpAddress.address == address_text,
            )
        )
        if same:
            raise ConflictError(f"该网段下已存在 IP 地址记录：{address_text}")
    if status in ASSIGNED_STATUSES:
        dup = db.scalar(
            select(IpAddress).where(
                IpAddress.id != address_id,
                IpAddress.address == address_text,
                IpAddress.status.in_(ASSIGNED_STATUSES),
            )
        )
        if dup:
            raise ConflictError(f"IP {address_text} 已被分配")


def update_address(db: Session, address_id: int, payload: AddressUpdate) -> IpAddress:
    address = db.get(IpAddress, address_id)
    if address is None:
        raise NotFoundError("IP 地址不存在")
    data = payload.model_dump(exclude_unset=True)
    if "status" in data:
        if not data["status"]:
            raise ConflictError("IP 状态不能为空")
        _validate_status(data["status"])

    if "address" in data:
        if not data["address"]:
            raise ConflictError("IP 地址不能为空")
        ip = ipaddress.ip_address(data["address"])
        data["address"] = str(ip)
    else:
        ip = ipaddress.ip_address(address.address)

    prefix_changed = "prefix_id" in data and data["prefix_id"] != address.prefix_id
    eff_prefix_id = data.get("prefix_id", address.prefix_id)
    if eff_prefix_id is not None:
        prefix = db.get(IpPrefix, eff_prefix_id)
        if prefix is None:
            raise NotFoundError("网段不存在")
        network = ipaddress.ip_network(prefix.cidr, strict=False)
        if ip not in network:
            raise ConflictError(f"IP {ip} 不在网段 {prefix.cidr} 内")
        data["version"] = network.version
        if prefix_changed:
            if "site_id" not in data:
                data["site_id"] = prefix.site_id
            if "vlan_id" not in data:
                data["vlan_id"] = prefix.vlan_id
            if "vrf_id" not in data:
                data["vrf_id"] = prefix.vrf_id
    else:
        data["version"] = ip.version

    device_changed = "device_id" in data and data["device_id"] != address.device_id
    if device_changed and "interface_id" not in data:
        data["interface_id"] = None

    _validate_reference_ids(
        db,
        site_id=data.get("site_id", address.site_id),
        device_id=data.get("device_id", address.device_id),
        interface_id=data.get("interface_id", address.interface_id),
        vlan_id=data.get("vlan_id", address.vlan_id),
        vrf_id=data.get("vrf_id", address.vrf_id),
    )

    eff_address = data.get("address", address.address)
    eff_status = data.get("status", address.status)
    if "address" in data or prefix_changed or ("status" in data and data["status"] != address.status):
        _check_address_conflict(
            db,
            address_id=address.id,
            address_text=eff_address,
            prefix_id=eff_prefix_id,
            status=eff_status,
        )

    for key, value in data.items():
        setattr(address, key, value)
    db.flush()
    return address


def release_address(db: Session, address_id: int) -> IpAddress:
    return update_address(db, address_id, AddressUpdate(
        status="available", device_id=None, interface_id=None
    ))


def delete_address(db: Session, address_id: int) -> None:
    address = db.get(IpAddress, address_id)
    if address is None:
        raise NotFoundError("IP 地址不存在")
    db.delete(address)
    db.flush()


# ---------- 冲突检测 ----------

def detect_conflicts(db: Session):
    from app.schemas.ipam import ConflictItem, ConflictReport

    conflicts: list[ConflictItem] = []
    prefixes = list(db.scalars(select(IpPrefix).order_by(IpPrefix.id)))

    # 1. 网段重叠
    for i, a in enumerate(prefixes):
        net_a = ipaddress.ip_network(a.cidr, strict=False)
        for b in prefixes[i + 1:]:
            if a.version != b.version:
                continue
            if a.vrf_id != b.vrf_id:
                continue
            net_b = ipaddress.ip_network(b.cidr, strict=False)
            if net_a.overlaps(net_b):
                conflicts.append(ConflictItem(
                    id=f"overlap-{a.id}-{b.id}",
                    type="prefix_overlap",
                    severity="warning",
                    message=f"网段 {a.cidr} 与 {b.cidr} 重叠",
                    prefix_id=a.id,
                    related_ids=[a.id, b.id],
                ))

    # 2. 数据库 IP 重复分配（同地址多条已分配记录）
    by_address: dict[str, list[IpAddress]] = {}
    for address in db.scalars(select(IpAddress).where(IpAddress.status.in_(ASSIGNED_STATUSES))):
        by_address.setdefault(address.address, []).append(address)
    for addr, records in by_address.items():
        if len(records) > 1:
            conflicts.append(ConflictItem(
                id=f"duplicate-{addr}",
                type="duplicate_assignment",
                severity="error",
                message=f"IP {addr} 在数据库中被重复分配 {len(records)} 次",
                address=addr,
                related_ids=[r.id for r in records],
            ))

    # 3. 状态标记为 conflict 的地址
    for address in db.scalars(select(IpAddress).where(IpAddress.status == "conflict")):
        conflicts.append(ConflictItem(
            id=f"conflict-{address.id}",
            type="marked_conflict",
            severity="error",
            message=f"IP {address.address} 被标记为冲突" + (f"（关联记录 {address.conflict_with}）" if address.conflict_with else ""),
            address=address.address,
            related_ids=[address.id],
        ))

    return ConflictReport(
        total=len(conflicts),
        overlap_count=sum(1 for c in conflicts if c.type == "prefix_overlap"),
        duplicate_count=sum(1 for c in conflicts if c.type == "duplicate_assignment"),
        conflicts=conflicts,
    )


# ---------- 统计 ----------

def get_stats(db: Session):
    from app.schemas.ipam import IpamStats

    prefixes = list(db.scalars(select(IpPrefix)))
    prefix_outs = [_prefix_to_out(db, p) for p in prefixes]
    total_addresses = sum(p.total_addresses for p in prefix_outs)
    used_addresses = sum(p.used_addresses for p in prefix_outs)

    status_counts: dict[str, int] = {}
    for status, count in db.execute(
        select(IpAddress.status, func.count()).group_by(IpAddress.status)
    ):
        status_counts[status] = count

    return IpamStats(
        prefixes_total=len(prefixes),
        ipv4_prefixes=sum(1 for p in prefixes if p.version == 4),
        ipv6_prefixes=sum(1 for p in prefixes if p.version == 6),
        addresses_total=db.scalar(select(func.count()).select_from(IpAddress)) or 0,
        addresses_by_status=status_counts,
        overall_utilization=round(used_addresses / total_addresses * 100, 2) if total_addresses else 0.0,
        vrfs_total=db.scalar(select(func.count()).select_from(Vrf)) or 0,
        vlans_total=db.scalar(select(func.count()).select_from(Vlan)) or 0,
        top_prefixes=sorted(prefix_outs, key=lambda p: p.utilization, reverse=True)[:5],
    )


def check_overlap(db: Session, cidr: str, exclude_prefix_id: int | None, vrf_id: int | None):
    from app.schemas.ipam import OverlapResult

    matches = find_overlaps(db, cidr, exclude_prefix_id, vrf_id)
    return OverlapResult(
        overlaps=bool(matches),
        conflicting_prefixes=[_prefix_to_out(db, p) for p in matches],
    )
