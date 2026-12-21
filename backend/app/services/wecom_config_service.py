"""企微智能表格集成配置：单例存储，密钥加密，接口脱敏。"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError
from app.models.tickets import WecomIntegrationSetting
from app.schemas.tickets import WecomConfigOut, WecomConfigUpdate
from app.security import credential_vault

_FIELD_NAMES = (
    "text_field", "urgency_field", "status_field", "start_field", "end_field",
    "assignee_field", "minutes_field", "merge_group_field", "related_field",
)


@dataclass
class EffectiveWecomConfig:
    enabled: bool
    sheet_webhook: str
    corp_id: str
    corp_secret: str
    doc_id: str
    sheet_id: str
    text_field: str
    urgency_field: str
    status_field: str
    start_field: str
    end_field: str
    assignee_field: str
    minutes_field: str
    merge_group_field: str
    related_field: str
    timeout_seconds: int
    auto_sync_enabled: bool = True
    auto_sync_interval_minutes: int = 10
    last_auto_sync_at: str | None = None
    last_auto_sync_message: str | None = None

    @property
    def effective_webhook(self) -> str:
        return self.sheet_webhook

    @property
    def effective_corp_id(self) -> str:
        return self.corp_id

    @property
    def effective_corp_secret(self) -> str:
        return self.corp_secret

    @property
    def effective_doc_id(self) -> str:
        return self.doc_id

    @property
    def effective_sheet_id(self) -> str:
        return self.sheet_id


def get_config(db: Session) -> WecomIntegrationSetting | None:
    return db.get(WecomIntegrationSetting, 1)


def _decrypt(ciphertext: str | None, nonce: str | None, key_source: str | None, default: str) -> str:
    if ciphertext is None:
        return default
    if ciphertext == "":
        return ""
    try:
        return credential_vault.decrypt_secret(ciphertext, nonce or "", key_source or "")
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(f"企微配置密钥解密失败：{exc}") from exc


def effective_config(db: Session) -> EffectiveWecomConfig:
    base = settings.wecom
    row = get_config(db)
    if row is None:
        return EffectiveWecomConfig(
            enabled=base.enabled,
            sheet_webhook=base.effective_webhook,
            corp_id=base.effective_corp_id,
            corp_secret=base.effective_corp_secret,
            doc_id=base.effective_doc_id,
            sheet_id=base.effective_sheet_id,
            text_field=base.text_field,
            urgency_field=base.urgency_field,
            status_field=base.status_field,
            start_field=base.start_field,
            end_field=base.end_field,
            assignee_field=base.assignee_field,
            minutes_field=base.minutes_field,
            merge_group_field=base.merge_group_field,
            related_field=base.related_field,
            timeout_seconds=base.timeout_seconds,
            auto_sync_enabled=base.auto_sync_enabled,
            auto_sync_interval_minutes=base.auto_sync_interval_minutes,
        )
    values = {
        name: (getattr(row, name) or getattr(base, name))
        for name in _FIELD_NAMES
    }
    return EffectiveWecomConfig(
        enabled=row.enabled,
        sheet_webhook=_decrypt(
            row.sheet_webhook_ciphertext, row.sheet_webhook_nonce,
            row.sheet_webhook_key_source, base.effective_webhook,
        ),
        corp_id=row.corp_id or base.effective_corp_id,
        corp_secret=_decrypt(
            row.corp_secret_ciphertext, row.corp_secret_nonce,
            row.corp_secret_key_source, base.effective_corp_secret,
        ),
        doc_id=row.doc_id or base.effective_doc_id,
        sheet_id=row.sheet_id or base.effective_sheet_id,
        timeout_seconds=row.timeout_seconds or base.timeout_seconds,
        auto_sync_enabled=bool(row.auto_sync_enabled),
        auto_sync_interval_minutes=row.auto_sync_interval_minutes or base.auto_sync_interval_minutes,
        last_auto_sync_at=row.last_auto_sync_at,
        last_auto_sync_message=row.last_auto_sync_message,
        **values,
    )


def get_config_out(db: Session) -> WecomConfigOut:
    cfg = effective_config(db)
    row = get_config(db)
    return WecomConfigOut(
        enabled=cfg.enabled,
        has_sheet_webhook=bool(cfg.sheet_webhook),
        has_corp_secret=bool(cfg.corp_secret),
        configured=bool(cfg.sheet_webhook and cfg.corp_id and cfg.corp_secret and cfg.doc_id and cfg.sheet_id),
        corp_id=cfg.corp_id or None,
        doc_id=cfg.doc_id or None,
        sheet_id=cfg.sheet_id or None,
        text_field=cfg.text_field,
        urgency_field=cfg.urgency_field,
        status_field=cfg.status_field,
        start_field=cfg.start_field,
        end_field=cfg.end_field,
        assignee_field=cfg.assignee_field,
        minutes_field=cfg.minutes_field,
        merge_group_field=cfg.merge_group_field,
        related_field=cfg.related_field,
        timeout_seconds=cfg.timeout_seconds,
        auto_sync_enabled=cfg.auto_sync_enabled,
        auto_sync_interval_minutes=cfg.auto_sync_interval_minutes,
        last_auto_sync_at=cfg.last_auto_sync_at,
        last_auto_sync_message=cfg.last_auto_sync_message,
    )


def _validate_webhook(value: str) -> str:
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "qyapi.weixin.qq.com"
        or not parsed.path.startswith("/cgi-bin/wedoc/smartsheet/webhook")
    ):
        raise ConflictError("Webhook 必须是企业微信智能表格的 HTTPS 地址")
    return value.strip()


def _encrypt(value: str) -> tuple[str, str, str]:
    try:
        return credential_vault.encrypt_secret(value)
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(f"企微配置加密失败：{exc}") from exc


def upsert_config(db: Session, payload: WecomConfigUpdate) -> WecomConfigOut:
    row = get_config(db)
    if row is None:
        base = settings.wecom
        row = WecomIntegrationSetting(
            id=1,
            enabled=base.enabled,
            text_field=base.text_field,
            urgency_field=base.urgency_field,
            status_field=base.status_field,
            start_field=base.start_field,
            end_field=base.end_field,
            assignee_field=base.assignee_field,
            minutes_field=base.minutes_field,
            merge_group_field=base.merge_group_field,
            related_field=base.related_field,
            timeout_seconds=base.timeout_seconds,
            auto_sync_enabled=base.auto_sync_enabled,
            auto_sync_interval_minutes=base.auto_sync_interval_minutes,
        )
        db.add(row)
        db.flush()

    data = payload.model_dump(exclude_unset=True)
    if "enabled" in data and data["enabled"] is not None:
        row.enabled = bool(data["enabled"])
    for name in _FIELD_NAMES + ("timeout_seconds", "auto_sync_enabled", "auto_sync_interval_minutes"):
        if name in data and data[name] is not None:
            setattr(row, name, data[name])
    for name in ("corp_id", "doc_id", "sheet_id"):
        if name in data:
            setattr(row, name, (data[name] or "").strip() or None)

    if data.get("clear_sheet_webhook"):
        row.sheet_webhook_ciphertext = ""
        row.sheet_webhook_nonce = ""
        row.sheet_webhook_key_source = ""
    elif data.get("sheet_webhook"):
        ciphertext, nonce, key_source = _encrypt(_validate_webhook(data["sheet_webhook"]))
        row.sheet_webhook_ciphertext = ciphertext
        row.sheet_webhook_nonce = nonce
        row.sheet_webhook_key_source = key_source

    if data.get("clear_corp_secret"):
        row.corp_secret_ciphertext = ""
        row.corp_secret_nonce = ""
        row.corp_secret_key_source = ""
    elif data.get("corp_secret"):
        ciphertext, nonce, key_source = _encrypt(data["corp_secret"])
        row.corp_secret_ciphertext = ciphertext
        row.corp_secret_nonce = nonce
        row.corp_secret_key_source = key_source

    db.commit()
    return get_config_out(db)


__all__ = ["effective_config", "get_config_out", "upsert_config"]
