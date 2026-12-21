"""AI 助手 API：配置管理、模块建议与上下文问答。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.audit.service import log_action
from app.models.auth import User
from app.schemas.ai import (
    AiChatIn, AiChatOut, AiConfigOut, AiConfigUpdate, AiModule,
    AiSuggestionList,
)
from app.services import ai_service

router = APIRouter(prefix="/ai", tags=["AI 助手"])


@router.get("/config", response_model=AiConfigOut, summary="读取 AI 配置（脱敏）")
def get_ai_config(
    _user: User = Depends(require_permission("ai:read")),
) -> AiConfigOut:
    return ai_service.get_public_config()


@router.put("/config", response_model=AiConfigOut, summary="保存 AI 配置")
def update_ai_config(
    payload: AiConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ai:write")),
) -> AiConfigOut:
    result = ai_service.save_config(payload)
    log_action(
        db, "ai.config.update", user_id=user.id, username=user.username,
        target_type="ai", after=result.model_dump(mode="json"),
    )
    db.commit()
    return result


@router.get("/suggestions", response_model=AiSuggestionList, summary="模块推荐问题")
def get_suggestions(
    module: AiModule = "general",
    _user: User = Depends(require_permission("ai:read")),
) -> AiSuggestionList:
    return AiSuggestionList(items=ai_service.suggestions(module))


@router.post("/chat", response_model=AiChatOut, summary="AI 上下文问答")
def chat(
    payload: AiChatIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ai:read")),
) -> AiChatOut:
    result = ai_service.ask(
        db, user, payload.question, payload.module, payload.context_id, payload.allow_write
    )
    log_action(
        db, "ai.chat", user_id=user.id, username=user.username,
        target_type="ai",
        after={
            "module": result.module,
            "model": result.model,
            "question": payload.question[:200],
            "context_summary": result.context_summary,
            "allow_write": payload.allow_write,
            "operations": [item.model_dump() for item in result.operations],
        },
    )
    db.commit()
    return result
