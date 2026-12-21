"""IPAM API：网段 / IP 地址 / VLAN / VRF / 冲突检测 / 统计 / ARP 在线探测。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.core.errors import ConflictError
from app.models.assets import Device
from app.models.auth import User
from app.models.network import ArpProbeConfig
from app.schemas.ipam import (
    AddressCreate,
    AddressImportPreview,
    AddressImportResult,
    AddressList,
    AddressOut,
    AddressUpdate,
    AllocationHints,
    ArpProbeApplyResult,
    ArpProbeConfigCreate,
    ArpProbeConfigOut,
    ArpProbeConfigUpdate,
    ArpProbeRecordOut,
    ArpProbeRecordPage,
    ArpProbeRunResult,
    AutoAllocateRequest,
    ConflictReport,
    IpamStats,
    OverlapCheck,
    OverlapResult,
    PrefixCreate,
    PrefixDetail,
    PrefixOut,
    PrefixUpdate,
    VlanCreate,
    VlanOut,
    VrfCreate,
    VrfOut,
)
from app.services import arp_probe_service, arp_scheduler, ipam_import_service, ipam_service

router = APIRouter(prefix="/ipam", tags=["IP 地址管理"])


def _arp_record_out(row) -> ArpProbeRecordOut:
    return ArpProbeRecordOut(
        id=row.id,
        config_id=row.config_id,
        device_id=row.device_id,
        address=row.address,
        mac_address=row.mac_address,
        online_status=row.online_status,
        ip_address_id=row.ip_address_id,
        probed_at=row.probed_at,
        source_device_ids=arp_probe_service.record_source_ids(row),
    )


# ---------- VRF / VLAN ----------

@router.get("/vrfs", response_model=list[VrfOut], summary="VRF 列表")
def list_vrfs(db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> list[VrfOut]:
    return ipam_service.list_vrfs(db)


@router.post("/vrfs", response_model=VrfOut, summary="新建 VRF")
def create_vrf(
    payload: VrfCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> VrfOut:
    vrf = ipam_service.create_vrf(db, payload)
    log_action(db, "ipam.vrf.create", user_id=user.id, username=user.username,
               target_type="vrf", target_id=vrf.id, after=payload.model_dump())
    db.commit()
    return VrfOut.model_validate(vrf)


@router.delete("/vrfs/{vrf_id}", summary="删除 VRF")
def delete_vrf(
    vrf_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict[str, str]:
    ipam_service.delete_vrf(db, vrf_id)
    log_action(db, "ipam.vrf.delete", user_id=user.id, username=user.username,
               target_type="vrf", target_id=vrf_id)
    db.commit()
    return {"message": "VRF 已删除"}


@router.get("/vlans", response_model=list[VlanOut], summary="VLAN 列表")
def list_vlans(db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> list[VlanOut]:
    return ipam_service.list_vlans(db)


@router.post("/vlans", response_model=VlanOut, summary="新建 VLAN")
def create_vlan(
    payload: VlanCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> VlanOut:
    vlan = ipam_service.create_vlan(db, payload)
    log_action(db, "ipam.vlan.create", user_id=user.id, username=user.username,
               target_type="vlan", target_id=vlan.id, after=payload.model_dump())
    db.commit()
    return VlanOut.model_validate(vlan)


@router.delete("/vlans/{vlan_id}", summary="删除 VLAN")
def delete_vlan(
    vlan_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict[str, str]:
    ipam_service.delete_vlan(db, vlan_id)
    log_action(db, "ipam.vlan.delete", user_id=user.id, username=user.username,
               target_type="vlan", target_id=vlan_id)
    db.commit()
    return {"message": "VLAN 已删除"}


# ---------- 网段 ----------

@router.get("/prefixes", response_model=list[PrefixOut], summary="网段列表")
def list_prefixes(
    site_id: int | None = None,
    vrf_id: int | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[PrefixOut]:
    return ipam_service.list_prefixes(db, site_id=site_id, vrf_id=vrf_id)


@router.post("/prefixes", response_model=PrefixOut, summary="新建网段")
def create_prefix(
    payload: PrefixCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> PrefixOut:
    prefix = ipam_service.create_prefix(db, payload)
    log_action(db, "ipam.prefix.create", user_id=user.id, username=user.username,
               target_type="ip_prefix", target_id=prefix.id, after=payload.model_dump())
    db.commit()
    return ipam_service._prefix_to_out(db, prefix)


@router.post("/prefixes/check-overlap", response_model=OverlapResult, summary="网段重叠检测")
def check_overlap(
    payload: OverlapCheck,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> OverlapResult:
    return ipam_service.check_overlap(db, payload.cidr, payload.exclude_prefix_id, payload.vrf_id)


@router.get("/prefixes/{prefix_id}", response_model=PrefixDetail, summary="网段详情")
def get_prefix(
    prefix_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> PrefixDetail:
    return ipam_service.get_prefix_detail(db, prefix_id)


@router.put("/prefixes/{prefix_id}", response_model=PrefixOut, summary="编辑网段")
def update_prefix(
    prefix_id: int,
    payload: PrefixUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> PrefixOut:
    prefix = ipam_service.update_prefix(db, prefix_id, payload)
    log_action(db, "ipam.prefix.update", user_id=user.id, username=user.username,
               target_type="ip_prefix", target_id=prefix_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return ipam_service._prefix_to_out(db, prefix)


@router.delete("/prefixes/{prefix_id}", summary="删除网段")
def delete_prefix(
    prefix_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict[str, str]:
    ipam_service.delete_prefix(db, prefix_id)
    log_action(db, "ipam.prefix.delete", user_id=user.id, username=user.username,
               target_type="ip_prefix", target_id=prefix_id)
    db.commit()
    return {"message": "网段已删除"}


# ---------- IP 地址 ----------

@router.get("/addresses", response_model=AddressList, summary="IP 地址列表")
def list_addresses(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    prefix_id: int | None = None,
    status: str | None = None,
    device_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> AddressList:
    total, items = ipam_service.list_addresses(
        db, page=page, page_size=page_size, prefix_id=prefix_id,
        status=status, device_id=device_id, keyword=keyword,
    )
    return AddressList(total=total, items=items, page=page, page_size=page_size)


@router.get("/addresses/export", summary="导出 IP 地址 CSV")
def export_addresses(
    prefix_id: int | None = None,
    status: str | None = None,
    device_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> Response:
    csv_text = ipam_import_service.export_addresses_csv(
        db, prefix_id=prefix_id, status=status, device_id=device_id, keyword=keyword
    )
    content = ("\ufeff" + csv_text).encode("utf-8")
    filename = f"ipam_addresses_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/addresses/import/template", summary="下载 IP 地址导入模板")
def download_address_import_template(
    _user: User = Depends(get_current_user),
) -> Response:
    content = ("\ufeff" + ipam_import_service.build_template()).encode("utf-8")
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ipam_address_import_template.csv"'},
    )


@router.post(
    "/addresses/import/preview",
    response_model=AddressImportPreview,
    summary="IP 地址批量导入预览校验",
)
async def preview_address_import(
    file: Annotated[UploadFile, File(description="CSV 文件")],
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> AddressImportPreview:
    raw = await file.read()
    rows, header_errors = ipam_import_service.parse_rows(raw)
    if header_errors:
        raise ConflictError("；".join(header_errors))
    return AddressImportPreview(**ipam_import_service.preview_addresses(db, rows))


@router.post(
    "/addresses/import",
    response_model=AddressImportResult,
    summary="批量导入 IP 地址",
)
async def import_addresses_csv(
    file: Annotated[UploadFile, File(description="CSV 文件")],
    update_existing: bool = Form(default=True, description="已存在地址时更新归属信息"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> AddressImportResult:
    raw = await file.read()
    rows, header_errors = ipam_import_service.parse_rows(raw)
    if header_errors:
        raise ConflictError("；".join(header_errors))
    result = ipam_import_service.import_addresses(
        db, rows, update_existing=update_existing
    )
    log_action(
        db, "ipam.address.import", user_id=user.id, username=user.username,
        target_type="ip_address",
        after={key: result[key] for key in ("total", "created", "updated", "skipped", "failed")},
    )
    db.commit()
    return AddressImportResult(**result)


@router.post("/addresses", summary="分配 IP 地址")
def create_address(
    payload: AddressCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict:
    address = ipam_service.create_address(db, payload)
    log_action(db, "ipam.address.allocate", user_id=user.id, username=user.username,
               target_type="ip_address", target_id=address.id, after=payload.model_dump())
    db.commit()
    return {"id": address.id, "address": address.address, "status": address.status}


@router.post("/addresses/auto-allocate", summary="从网段自动分配 IP")
def auto_allocate(
    payload: AutoAllocateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict:
    addresses = ipam_service.auto_allocate(db, payload)
    log_action(db, "ipam.address.auto_allocate", user_id=user.id, username=user.username,
               target_type="ip_prefix", target_id=payload.prefix_id,
               after={"count": len(addresses), "status": payload.status})
    db.commit()
    return {
        "allocated": len(addresses),
        "addresses": [{"id": a.id, "address": a.address, "status": a.status} for a in addresses],
    }


@router.put("/addresses/{address_id}", response_model=AddressOut, summary="更新 IP 地址")
def update_address(
    address_id: int,
    payload: AddressUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> AddressOut:
    address = ipam_service.update_address(db, address_id, payload)
    log_action(db, "ipam.address.update", user_id=user.id, username=user.username,
               target_type="ip_address", target_id=address_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return ipam_service._address_to_out(db, address)


@router.post("/addresses/{address_id}/release", summary="释放 IP 地址")
def release_address(
    address_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict:
    address = ipam_service.release_address(db, address_id)
    log_action(db, "ipam.address.release", user_id=user.id, username=user.username,
               target_type="ip_address", target_id=address_id)
    db.commit()
    return {"id": address.id, "address": address.address, "status": address.status}


@router.delete("/addresses/{address_id}", summary="删除 IP 地址记录")
def delete_address(
    address_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict[str, str]:
    ipam_service.delete_address(db, address_id)
    log_action(db, "ipam.address.delete", user_id=user.id, username=user.username,
               target_type="ip_address", target_id=address_id)
    db.commit()
    return {"message": "IP 地址记录已删除"}


# ---------- 冲突与统计 ----------

@router.get("/conflicts", response_model=ConflictReport, summary="冲突检测报告")
def detect_conflicts(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> ConflictReport:
    return ipam_service.detect_conflicts(db)


@router.get("/stats", response_model=IpamStats, summary="IPAM 统计")
def get_stats(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> IpamStats:
    return ipam_service.get_stats(db)


# ---------- ARP 在线探测 ----------

def _config_out(db: Session, config: ArpProbeConfig) -> ArpProbeConfigOut:
    # site_ids 在库里存的是 JSON 字符串，schema 期望 list[int]，
    # 直接 model_validate 会因类型不符失败，故用 model_construct 逐字段装配。
    out = ArpProbeConfigOut.model_construct(
        id=config.id,
        name=config.name,
        scope=arp_probe_service.scope_of(config),
        device_id=config.device_id,
        credential_id=config.credential_id,
        command=config.command,
        interval_minutes=config.interval_minutes,
        enabled=config.enabled,
        site_ids=sorted(arp_probe_service._target_sites(config) or []),
        last_run_at=config.last_run_at,
        last_status=config.last_status,
        last_message=config.last_message,
        last_online_count=config.last_online_count,
        last_total_count=config.last_total_count,
        created_at=config.created_at,
    )
    return out


@router.get("/arp-probes", response_model=list[ArpProbeConfigOut], summary="ARP 探测配置列表")
def list_arp_probes(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[ArpProbeConfigOut]:
    return [_config_out(db, c) for c in arp_probe_service.list_configs(db)]


@router.post("/arp-probes", response_model=ArpProbeConfigOut, summary="新建 ARP 探测配置")
def create_arp_probe(
    payload: ArpProbeConfigCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> ArpProbeConfigOut:
    config = arp_probe_service.create_config(db, payload)
    log_action(db, "ipam.arp_probe.create", user_id=user.id, username=user.username,
               target_type="arp_probe_config", target_id=config.id, after=payload.model_dump())
    db.commit()
    return _config_out(db, config)


@router.put("/arp-probes/{config_id}", response_model=ArpProbeConfigOut, summary="更新 ARP 探测配置")
def update_arp_probe(
    config_id: int,
    payload: ArpProbeConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> ArpProbeConfigOut:
    config = arp_probe_service.update_config(db, config_id, payload)
    log_action(db, "ipam.arp_probe.update", user_id=user.id, username=user.username,
               target_type="arp_probe_config", target_id=config_id,
               after=payload.model_dump(exclude_unset=True))
    db.commit()
    return _config_out(db, config)


@router.delete("/arp-probes/{config_id}", summary="删除 ARP 探测配置")
def delete_arp_probe(
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict[str, str]:
    arp_probe_service.delete_config(db, config_id)
    log_action(db, "ipam.arp_probe.delete", user_id=user.id, username=user.username,
               target_type="arp_probe_config", target_id=config_id)
    db.commit()
    return {"message": "ARP 探测配置已删除"}


@router.post("/arp-probes/{config_id}/run", response_model=ArpProbeRunResult, summary="立即执行一次 ARP 探测")
def run_arp_probe(
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> ArpProbeRunResult:
    config = arp_probe_service.get_config(db, config_id)
    try:
        result = arp_probe_service.run_probe(db, config, apply_to_ipam=True)
    except Exception as exc:
        config.last_run_at = datetime.now(timezone.utc).isoformat()
        config.last_status = "failed"
        config.last_message = str(exc)[:255]
        db.commit()
        raise
    log_action(db, "ipam.arp_probe.run", user_id=user.id, username=user.username,
               target_type="arp_probe_config", target_id=config_id,
               after={"total": result["total"], "online": result["online"]})
    db.commit()
    return ArpProbeRunResult(**{k: v for k, v in result.items() if k != "entries"})


@router.post("/arp-probes/{config_id}/apply", response_model=ArpProbeApplyResult, summary="将 ARP 探测明细应用到 IPAM")
def apply_arp_probe(
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> ArpProbeApplyResult:
    """补登记历史探测明细；已存在的 IP 只更新在线证据，不重复建账。"""
    config = arp_probe_service.get_config(db, config_id)
    result = arp_probe_service.apply_probe_records(
        db, arp_probe_service.records_for_config(db, config.id)
    )
    log_action(db, "ipam.arp_probe.apply", user_id=user.id, username=user.username,
               target_type="arp_probe_config", target_id=config_id, after=result)
    db.commit()
    return ArpProbeApplyResult(**result)


@router.get("/arp-probes/{config_id}/records", response_model=ArpProbeRecordPage, summary="ARP 探测明细")
def list_arp_probe_records(
    config_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = Query(default=None, max_length=128),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> ArpProbeRecordPage:
    total, rows = arp_probe_service.search_records(
        db, config_id=config_id, page=page, page_size=page_size, keyword=keyword
    )
    return ArpProbeRecordPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[_arp_record_out(row) for row in rows],
    )


@router.delete("/arp-probes/{config_id}/records", summary="清理 ARP 探测明细")
def clear_arp_probe_records(
    config_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ipam:write")),
) -> dict[str, int]:
    removed = arp_probe_service.clear_probe_records(db, config_id)
    log_action(db, "ipam.arp_probe.records.clear", user_id=user.id, username=user.username,
               target_type="arp_probe_config", target_id=config_id, after={"removed": removed})
    db.commit()
    return {"removed": removed}


@router.get("/allocation-hints", response_model=AllocationHints, summary="IP 分配在线辅助")
def allocation_hints(
    prefix_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> AllocationHints:
    """返回在线状况统计与「在线但台账空闲」的可疑占用地址。

    自动分配会避开这些地址，避免把已被实际占用的 IP 再分配出去。
    """
    return AllocationHints(**arp_probe_service.allocation_hints(db, prefix_id))


@router.get("/arp-probe-scheduler", summary="ARP 探测调度器状态")
def arp_probe_scheduler_status(
    _user: User = Depends(get_current_user),
) -> dict:
    return arp_scheduler.scheduler_status()
