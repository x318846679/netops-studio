"""企微智能表格集成配置 API。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.tickets import WecomConfigOut, WecomConfigUpdate
from app.services import wecom_config_service

router = APIRouter(prefix="/wecom", tags=["企微集成"])


@router.get("/config", response_model=WecomConfigOut, summary="读取企微集成配置（脱敏）")
def get_config(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("system:admin")),
) -> WecomConfigOut:
    return wecom_config_service.get_config_out(db)


@router.put("/config", response_model=WecomConfigOut, summary="保存企微集成配置")
def update_config(
    payload: WecomConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("system:admin")),
) -> WecomConfigOut:
    result = wecom_config_service.upsert_config(db, payload)
    log_action(
        db, "system.wecom.config.update", user_id=user.id, username=user.username,
        target_type="wecom_integration", target_id=1,
        after={
            "enabled": result.enabled, "configured": result.configured,
            "has_sheet_webhook": result.has_sheet_webhook,
            "has_corp_secret": result.has_corp_secret,
            "doc_id": result.doc_id, "sheet_id": result.sheet_id,
        },
        commit=False,
    )
    db.commit()
    return result
