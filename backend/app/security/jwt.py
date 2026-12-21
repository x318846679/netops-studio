"""JWT 签发与解析。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.core.config import settings
from app.core.errors import UnauthorizedError


def create_access_token(subject: str | int, extra: dict[str, Any] | None = None) -> tuple[str, int]:
    expire_minutes = settings.security.token_expire_minutes
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(subject),
        "iat": now,
        "exp": now + timedelta(minutes=expire_minutes),
        "type": "access",
    }
    if extra:
        payload.update(extra)
    token = jwt.encode(payload, settings.security.effective_secret_key, algorithm=settings.security.algorithm)
    return token, expire_minutes * 60


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token,
            settings.security.effective_secret_key,
            algorithms=[settings.security.algorithm],
        )
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("登录已过期或凭证无效") from exc
    if payload.get("type") != "access" or not payload.get("sub"):
        raise UnauthorizedError("凭证格式无效")
    return payload
