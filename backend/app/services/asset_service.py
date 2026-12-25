"""图标与设备资产业务逻辑。"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import PROJECT_ROOT
from app.core.errors import ConflictError, NotFoundError
from app.models.assets import (
    Device,
    DeviceCredential,
    DeviceInterface,
    DeviceModel,
    DeviceSession,
    BUILTIN_ICON_CATEGORIES,
    IconCategory,
    IconRegistry,
    Rack,
    RackInstallation,
    Room,
    Site,
)
from app.models.network import (
    DeviceConfigBackup,
    IpAddress,
    IpPrefix,
    Link,
    LinkEndpoint,
    Topology,
    TopologyNode,
)
from app.schemas.assets import (
    DeviceCreate,
    DeviceDeleteCheck,
    DeviceUpdate,
    IconCategoryOut,
    IconUpdate,
    InterfaceCreate,
    InterfaceUpdate,
    SiteDeleteCheck,
)
from app.services import interface_service


# ---------- 图标分类 ----------

def _sync_icon_categories(db: Session) -> None:
    """幂等补齐内置分类及历史遗留的自定义分类，保证分类表与图标数据一致。"""
    codes = set(db.scalars(select(IconCategory.code)).all())
    for order, (code, name) in enumerate(BUILTIN_ICON_CATEGORIES):
        if code not in codes:
            db.add(IconCategory(code=code, name=name, builtin=True, sort_order=order))
            codes.add(code)
    used = set(db.scalars(select(IconRegistry.category).distinct()).all())
    for category in used:
        if category and category not in codes:
            db.add(IconCategory(code=category, name=category, builtin=False, sort_order=100))
            codes.add(category)
    db.flush()


def list_icon_categories(db: Session) -> list[IconCategoryOut]:
    """返回全部分类（含空分类）及各自图标数量。"""
    _sync_icon_categories(db)
    counts = dict(db.execute(
        select(IconRegistry.category, func.count()).group_by(IconRegistry.category)
    ).all())
    rows = list(db.scalars(select(IconCategory).order_by(IconCategory.sort_order, IconCategory.id)))
    return [
        IconCategoryOut(
            id=row.id,
            code=row.code,
            name=row.name,
            builtin=row.builtin,
            sort_order=row.sort_order,
            icon_count=int(counts.get(row.code, 0) or 0),
        )
        for row in rows
    ]


def validate_icon_category(db: Session, category: str) -> str:
    """校验目标分类已存在；未知分类需先在图标管理中新增。"""
    _sync_icon_categories(db)
    exists = db.scalar(select(IconCategory.id).where(IconCategory.code == category))
    if exists is None:
        raise ConflictError(f"图标分类不存在：{category}，请先在「图标管理」中新增该分类")
    return category


def create_icon_category(db: Session, name: str, code: str | None = None) -> IconCategoryOut:
    """新增自定义图标分类；code 留空时按名称生成稳定标识。"""
    _sync_icon_categories(db)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ConflictError("分类名称不能为空")
    clean_code = (code or "").strip().lower()
    if clean_code:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", clean_code):
            raise ConflictError("分类标识只能以小写字母开头，且仅含小写字母、数字与下划线")
    else:
        base = f"custom_{hashlib.sha1(clean_name.encode('utf-8')).hexdigest()[:8]}"
        clean_code = base
        suffix = 1
        while db.scalar(select(IconCategory.id).where(IconCategory.code == clean_code)):
            clean_code = f"{base}_{suffix}"
            suffix += 1
    if db.scalar(select(IconCategory.id).where(IconCategory.code == clean_code)):
        raise ConflictError(f"分类标识已存在：{clean_code}")
    if db.scalar(select(IconCategory.id).where(IconCategory.name == clean_name)):
        raise ConflictError(f"分类名称已存在：{clean_name}")
    row = IconCategory(code=clean_code, name=clean_name, builtin=False, sort_order=100)
    db.add(row)
    db.flush()
    return IconCategoryOut(
        id=row.id, code=row.code, name=row.name,
        builtin=row.builtin, sort_order=row.sort_order, icon_count=0,
    )


def delete_icon_category(db: Session, code: str) -> None:
    """删除自定义分类；内置分类及仍有图标的分类不可删除。"""
    _sync_icon_categories(db)
    row = db.scalar(select(IconCategory).where(IconCategory.code == code))
    if row is None:
        raise NotFoundError(f"图标分类不存在：{code}")
    if row.builtin:
        raise ConflictError(f"内置分类「{row.name}」不可删除")
    used = db.scalar(select(func.count()).select_from(IconRegistry).where(IconRegistry.category == code)) or 0
    if used:
        raise ConflictError(f"分类「{row.name}」下仍有 {used} 个图标，请先转移后再删除")
    db.delete(row)
    db.flush()


# ---------- 图标 ----------

def list_icons(db: Session, category: str | None = None) -> list[IconRegistry]:
    query = select(IconRegistry).where(IconRegistry.enabled.is_(True))
    if category:
        query = query.where(IconRegistry.category == category)
    return list(db.scalars(query.order_by(IconRegistry.category, IconRegistry.icon_id)))


def update_icon(db: Session, icon_id: int, payload: IconUpdate) -> IconRegistry:
    """更新图标属性：支持把单个图标转移到新分类，或修改中文名/设备类型/启用状态。"""
    icon = db.get(IconRegistry, icon_id)
    if icon is None:
        raise NotFoundError(f"图标不存在：{icon_id}")
    data = payload.model_dump(exclude_unset=True)
    if "category" in data:
        category = (data["category"] or "").strip()
        if not category:
            raise ConflictError("图标分类不能为空")
        data["category"] = validate_icon_category(db, category)
    if "name_zh" in data and data["name_zh"] is not None:
        data["name_zh"] = data["name_zh"].strip() or None
    if "device_type" in data and data["device_type"] is not None:
        data["device_type"] = data["device_type"].strip() or None
    for key, value in data.items():
        setattr(icon, key, value)
    db.flush()
    return icon


def move_icons_category(db: Session, icon_ids: list[int], category: str) -> int:
    """批量转移图标分类；只更新存在的图标，返回实际更新数量。"""
    target = (category or "").strip()
    if not target:
        raise ConflictError("目标分类不能为空")
    target = validate_icon_category(db, target)
    ids = list(dict.fromkeys(icon_ids))
    icons = list(db.scalars(select(IconRegistry).where(IconRegistry.id.in_(ids))))
    for icon in icons:
        icon.category = target
    db.flush()
    return len(icons)


def delete_icons(db: Session, icon_ids: list[int]) -> dict[str, int]:
    """删除图标并解除设备/拓扑节点/设备型号的引用。

    - 上传的自定义图标同时清理磁盘文件；注册表内置图标仅删除数据库记录，
      保留原始文件以便后续重新导入。
    - 引用方置空而不是删除资产，避免误删设备台账。
    """
    ids = list(dict.fromkeys(int(x) for x in icon_ids if x is not None))
    if not ids:
        return {
            "deleted": 0, "detached_devices": 0,
            "detached_topology_nodes": 0, "detached_device_models": 0, "removed_files": 0,
        }
    icons = list(db.scalars(select(IconRegistry).where(IconRegistry.id.in_(ids))))
    if not icons:
        return {
            "deleted": 0, "detached_devices": 0,
            "detached_topology_nodes": 0, "detached_device_models": 0, "removed_files": 0,
        }
    found_ids = [icon.id for icon in icons]
    detached_devices = db.execute(
        update(Device).where(Device.icon_id.in_(found_ids)).values(icon_id=None)
    ).rowcount or 0
    detached_nodes = db.execute(
        update(TopologyNode).where(TopologyNode.icon_id.in_(found_ids)).values(icon_id=None)
    ).rowcount or 0
    detached_models = db.execute(
        update(DeviceModel).where(DeviceModel.default_icon_id.in_(found_ids)).values(default_icon_id=None)
    ).rowcount or 0

    icons_root = (PROJECT_ROOT / "resources" / "icons").resolve()
    removed_files = 0
    for icon in icons:
        if icon.source == "upload" and icon.file_path:
            target = (icons_root / icon.file_path).resolve()
            if icons_root in target.parents and target.is_file():
                try:
                    target.unlink()
                    removed_files += 1
                except OSError:
                    pass
        db.delete(icon)
    db.flush()
    return {
        "deleted": len(icons),
        "detached_devices": int(detached_devices),
        "detached_topology_nodes": int(detached_nodes),
        "detached_device_models": int(detached_models),
        "removed_files": removed_files,
    }


def delete_icon(db: Session, icon_id: int) -> dict[str, int]:
    result = delete_icons(db, [icon_id])
    if result["deleted"] == 0:
        raise NotFoundError(f"图标不存在：{icon_id}")
    return result


def import_icons_from_registry(db: Session) -> dict[str, int]:
    """从 resources/icons/icon_registry.json 导入图标注册表。"""
    registry_path = PROJECT_ROOT / "resources" / "icons" / "icon_registry.json"
    if not registry_path.exists():
        return {"created": 0, "updated": 0, "skipped": 0, "total": 0}

    data = json.loads(registry_path.read_text(encoding="utf-8"))
    created = updated = skipped = 0
    for item in data.get("icons", []):
        existing = db.scalar(select(IconRegistry).where(IconRegistry.icon_id == item["icon_id"]))
        if existing:
            existing.original_name = item.get("original_name", existing.original_name)
            existing.name_zh = item.get("name_zh")
            existing.category = item.get("category", existing.category)
            existing.file_path = item["file_path"]
            existing.default_width = item.get("default_width", 48)
            existing.default_height = item.get("default_height", 48)
            existing.device_type = item.get("device_type")
            existing.source = item.get("fmt", existing.source)
            updated += 1
            continue
        icon = IconRegistry(
            icon_id=item["icon_id"],
            original_name=item.get("original_name", item["icon_id"]),
            name_zh=item.get("name_zh"),
            category=item.get("category", "other"),
            file_path=item["file_path"],
            default_width=item.get("default_width", 48),
            default_height=item.get("default_height", 48),
            device_type=item.get("device_type"),
            enabled=True,
            source=item.get("fmt", "svg"),
        )
        db.add(icon)
        created += 1
    db.flush()
    _sync_icon_categories(db)
    # 唯一性兜底
    total = db.scalar(select(func.count()).select_from(IconRegistry)) or 0
    return {"created": created, "updated": updated, "skipped": skipped, "total": total}


def upload_icon(db: Session, upload: UploadFile, category: str, name_zh: str | None) -> IconRegistry:
    allowed = {".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in allowed:
        raise ConflictError(f"不支持的图标格式：{suffix}")
    category = validate_icon_category(db, (category or "other").strip() or "other")
    category_dir = PROJECT_ROOT / "resources" / "icons" / category
    category_dir.mkdir(parents=True, exist_ok=True)
    icon_id = f"custom_{category}_{upload.filename}"
    target = category_dir / icon_id
    content = upload.file.read()
    target.write_bytes(content)
    icon = IconRegistry(
        icon_id=icon_id,
        original_name=upload.filename or icon_id,
        name_zh=name_zh,
        category=category,
        file_path=f"{category}/{icon_id}",
        default_width=48,
        default_height=48,
        device_type=None,
        enabled=True,
        source="upload",
    )
    db.add(icon)
    db.flush()
    return icon


# ---------- 站点与型号 ----------

def list_sites(db: Session) -> list[Site]:
    return list(db.scalars(select(Site).order_by(Site.id)))


def get_site(db: Session, site_id: int) -> Site:
    site = db.get(Site, site_id)
    if site is None:
        raise NotFoundError(f"站点不存在：{site_id}")
    return site


def create_site(db: Session, name: str, code: str | None, description: str | None) -> Site:
    exists = db.scalar(select(Site).where(Site.name == name))
    if exists:
        raise ConflictError(f"站点名称已存在：{name}")
    if code:
        code_exists = db.scalar(select(Site).where(Site.code == code))
        if code_exists:
            raise ConflictError(f"站点编码已存在：{code}")
    site = Site(name=name, code=code, description=description)
    db.add(site)
    db.flush()
    return site


def update_site(db: Session, site_id: int, payload) -> Site:
    """更新站点基本信息；名称与编码需保持唯一。"""
    site = get_site(db, site_id)
    data = payload.model_dump(exclude_unset=True)

    name = data.get("name")
    if name and name != site.name:
        dup = db.scalar(select(Site).where(Site.name == name, Site.id != site_id))
        if dup:
            raise ConflictError(f"站点名称已存在：{name}")
        site.name = name

    if "code" in data:
        code = data["code"]
        if code:
            dup = db.scalar(select(Site).where(Site.code == code, Site.id != site_id))
            if dup:
                raise ConflictError(f"站点编码已存在：{code}")
        site.code = code

    if "description" in data:
        site.description = data["description"]

    db.flush()
    return site


def site_stats(db: Session, site_id: int) -> dict[str, int]:
    """统计站点下挂的设备、机房、机柜、网段、链路与拓扑数量。"""
    room_ids = list(db.scalars(select(Room.id).where(Room.site_id == site_id)))
    rack_count = 0
    if room_ids:
        rack_count = db.scalar(
            select(func.count()).select_from(Rack).where(Rack.room_id.in_(room_ids))
        ) or 0
    return {
        "device_count": db.scalar(
            select(func.count()).select_from(Device).where(Device.site_id == site_id)
        ) or 0,
        "room_count": len(room_ids),
        "rack_count": rack_count,
        "ip_prefix_count": db.scalar(
            select(func.count()).select_from(IpPrefix).where(IpPrefix.site_id == site_id)
        ) or 0,
        "link_count": db.scalar(
            select(func.count()).select_from(Link).where(Link.site_id == site_id)
        ) or 0,
        "topology_count": db.scalar(
            select(func.count()).select_from(Topology).where(Topology.site_id == site_id)
        ) or 0,
    }


def delete_site_check(db: Session, site_id: int) -> SiteDeleteCheck:
    """删除前检查：机房与设备为 RESTRICT 关联，存在则不允许删除。"""
    get_site(db, site_id)
    reasons: list[str] = []
    device_count = db.scalar(
        select(func.count()).select_from(Device).where(Device.site_id == site_id)
    ) or 0
    if device_count:
        reasons.append(f"存在 {device_count} 台归属该站点的设备")
    room_count = db.scalar(
        select(func.count()).select_from(Room).where(Room.site_id == site_id)
    ) or 0
    if room_count:
        reasons.append(f"存在 {room_count} 个归属该站点的机房")
    return SiteDeleteCheck(can_delete=not reasons, reasons=reasons)


def delete_site(db: Session, site_id: int) -> None:
    check = delete_site_check(db, site_id)
    if not check.can_delete:
        raise ConflictError("站点存在关联对象，无法删除：" + "；".join(check.reasons))
    site = get_site(db, site_id)
    db.delete(site)
    db.flush()


def list_device_models(db: Session) -> list[DeviceModel]:
    return list(db.scalars(select(DeviceModel).order_by(DeviceModel.id)))


def create_device_model(
    db: Session,
    vendor: str,
    model: str,
    device_type: str,
    cli_type: str,
    default_icon_id: int | None,
) -> DeviceModel:
    exists = db.scalar(
        select(DeviceModel).where(DeviceModel.vendor == vendor, DeviceModel.model == model)
    )
    if exists:
        raise ConflictError(f"设备型号已存在：{vendor} {model}")
    dm = DeviceModel(
        vendor=vendor,
        model=model,
        device_type=device_type,
        cli_type=cli_type,
        default_icon_id=default_icon_id,
    )
    db.add(dm)
    db.flush()
    return dm


# ---------- 设备 ----------

def to_device_out(db: Session, device: Device):
    """组装设备详情输出（含接口与图标）。"""
    from app.schemas.assets import DeviceOut, IconOut

    icon = None
    if device.icon_id:
        icon_row = db.get(IconRegistry, device.icon_id)
        if icon_row:
            icon = IconOut.model_validate(icon_row)
    data = DeviceOut.model_validate(device)
    data.icon = icon
    return data


def _load_device(db: Session, device_id: int) -> Device:
    device = db.scalar(
        select(Device)
        .options(selectinload(Device.interfaces))
        .where(Device.id == device_id)
    )
    if device is None:
        raise NotFoundError(f"设备不存在：{device_id}")
    return device


def get_device(db: Session, device_id: int) -> Device:
    return _load_device(db, device_id)


def list_devices(
    db: Session, *, page: int, page_size: int, keyword: str | None, device_type: str | None, status: str | None
) -> tuple[int, list[Device]]:
    query = select(Device).options(selectinload(Device.interfaces))
    count_query = select(func.count()).select_from(Device)
    if keyword:
        like = f"%{keyword}%"
        cond = Device.name.like(like) | Device.management_ip.like(like) | Device.serial_number.like(like)
        query = query.where(cond)
        count_query = count_query.where(cond)
    if device_type:
        query = query.where(Device.device_type == device_type)
        count_query = count_query.where(Device.device_type == device_type)
    if status:
        query = query.where(Device.status == status)
        count_query = count_query.where(Device.status == status)
    total = db.scalar(count_query) or 0
    devices = list(
        db.scalars(
            query.order_by(Device.id.desc()).offset((page - 1) * page_size).limit(page_size)
        )
    )
    return total, devices


def create_device(db: Session, payload: DeviceCreate) -> Device:
    if payload.asset_no:
        exists = db.scalar(select(Device).where(Device.asset_no == payload.asset_no))
        if exists:
            raise ConflictError(f"资产编号已存在：{payload.asset_no}")

    data: dict[str, Any] = payload.model_dump(exclude={"interfaces"})
    device = Device(**data)
    db.add(device)
    db.flush()
    for iface in payload.interfaces:
        db.add(DeviceInterface(device_id=device.id, **iface.model_dump()))
    db.flush()
    return _load_device(db, device.id)


def launch_rdp(db: Session, device_id: int) -> dict[str, str]:
    """在服务端本机拉起 Windows 远程桌面（mstsc）直连设备。

    本系统为服务端与浏览器同机部署：点击「RDP 直连」即在当前电脑弹出远程
    桌面窗口，无需下载 .rdp 文件。需要浏览器内渲染时请改用「网页内 RDP（H5）」，
    该入口走纯 Node H5 网关；本函数保留为本机直连的快捷方案。
    """
    device = _load_device(db, device_id)
    host = (device.management_ip or "").strip()
    if not host:
        raise ConflictError("设备未配置管理 IP，无法发起远程桌面")
    if sys.platform != "win32":
        raise ConflictError("仅在 Windows 服务端支持直接拉起远程桌面，请改用下载 .rdp 文件")
    port = device.rdp_port or 3389
    try:
        subprocess.Popen(
            ["mstsc", f"/v:{host}:{port}"],
            shell=False,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            close_fds=True,
        )
    except OSError as exc:
        raise ConflictError(f"启动远程桌面失败：{exc}") from exc
    username_hint = f"（用户名 {device.rdp_username}）" if device.rdp_username else ""
    return {
        "message": f"已发起远程桌面：{host}:{port}{username_hint}",
        "target": f"{host}:{port}",
    }


def update_device(db: Session, device_id: int, payload: DeviceUpdate) -> Device:
    device = _load_device(db, device_id)
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(device, key, value)
    db.flush()
    return _load_device(db, device_id)


def delete_device_check(db: Session, device_id: int) -> DeviceDeleteCheck:
    device = db.scalar(select(Device).where(Device.id == device_id))
    if device is None:
        raise NotFoundError(f"设备不存在：{device_id}")
    reasons: list[str] = []
    link_count = db.scalar(
        select(func.count()).select_from(LinkEndpoint).where(LinkEndpoint.device_id == device_id)
    )
    if link_count:
        reasons.append(f"被 {link_count} 条链路端点引用")
    node_count = db.scalar(
        select(func.count()).select_from(TopologyNode).where(TopologyNode.device_id == device_id)
    )
    if node_count:
        reasons.append(f"被 {node_count} 个拓扑节点引用")
    rack_count = db.scalar(
        select(func.count()).select_from(RackInstallation).where(RackInstallation.device_id == device_id)
    )
    if rack_count:
        reasons.append(f"被 {rack_count} 条机柜安装记录引用")
    ip_count = db.scalar(
        select(func.count()).select_from(IpAddress).where(IpAddress.device_id == device_id)
    )
    if ip_count:
        reasons.append(f"被 {ip_count} 个 IP 地址引用")
    credential_count = db.scalar(
        select(func.count()).select_from(DeviceCredential).where(DeviceCredential.device_id == device_id)
    ) or 0
    if credential_count:
        reasons.append(f"存在 {credential_count} 个 SSH 凭据")
    session_count = db.scalar(
        select(func.count()).select_from(DeviceSession).where(DeviceSession.device_id == device_id)
    ) or 0
    if session_count:
        reasons.append(f"存在 {session_count} 条远程会话记录")
    backup_count = db.scalar(
        select(func.count()).select_from(DeviceConfigBackup).where(DeviceConfigBackup.device_id == device_id)
    ) or 0
    if backup_count:
        reasons.append(f"存在 {backup_count} 份配置备份")
    return DeviceDeleteCheck(can_delete=not reasons, reasons=reasons)


def delete_device(db: Session, device_id: int) -> None:
    check = delete_device_check(db, device_id)
    if not check.can_delete:
        raise ConflictError("设备存在关联关系，无法删除：" + "；".join(check.reasons))
    device = _load_device(db, device_id)
    db.delete(device)
    db.flush()


# ---------- 接口 ----------

def add_interface(db: Session, device_id: int, payload: InterfaceCreate) -> DeviceInterface:
    _load_device(db, device_id)
    exists = db.scalar(
        select(DeviceInterface).where(
            DeviceInterface.device_id == device_id, DeviceInterface.name == payload.name
        )
    )
    if exists:
        raise ConflictError(f"接口名称已存在：{payload.name}")
    iface = DeviceInterface(device_id=device_id, source="manual", **payload.model_dump())
    db.add(iface)
    db.flush()
    return iface


def update_interface(db: Session, device_id: int, iface_id: int, payload: InterfaceUpdate) -> DeviceInterface:
    iface = db.scalar(
        select(DeviceInterface).where(
            DeviceInterface.id == iface_id, DeviceInterface.device_id == device_id
        )
    )
    if iface is None:
        raise NotFoundError("接口不存在")
    updates = payload.model_dump(exclude_unset=True)
    changed_fields: list[str] = []
    for key, value in updates.items():
        if getattr(iface, key, None) != value:
            changed_fields.append(key)
        setattr(iface, key, value)
    # 人工显式改过的字段记入锁定清单，后续「从配置同步」时不会被配置文本覆盖
    if changed_fields:
        interface_service.mark_manual_fields(iface, changed_fields)
    db.flush()
    return iface


def delete_interface(db: Session, device_id: int, iface_id: int) -> None:
    iface = db.scalar(
        select(DeviceInterface).where(
            DeviceInterface.id == iface_id, DeviceInterface.device_id == device_id
        )
    )
    if iface is None:
        raise NotFoundError("接口不存在")
    db.delete(iface)
    db.flush()
