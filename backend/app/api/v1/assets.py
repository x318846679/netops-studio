"""图标、站点、设备型号、设备资产与接口 API。"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.core.errors import ConflictError
from app.models.auth import User
from app.schemas.assets import (
    DeviceCreate,
    DeviceDeleteCheck,
    DeviceListOut,
    DeviceModelCreate,
    DeviceModelOut,
    DeviceOut,
    DeviceUpdate,
    IconBatchDeleteRequest,
    IconCategoryCreate,
    IconCategoryOut,
    IconDeleteResult,
    IconImportResult,
    IconMoveRequest,
    IconMoveResult,
    IconOut,
    IconUpdate,
    ImportColumn,
    ImportPreview,
    ImportPreviewRow,
    ImportResult,
    ImportRowResult,
    ImportTemplate,
    InterfaceCreate,
    RdpCredentialOut,
    RdpSessionCreate,
    RdpSessionOut,
    InterfaceOut,
    InterfaceUpdate,
    SiteCreate,
    SiteDeleteCheck,
    SiteDetailOut,
    SiteOut,
    SiteStats,
    SiteUpdate,
)
from app.schemas.interfaces import (
    InterfaceAnalyzeRequest,
    InterfaceAnalyzeResult,
    InterfaceListOut,
    InterfaceStatusCollectRequest,
    InterfaceSyncRequest,
    InterfaceSyncResult,
)
from app.services import asset_service, collector_service, device_import_service, interface_service, rdp_gateway_service

router = APIRouter(prefix="/assets", tags=["设备资产"])


# ---------- 图标 ----------

@router.get("/icons", response_model=list[IconOut], summary="图标列表")
def list_icons(
    category: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[IconOut]:
    return asset_service.list_icons(db, category=category)


@router.get("/icons/categories", response_model=list[IconCategoryOut], summary="图标分类列表")
def list_icon_categories(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[IconCategoryOut]:
    return asset_service.list_icon_categories(db)


@router.post("/icons/categories", response_model=IconCategoryOut, summary="新增自定义图标分类")
def create_icon_category(
    payload: IconCategoryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconCategoryOut:
    row = asset_service.create_icon_category(db, payload.name, payload.code)
    log_action(db, "icon.category.create", user_id=user.id, username=user.username,
               target_type="icon_category", target_id=row.id,
               after={"code": row.code, "name": row.name})
    db.commit()
    return row


@router.delete("/icons/categories/{code}", status_code=204, summary="删除自定义图标分类")
def delete_icon_category(
    code: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> Response:
    asset_service.delete_icon_category(db, code)
    log_action(db, "icon.category.delete", user_id=user.id, username=user.username,
               target_type="icon_category", after={"code": code})
    db.commit()
    return Response(status_code=204)


@router.post("/icons/import", response_model=IconImportResult, summary="从注册表 JSON 导入图标")
def import_icons(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconImportResult:
    result = asset_service.import_icons_from_registry(db)
    log_action(db, "icon.import", user_id=user.id, username=user.username,
               target_type="icon_registry", after=result)
    db.commit()
    return IconImportResult(**result)


@router.post("/icons/upload", response_model=IconOut, summary="上传自定义图标")
def upload_icon(
    file: Annotated[UploadFile, File(description="图标文件")],
    category: str = Form(default="other"),
    name_zh: str | None = Form(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconOut:
    icon = asset_service.upload_icon(db, file, category, name_zh)
    log_action(db, "icon.upload", user_id=user.id, username=user.username,
               target_type="icon", target_id=icon.id, after={"icon_id": icon.icon_id})
    db.commit()
    db.refresh(icon)
    return IconOut.model_validate(icon)


@router.put("/icons/{icon_id}", response_model=IconOut, summary="更新图标属性/转移分类")
def update_icon(
    icon_id: int,
    payload: IconUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconOut:
    icon = asset_service.update_icon(db, icon_id, payload)
    log_action(db, "icon.update", user_id=user.id, username=user.username,
               target_type="icon_registry", target_id=icon.id,
               after=payload.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(icon)
    return IconOut.model_validate(icon)


@router.post("/icons/move-category", response_model=IconMoveResult, summary="批量转移图标分类")
def move_icons_category(
    payload: IconMoveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconMoveResult:
    updated = asset_service.move_icons_category(db, payload.icon_ids, payload.category)
    log_action(db, "icon.move_category", user_id=user.id, username=user.username,
               target_type="icon_registry",
               after={"count": updated, "category": payload.category, "icon_ids": payload.icon_ids})
    db.commit()
    return IconMoveResult(updated=updated, category=payload.category.strip())


@router.delete("/icons/{icon_id}", response_model=IconDeleteResult, summary="删除图标")
def delete_icon(
    icon_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconDeleteResult:
    result = asset_service.delete_icon(db, icon_id)
    log_action(db, "icon.delete", user_id=user.id, username=user.username,
               target_type="icon_registry", target_id=icon_id, after=result)
    db.commit()
    return IconDeleteResult(**result)


@router.post("/icons/batch-delete", response_model=IconDeleteResult, summary="批量删除图标")
def batch_delete_icons(
    payload: IconBatchDeleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> IconDeleteResult:
    result = asset_service.delete_icons(db, payload.icon_ids)
    log_action(db, "icon.batch_delete", user_id=user.id, username=user.username,
               target_type="icon_registry", after={**result, "icon_ids": payload.icon_ids})
    db.commit()
    return IconDeleteResult(**result)


# ---------- 站点 ----------

@router.get("/sites", response_model=list[SiteOut], summary="站点列表")
def list_sites(db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> list[SiteOut]:
    return asset_service.list_sites(db)


@router.post("/sites", response_model=SiteOut, summary="新建站点")
def create_site(
    payload: SiteCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> SiteOut:
    site = asset_service.create_site(db, payload.name, payload.code, payload.description)
    log_action(db, "site.create", user_id=user.id, username=user.username,
               target_type="site", target_id=site.id, after=payload.model_dump())
    db.commit()
    return SiteOut.model_validate(site)


@router.get("/sites/{site_id}", response_model=SiteDetailOut, summary="站点详情")
def get_site(
    site_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> SiteDetailOut:
    site = asset_service.get_site(db, site_id)
    stats = asset_service.site_stats(db, site_id)
    detail = SiteDetailOut.model_validate(site)
    detail.stats = SiteStats(**stats)
    return detail


@router.put("/sites/{site_id}", response_model=SiteOut, summary="更新站点")
def update_site(
    site_id: int,
    payload: SiteUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> SiteOut:
    site = asset_service.update_site(db, site_id, payload)
    log_action(db, "site.update", user_id=user.id, username=user.username,
               target_type="site", target_id=site_id, after=payload.model_dump(exclude_unset=True))
    db.commit()
    return SiteOut.model_validate(site)


@router.get("/sites/{site_id}/delete-check", response_model=SiteDeleteCheck, summary="删除前关联检查")
def site_delete_check(
    site_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> SiteDeleteCheck:
    return asset_service.delete_site_check(db, site_id)


@router.delete("/sites/{site_id}", summary="删除站点")
def delete_site(
    site_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> dict[str, str]:
    asset_service.delete_site(db, site_id)
    log_action(db, "site.delete", user_id=user.id, username=user.username,
               target_type="site", target_id=site_id)
    db.commit()
    return {"message": "站点已删除"}


# ---------- 设备型号 ----------

@router.get("/device-models", response_model=list[DeviceModelOut], summary="设备型号列表")
def list_device_models(
    db: Session = Depends(get_db), _user: User = Depends(get_current_user)
) -> list[DeviceModelOut]:
    return asset_service.list_device_models(db)


@router.post("/device-models", response_model=DeviceModelOut, summary="新建设备型号")
def create_device_model(
    payload: DeviceModelCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> DeviceModelOut:
    dm = asset_service.create_device_model(
        db, payload.vendor, payload.model, payload.device_type,
        payload.cli_type, payload.default_icon_id,
    )
    log_action(db, "device_model.create", user_id=user.id, username=user.username,
               target_type="device_model", target_id=dm.id, after=payload.model_dump())
    db.commit()
    return DeviceModelOut.model_validate(dm)


# ---------- 设备 ----------

@router.get("/devices", response_model=DeviceListOut, summary="设备列表")
def list_devices(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = None,
    device_type: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> DeviceListOut:
    total, devices = asset_service.list_devices(
        db, page=page, page_size=page_size, keyword=keyword,
        device_type=device_type, status=status,
    )
    return DeviceListOut(
        total=total,
        items=[asset_service.to_device_out(db, d) for d in devices],
        page=page,
        page_size=page_size,
    )


@router.post("/devices", response_model=DeviceOut, summary="新建设备")
def create_device(
    payload: DeviceCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> DeviceOut:
    device = asset_service.create_device(db, payload)
    log_action(db, "device.create", user_id=user.id, username=user.username,
               target_type="device", target_id=device.id, after=payload.model_dump(mode="json"))
    db.commit()
    return asset_service.to_device_out(db, device)


# ---------- 设备批量导入 ----------

@router.get("/devices/import/template", summary="下载设备批量导入模板")
def download_import_template(
    _user: User = Depends(get_current_user),
) -> Response:
    """返回 CSV 模板（含表头与一行示例），浏览器可直接另存为文件。"""
    csv_text = device_import_service.build_template()
    # 带 BOM 让 Excel 正确识别 UTF-8 中文表头
    content = ("﻿" + csv_text).encode("utf-8")
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="device_import_template.csv"'
        },
    )


@router.get("/devices/import/schema", response_model=ImportTemplate, summary="批量导入模板说明")
def import_schema(
    _user: User = Depends(get_current_user),
) -> ImportTemplate:
    return ImportTemplate(
        columns=[
            ImportColumn(title=cn, key=key, description=desc, required=req)
            for cn, key, desc, req in device_import_service.COLUMNS
        ],
        sample=device_import_service.build_template(),
        max_rows=device_import_service.MAX_IMPORT_ROWS,
        device_types=device_import_service.VALID_DEVICE_TYPES,
        protocols=sorted(device_import_service.VALID_PROTOCOLS),
        statuses=sorted(device_import_service.VALID_STATUSES),
    )


@router.post("/devices/import/preview", response_model=ImportPreview, summary="批量导入预览校验")
async def preview_device_import(
    file: Annotated[UploadFile, File(description="CSV 文件")],
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> ImportPreview:
    """只解析与校验，不写库。用于让用户在真正导入前先看清每一行的处理结果。"""
    raw = await file.read()
    rows, header_errors = device_import_service.parse_rows(raw)
    if header_errors:
        raise ConflictError("；".join(header_errors))

    preview_rows: list[ImportPreviewRow] = []
    valid_count = 0
    for row in rows:
        errors = device_import_service.validate_row(row)
        name = row.get("name", "")
        device_type = row.get("device_type", "") or ""
        valid = not errors
        if valid:
            valid_count += 1
        preview_rows.append(ImportPreviewRow(
            line=row.get("_line", 0),
            name=name,
            device_type=device_type,
            management_ip=row.get("management_ip"),
            site=row.get("site"),
            credential=bool(row.get("username") and row.get("password")),
            valid=valid,
            errors=errors,
        ))

    warnings: list[str] = []
    if len(rows) > device_import_service.MAX_IMPORT_ROWS:
        warnings.append(
            f"共 {len(rows)} 行，超过单次上限 {device_import_service.MAX_IMPORT_ROWS} 行"
        )
    return ImportPreview(
        total=len(rows),
        valid_count=valid_count,
        invalid_count=len(rows) - valid_count,
        rows=preview_rows,
        warnings=warnings,
    )


@router.post("/devices/import", response_model=ImportResult, summary="批量导入设备与凭据")
async def import_devices(
    file: Annotated[UploadFile, File(description="CSV 文件")],
    update_existing: bool = Form(default=False, description="已存在时更新而非跳过"),
    create_refs: bool = Form(default=True, description="站点/机房/型号不存在时自动创建"),
    import_credentials: bool = Form(default=True, description="是否导入登录凭据"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> ImportResult:
    raw = await file.read()
    rows, header_errors = device_import_service.parse_rows(raw)
    if header_errors:
        raise ConflictError("；".join(header_errors))

    result = device_import_service.import_devices(
        db, rows,
        update_existing=update_existing,
        create_refs=create_refs,
        import_credentials=import_credentials,
    )
    # 审计只记录汇总与逐行处理结果，绝不记录密码明文
    log_action(
        db, "device.import", user_id=user.id, username=user.username,
        target_type="device",
        after={
            "total": result["total"],
            "created": result["created"],
            "updated": result["updated"],
            "skipped": result["skipped"],
            "failed": result["failed"],
            "credentials_created": result["credentials_created"],
            "rows": result["rows"],
        },
    )
    db.commit()
    return ImportResult(**result)


# 注意：/devices/{device_id} 这类带路径参数的路由必须排在
# /devices/import/* 之后，否则 "import" 会被当成 device_id 解析。
@router.get("/devices/{device_id}", response_model=DeviceOut, summary="设备详情")
def get_device(
    device_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> DeviceOut:
    return asset_service.to_device_out(db, asset_service.get_device(db, device_id))


@router.put("/devices/{device_id}", response_model=DeviceOut, summary="编辑设备")
def update_device(
    device_id: int,
    payload: DeviceUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> DeviceOut:
    before = asset_service.get_device(db, device_id)
    before_data = {"name": before.name, "status": before.status, "management_ip": before.management_ip}
    device = asset_service.update_device(db, device_id, payload)
    log_action(db, "device.update", user_id=user.id, username=user.username,
               target_type="device", target_id=device_id, before=before_data,
               after=payload.model_dump(mode="json", exclude_unset=True))
    db.commit()
    return asset_service.to_device_out(db, device)


@router.get("/devices/{device_id}/delete-check", response_model=DeviceDeleteCheck, summary="删除前关联检查")
def delete_check(
    device_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> DeviceDeleteCheck:
    return asset_service.delete_device_check(db, device_id)


@router.post("/devices/{device_id}/launch-rdp", summary="一键发起远程桌面（服务端本机 mstsc）")
def launch_rdp(
    device_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> dict[str, str]:
    result = asset_service.launch_rdp(db, device_id)
    log_action(db, "device.launch_rdp", user_id=user.id, username=user.username,
               target_type="device", target_id=device_id,
               after={"target": result["target"]})
    db.commit()
    return result


@router.get("/devices/{device_id}/rdp-credential", response_model=RdpCredentialOut,
            summary="查询设备已保存的图形会话账号信息（不含密码）")
def get_rdp_credential(
    device_id: int,
    protocol: str = Query("rdp", pattern="^(rdp|vnc)$"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> RdpCredentialOut:
    return RdpCredentialOut(**rdp_gateway_service.get_rdp_credential_info(db, device_id, protocol))


@router.post("/devices/{device_id}/rdp-session", summary="发起网页内远程桌面（RDP / VNC，H5 网关）")
def create_rdp_session(
    device_id: int,
    payload: RdpSessionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> RdpSessionOut:
    result = rdp_gateway_service.create_rdp_session(
        db, device_id, payload.username, payload.password,
        width=payload.width, height=payload.height, dpi=payload.dpi,
        save_credentials=payload.save_credentials,
        protocol=payload.protocol, credential_id=payload.credential_id,
        port=payload.port,
    )
    log_action(db, "device.rdp_session", user_id=user.id, username=user.username,
               target_type="device", target_id=device_id,
               after={"target": result["target"], "protocol": result["protocol"],
                      "save_credentials": payload.save_credentials})
    db.commit()
    return RdpSessionOut(**result)


@router.delete("/devices/{device_id}", summary="删除设备")
def delete_device(
    device_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> dict[str, str]:
    asset_service.delete_device(db, device_id)
    log_action(db, "device.delete", user_id=user.id, username=user.username,
               target_type="device", target_id=device_id)
    db.commit()
    return {"message": "设备已删除"}


# ---------- 接口 ----------

@router.get("/devices/{device_id}/interfaces", response_model=InterfaceListOut, summary="接口列表")
def list_interfaces(
    device_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> InterfaceListOut:
    rows, summary = interface_service.list_interfaces_out(db, device_id)
    return InterfaceListOut(
        items=[interface_service.to_out(i) for i in rows],
        summary=summary,
    )


@router.post(
    "/devices/{device_id}/interfaces/analyze",
    response_model=InterfaceAnalyzeResult,
    summary="从采集配置分析接口",
)
def analyze_interfaces(
    device_id: int,
    payload: InterfaceAnalyzeRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:read")),
) -> InterfaceAnalyzeResult:
    result = interface_service.analyze_interfaces(db, device_id, payload.backup_id)
    log_action(db, "interface.analyze", user_id=user.id, username=user.username,
               target_type="device_interface", target_id=f"device:{device_id}",
               after={"backup_id": result.backup_id, "parsed": result.parsed_count,
                      "added": len(result.added), "changed": len(result.changed),
                      "removed": len(result.removed)})
    db.commit()
    return result


@router.post(
    "/devices/{device_id}/interfaces/sync",
    response_model=InterfaceSyncResult,
    summary="应用配置分析结果到接口台账",
)
def sync_interfaces(
    device_id: int,
    payload: InterfaceSyncRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> InterfaceSyncResult:
    result = interface_service.sync_interfaces(db, device_id, payload.backup_id, payload.prune)
    log_action(db, "interface.sync", user_id=user.id, username=user.username,
               target_type="device_interface", target_id=f"device:{device_id}",
               after={"backup_id": result.backup_id, "created": result.created,
                      "updated": result.updated, "removed": result.removed})
    db.commit()
    return result


@router.post(
    "/devices/{device_id}/interfaces/collect-status",
    summary="从设备采集端口真实运行状态",
)
def collect_interface_status(
    device_id: int,
    payload: InterfaceStatusCollectRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> dict:
    """立即登录设备采集端口状态并写入接口台账。

    与「配置采集」不同，这里取的是设备上报的**真实运行状态**——配置里的
    ``undo shutdown`` 只能说明管理状态，无法反映链路是否真的 up。
    """
    result = collector_service.collect_status_now(db, device_id, payload.credential_id)
    log_action(
        db, "interface.collect_status", user_id=user.id, username=user.username,
        target_type="device_interface", target_id=f"device:{device_id}",
        after={"parsed": result["parsed"], "updated": result["updated"]},
    )
    db.commit()
    return {
        "message": "端口状态采集完成",
        "summary": result["summary"],
        "updated": result["updated"],
        "parsed": result["parsed"],
    }


@router.post("/devices/{device_id}/interfaces", response_model=InterfaceOut, summary="新增接口")
def add_interface(
    device_id: int,
    payload: InterfaceCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> InterfaceOut:
    iface = asset_service.add_interface(db, device_id, payload)
    log_action(db, "interface.create", user_id=user.id, username=user.username,
               target_type="device_interface", target_id=f"device:{device_id}/iface:{iface.id}",
               after=payload.model_dump())
    db.commit()
    return InterfaceOut.model_validate(iface)


@router.put("/devices/{device_id}/interfaces/{iface_id}", response_model=InterfaceOut, summary="编辑接口")
def update_interface(
    device_id: int,
    iface_id: int,
    payload: InterfaceUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> InterfaceOut:
    iface = asset_service.update_interface(db, device_id, iface_id, payload)
    log_action(db, "interface.update", user_id=user.id, username=user.username,
               target_type="device_interface", target_id=iface_id,
               after=payload.model_dump(exclude_unset=True))
    db.commit()
    return InterfaceOut.model_validate(iface)


@router.delete("/devices/{device_id}/interfaces/{iface_id}", summary="删除接口")
def delete_interface(
    device_id: int,
    iface_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("device:write")),
) -> dict[str, str]:
    asset_service.delete_interface(db, device_id, iface_id)
    log_action(db, "interface.delete", user_id=user.id, username=user.username,
               target_type="device_interface", target_id=iface_id)
    db.commit()
    return {"message": "接口已删除"}
