"""室内平面图 API。"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.floorplans import (
    BackgroundOut, DrawingUpdate, FloorPlanCreate, FloorPlanOut, FloorPlanUpdate,
)
from app.services import floorplan_service

router = APIRouter(prefix="/floorplans", tags=["室内平面图"])


@router.get("", response_model=list[FloorPlanOut], summary="平面图列表")
def list_plans(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return floorplan_service.list_plans(db)


@router.post("", response_model=FloorPlanOut, summary="新建平面图")
def create_plan(
    payload: FloorPlanCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
):
    plan = floorplan_service.create_plan(db, payload, user.id)
    log_action(db, "floorplan.create", user_id=user.id, username=user.username,
               target_type="floorplan", target_id=plan.id, after=payload.model_dump(), commit=False)
    db.commit()
    db.refresh(plan)
    return plan


@router.get("/{plan_id}", response_model=FloorPlanOut, summary="平面图详情")
def get_plan(plan_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return floorplan_service._get_plan(db, plan_id)


@router.put("/{plan_id}", response_model=FloorPlanOut, summary="更新平面图属性")
def update_plan(
    plan_id: int,
    payload: FloorPlanUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
):
    plan = floorplan_service.update_plan(db, plan_id, payload)
    log_action(db, "floorplan.update", user_id=user.id, username=user.username,
               target_type="floorplan", target_id=plan_id, after=payload.model_dump(exclude_unset=True), commit=False)
    db.commit()
    db.refresh(plan)
    return plan


@router.delete("/{plan_id}", summary="删除平面图")
def delete_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
):
    floorplan_service.delete_plan(db, plan_id)
    log_action(db, "floorplan.delete", user_id=user.id, username=user.username,
               target_type="floorplan", target_id=plan_id, commit=False)
    db.commit()
    return {"message": "平面图已删除"}


@router.put("/{plan_id}/drawing", response_model=FloorPlanOut, summary="保存整张图纸")
def save_drawing(
    plan_id: int,
    payload: DrawingUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
):
    plan = floorplan_service.save_drawing(db, plan_id, payload)
    log_action(db, "floorplan.save_drawing", user_id=user.id, username=user.username,
               target_type="floorplan", target_id=plan_id,
               after={"elements": len(payload.elements)}, commit=False)
    db.commit()
    db.refresh(plan)
    return plan


@router.post("/{plan_id}/background", response_model=BackgroundOut, summary="上传/更换图纸底图")
def upload_background(
    plan_id: int,
    file: Annotated[UploadFile, File(description="底图文件")],
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
):
    result = floorplan_service.upload_background(db, plan_id, file)
    log_action(db, "floorplan.upload_background", user_id=user.id, username=user.username,
               target_type="floorplan", target_id=plan_id, after={"path": result.path}, commit=False)
    db.commit()
    return result


@router.delete("/{plan_id}/background", summary="移除图纸底图")
def remove_background(
    plan_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("topology:write")),
):
    plan = floorplan_service._get_plan(db, plan_id)
    old = plan.background_path
    plan.background_path = None
    db.flush()
    if old:
        floorplan_service._remove_image(old)
    log_action(db, "floorplan.remove_background", user_id=user.id, username=user.username,
               target_type="floorplan", target_id=plan_id, commit=False)
    db.commit()
    return {"message": "底图已移除"}


@router.get("/{plan_id}/background/image", summary="读取底图原文件")
def get_background_image(
    plan_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    plan = floorplan_service._get_plan(db, plan_id)
    if not plan.background_path:
        return Response(status_code=404, content=b"")
    image = floorplan_service.BACKGROUND_DIR / plan.background_path
    if not image.is_file():
        return Response(status_code=404, content=b"")
    suffix = image.suffix.lower()
    media = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}.get(suffix, "application/octet-stream")
    return Response(content=image.read_bytes(), media_type=media)
