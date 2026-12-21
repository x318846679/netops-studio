"""审计日志服务：只追加，不修改。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.network import AuditLog


def log_action(
    db: Session,
    action: str,
    *,
    user_id: int | None = None,
    username: str | None = None,
    target_type: str | None = None,
    target_id: Any = None,
    before: Any = None,
    after: Any = None,
    client_ip: str | None = None,
    result: str = "success",
    commit: bool = True,
) -> AuditLog:
    def _dump(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, default=str)

    entry = AuditLog(
        user_id=user_id,
        username=username,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        before_value=_dump(before),
        after_value=_dump(after),
        client_ip=client_ip,
        result=result,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    db.add(entry)
    if commit:
        db.commit()
    return entry
