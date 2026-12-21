"""室内平面图业务逻辑。"""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import PROJECT_ROOT
from app.core.errors import ConflictError, NotFoundError
from app.models.floorplans import FloorPlan
from app.schemas.floorplans import (
    BackgroundOut, DrawingUpdate, FloorPlanCreate, FloorPlanUpdate,
)

BACKGROUND_DIR = PROJECT_ROOT / "resources" / "floorplans"
ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def _get_plan(db: Session, plan_id: int) -> FloorPlan:
    plan = db.scalar(select(FloorPlan).where(FloorPlan.id == plan_id))
    if plan is None:
        raise NotFoundError(f"平面图不存在：{plan_id}")
    return plan


def list_plans(db: Session) -> list[FloorPlan]:
    return list(db.scalars(select(FloorPlan).order_by(FloorPlan.id.desc())))


def create_plan(db: Session, payload: FloorPlanCreate, user_id: int | None = None) -> FloorPlan:
    exists = db.scalar(select(FloorPlan).where(FloorPlan.name == payload.name))
    if exists:
        raise ConflictError(f"平面图名称已存在：{payload.name}")
    plan = FloorPlan(**payload.model_dump(), created_by_id=user_id)
    db.add(plan)
    db.flush()
    return plan


def update_plan(db: Session, plan_id: int, payload: FloorPlanUpdate) -> FloorPlan:
    plan = _get_plan(db, plan_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] != plan.name:
        exists = db.scalar(select(FloorPlan).where(FloorPlan.name == data["name"]))
        if exists:
            raise ConflictError(f"平面图名称已存在：{data['name']}")
    for key, value in data.items():
        setattr(plan, key, value)
    db.flush()
    return plan


def delete_plan(db: Session, plan_id: int) -> None:
    plan = _get_plan(db, plan_id)
    old = plan.background_path
    db.delete(plan)
    db.flush()
    if old:
        _remove_image(old)


def save_drawing(db: Session, plan_id: int, payload: DrawingUpdate) -> FloorPlan:
    plan = _get_plan(db, plan_id)
    plan.elements = payload.elements
    if payload.width is not None:
        plan.width = payload.width
    if payload.height is not None:
        plan.height = payload.height
    db.flush()
    return plan


def upload_background(db: Session, plan_id: int, upload: UploadFile) -> BackgroundOut:
    plan = _get_plan(db, plan_id)
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED_IMAGE_SUFFIXES:
        raise ConflictError(f"不支持的图片格式：{suffix or '未知'}")
    content = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        raise ConflictError("底图不能超过 10 MB")
    if not content:
        raise ConflictError("图片内容为空")

    BACKGROUND_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"plan_{plan_id}_{uuid.uuid4().hex[:12]}{suffix}"
    (BACKGROUND_DIR / filename).write_bytes(content)

    old = plan.background_path
    plan.background_path = filename
    db.flush()
    if old and old != filename:
        _remove_image(old)
    return BackgroundOut(path=filename, url=f"/floorplans/{filename}")


def _remove_image(filename: str) -> None:
    """只允许删除本模块生成的文件名，避免误删其它资源。"""
    if not filename.startswith("plan_") or "/" in filename or "\\" in filename:
        return
    target = BACKGROUND_DIR / filename
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass
