"""工单同步到企业微信智能表格：Webhook 出站推送，按 record_id 增量更新。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ConflictError
from app.core.logging import logger
from app.models.auth import User
from app.models.tickets import ItTicket, TicketWecomSync
from app.schemas.tickets import TicketWecomImportOut, TicketWecomPullOut, TicketWecomSyncOut
from app.services.wecom_config_service import EffectiveWecomConfig, effective_config

STATUS_LABELS = {
    "pending": "待派单",
    "assigned": "已派单",
    "in_progress": "处理中",
    "suspended": "已挂起",
    "done": "已完成",
    "cancelled": "已取消",
}
URGENCY_LABELS = {"low": "低", "medium": "中", "high": "高", "critical": "紧急"}
SCHEMA = {
    "f04Gwj": {"title": "文本", "type": "text"},
    "ftk5Tx": {
        "title": "紧急程度", "type": "single_select",
        "enum": ["低", "中", "高", "紧急"],
    },
    "ftQMc5": {
        "title": "状态", "type": "single_select",
        "enum": ["已挂起", "已派单"],
    },
    "ffFwIh": {"title": "计划起始时间", "type": "date_time"},
    "fWAhNr": {"title": "计划结束时间", "type": "date_time"},
    "fn8TJd": {"title": "执行人", "type": "text"},
    "fO2vNx": {"title": "预估时间（分钟）", "type": "text"},
    "fsMsqP": {"title": "并行组", "type": "text"},
    "fWKsGz": {"title": "并行工单", "type": "text"},
}
BATCH_SIZE = 50
REVERSE_STATUS = {label: value for value, label in STATUS_LABELS.items()}
REVERSE_URGENCY = {label: value for value, label in URGENCY_LABELS.items()}
_TOKEN_CACHE: dict[str, object] = {"token": "", "expires_at": 0.0}
_TOKEN_LOCK = threading.Lock()


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch_ms(value: datetime) -> str:
    normalized = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return str(int(normalized.timestamp() * 1000))


def _assigned_name(db: Session, ticket: ItTicket) -> str | None:
    if not ticket.assigned_to_id:
        return None
    user = db.get(User, ticket.assigned_to_id)
    if user is None:
        return None
    return user.display_name or user.username


def _related_codes(db: Session, ticket: ItTicket) -> str:
    raw = ticket.related_ticket_ids or "[]"
    try:
        ids = [int(item) for item in json.loads(raw)]
    except (TypeError, ValueError):
        return ""
    if not ids:
        return ""
    codes = db.scalars(select(ItTicket.code).where(ItTicket.id.in_(ids))).all()
    return "、".join(str(code) for code in codes)


def _schema_for(cfg: EffectiveWecomConfig) -> dict[str, dict[str, object]]:
    """按页面配置的字段 ID 生成企微表格 schema。"""
    return {
        cfg.text_field: {"title": "文本", "type": "text"},
        cfg.urgency_field: {
            "title": "紧急程度", "type": "single_select",
            "enum": ["低", "中", "高", "紧急"],
        },
        cfg.status_field: {
            "title": "状态", "type": "single_select",
            "enum": ["已挂起", "已派单"],
        },
        cfg.start_field: {"title": "计划起始时间", "type": "date_time"},
        cfg.end_field: {"title": "计划结束时间", "type": "date_time"},
        cfg.assignee_field: {"title": "执行人", "type": "text"},
        cfg.minutes_field: {"title": "预估时间（分钟）", "type": "text"},
        cfg.merge_group_field: {"title": "并行组", "type": "text"},
        cfg.related_field: {"title": "并行工单", "type": "text"},
    }


def _values_for(
    db: Session, ticket: ItTicket, cfg: EffectiveWecomConfig | None = None,
) -> dict[str, object]:
    cfg = cfg or effective_config(db)
    status = STATUS_LABELS.get(ticket.status, ticket.status)
    urgency = URGENCY_LABELS.get(ticket.urgency, ticket.urgency)
    lines = [
        f"{ticket.code}｜{ticket.title}",
        f"报障人：{ticket.requester or '-'}",
        f"描述：{ticket.description or '-'}",
    ]
    return {
        cfg.text_field: "\n".join(lines),
        cfg.urgency_field: [{"text": urgency}],
        cfg.status_field: [{"text": status}],
        cfg.start_field: _epoch_ms(ticket.start_at),
        cfg.end_field: _epoch_ms(ticket.end_at),
        cfg.assignee_field: _assigned_name(db, ticket) or "待派单",
        cfg.minutes_field: str(ticket.estimated_minutes),
        cfg.merge_group_field: ticket.merge_group or "",
        cfg.related_field: _related_codes(db, ticket),
    }


def _content_hash(values: dict[str, object]) -> str:
    raw = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _post(payload: dict[str, object], cfg: EffectiveWecomConfig) -> dict[str, object]:
    webhook = cfg.effective_webhook
    if not webhook:
        raise ConflictError("未配置企业微信智能表格 Webhook")
    try:
        response = httpx.post(webhook, json=payload, timeout=cfg.timeout_seconds)
    except httpx.HTTPError as exc:
        raise ConflictError(f"企业微信表格请求失败：{exc.__class__.__name__}") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise ConflictError("企业微信表格返回内容不是 JSON") from exc
    if response.status_code != 200 or data.get("errcode") not in (0, None):
        raise ConflictError(f"企业微信表格返回错误：{data.get('errmsg') or response.status_code}")
    return data


def _mark_failed(sync: TicketWecomSync, message: str) -> None:
    sync.last_status = "failed"
    sync.last_message = message[:500]
    sync.last_synced_at = _now_text()


def sync_tickets(
    db: Session,
    *,
    ticket_ids: list[int] | None = None,
    include_cancelled: bool = False,
) -> TicketWecomSyncOut:
    cfg = effective_config(db)
    if not cfg.enabled:
        raise ConflictError("企业微信表格同步已禁用")
    if not cfg.effective_webhook:
        raise ConflictError("未配置企业微信智能表格 Webhook")
    schema = _schema_for(cfg)

    query = select(ItTicket)
    if ticket_ids:
        query = query.where(ItTicket.id.in_(ticket_ids))
    elif not include_cancelled:
        query = query.where(ItTicket.status != "cancelled")
    tickets = list(db.scalars(query.order_by(ItTicket.id)))
    if not tickets:
        return TicketWecomSyncOut(
            total=0, synced_at=datetime.now(timezone.utc), message="没有需要同步的工单"
        )

    ids = [ticket.id for ticket in tickets]
    sync_rows = {
        row.ticket_id: row
        for row in db.scalars(select(TicketWecomSync).where(TicketWecomSync.ticket_id.in_(ids)))
    }
    adds: list[dict[str, object]] = []
    updates: list[dict[str, object]] = []
    skipped = 0
    for ticket in tickets:
        values = _values_for(db, ticket, cfg)
        digest = _content_hash(values)
        sync = sync_rows.get(ticket.id)
        if sync is None:
            sync = TicketWecomSync(ticket_id=ticket.id, last_status="pending")
            db.add(sync)
            sync_rows[ticket.id] = sync
        if sync.record_id and sync.synced_hash == digest:
            skipped += 1
            continue
        item = {"ticket": ticket, "sync": sync, "values": values, "hash": digest}
        if sync.record_id:
            updates.append(item)
        else:
            adds.append(item)

    added = updated = failed = 0
    failure_messages: list[str] = []
    for offset in range(0, len(adds), BATCH_SIZE):
        batch = adds[offset:offset + BATCH_SIZE]
        payload = {
            "schema": schema,
            "add_records": [{"values": item["values"]} for item in batch],
        }
        try:
            data = _post(payload, cfg)
            records = data.get("add_records") or []
            if not isinstance(records, list) or len(records) != len(batch):
                raise ConflictError("企业微信表格新增记录返回数量不一致")
            for item, record in zip(batch, records):
                if not isinstance(record, dict) or not record.get("record_id"):
                    reason = "企业微信表格未返回记录 ID"
                    _mark_failed(item["sync"], reason)
                    failure_messages.append(reason)
                    failed += 1
                    continue
                sync = item["sync"]
                sync.record_id = str(record["record_id"])
                sync.synced_hash = item["hash"]
                sync.last_status = "success"
                sync.last_message = None
                sync.last_synced_at = _now_text()
                added += 1
        except ConflictError as exc:
            failure_messages.append(str(exc))
            for item in batch:
                _mark_failed(item["sync"], str(exc))
                failed += 1

    for offset in range(0, len(updates), BATCH_SIZE):
        batch = updates[offset:offset + BATCH_SIZE]
        payload = {
            "schema": schema,
            "update_records": [
                {"record_id": item["sync"].record_id, "values": item["values"]}
                for item in batch
            ],
        }
        try:
            data = _post(payload, cfg)
            records = data.get("update_records") or []
            if not isinstance(records, list) or len(records) != len(batch):
                raise ConflictError("企业微信表格更新记录返回数量不一致")
            for item in batch:
                sync = item["sync"]
                sync.synced_hash = item["hash"]
                sync.last_status = "success"
                sync.last_message = None
                sync.last_synced_at = _now_text()
                updated += 1
        except ConflictError as exc:
            failure_messages.append(str(exc))
            for item in batch:
                _mark_failed(item["sync"], str(exc))
                failed += 1

    db.commit()
    message = (
        f"同步完成：新增 {added} 条，更新 {updated} 条，跳过 {skipped} 条，失败 {failed} 条"
    )
    if failure_messages:
        message += f"；首个错误：{failure_messages[0][:120]}"
    if failed:
        logger.warning("工单企微表格同步存在失败：%s", message)
    return TicketWecomSyncOut(
        total=len(tickets),
        added=added,
        updated=updated,
        skipped=skipped,
        failed=failed,
        synced_at=datetime.now(timezone.utc),
        message=message,
    )


def _require_read_config(cfg: EffectiveWecomConfig) -> tuple[str, str, str, str]:
    pairs = (
        ("corp_id", cfg.effective_corp_id),
        ("corp_secret", cfg.effective_corp_secret),
        ("doc_id", cfg.effective_doc_id),
        ("sheet_id", cfg.effective_sheet_id),
    )
    missing = [name for name, value in pairs if not value]
    if missing:
        raise ConflictError(
            "未配置企业微信表格读取参数：" + "、".join(missing) + "；Webhook key 只能写入，不能读取"
        )
    return tuple(value for _, value in pairs)  # type: ignore[return-value]


def _credential_key(cfg: EffectiveWecomConfig) -> str:
    raw = "\x1f".join((
        cfg.effective_corp_id, cfg.effective_corp_secret,
        cfg.effective_doc_id, cfg.effective_sheet_id,
    ))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _get_access_token(cfg: EffectiveWecomConfig) -> str:
    now = time.time()
    cache_key = _credential_key(cfg)
    with _TOKEN_LOCK:
        cached = str(_TOKEN_CACHE.get("token") or "")
        expires_at = float(_TOKEN_CACHE.get("expires_at") or 0)
        if (
            cached and _TOKEN_CACHE.get("credential_key") == cache_key
            and expires_at - 60 > now
        ):
            return cached
    corp_id, corp_secret, _doc_id, _sheet_id = _require_read_config(cfg)
    try:
        response = httpx.get(
            "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
            params={"corpid": corp_id, "corpsecret": corp_secret},
            timeout=cfg.timeout_seconds,
        )
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ConflictError(f"获取企业微信 access_token 失败：{exc.__class__.__name__}") from exc
    if data.get("errcode") not in (0, None) or not data.get("access_token"):
        raise ConflictError(f"获取企业微信 access_token 失败：{data.get('errmsg') or '未知错误'}")
    token = str(data["access_token"])
    expires_in = int(data.get("expires_in") or 7200)
    with _TOKEN_LOCK:
        _TOKEN_CACHE["token"] = token
        _TOKEN_CACHE["expires_at"] = now + expires_in
        _TOKEN_CACHE["credential_key"] = cache_key
    return token


def _get_records(access_token: str, cfg: EffectiveWecomConfig) -> list[dict[str, object]]:
    _corp_id, _corp_secret, doc_id, sheet_id = _require_read_config(cfg)
    records: list[dict[str, object]] = []
    offset = 0
    for _page in range(20):
        payload = {
            "docid": doc_id,
            "sheet_id": sheet_id,
            "key_type": "CELL_VALUE_KEY_TYPE_FIELD_ID",
            "field_ids": [
                cfg.text_field, cfg.urgency_field, cfg.status_field,
                cfg.start_field, cfg.end_field, cfg.assignee_field,
                cfg.minutes_field, cfg.merge_group_field, cfg.related_field,
            ],
            "offset": offset,
            "limit": 1000,
        }
        try:
            response = httpx.post(
                "https://qyapi.weixin.qq.com/cgi-bin/wedoc/smartsheet/get_records",
                params={"access_token": access_token},
                json=payload,
                timeout=cfg.timeout_seconds,
            )
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ConflictError(f"读取企业微信表格失败：{exc.__class__.__name__}") from exc
        if data.get("errcode") not in (0, None):
            raise ConflictError(f"读取企业微信表格失败：{data.get('errmsg') or '未知错误'}")
        batch = data.get("records") or []
        if not isinstance(batch, list):
            raise ConflictError("企业微信表格记录格式无效")
        records.extend(batch)
        if not data.get("has_more"):
            break
        offset = int(data.get("next") or offset + len(batch))
    return records


def _cell_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            str(part.get("text") or "")
            for part in value
            if isinstance(part, dict)
        )
    return ""


def _cell_option(value: object) -> str:
    if isinstance(value, list):
        for part in value:
            if isinstance(part, dict) and part.get("text"):
                return str(part["text"])
    return ""


def _cell_number(value: object) -> int | None:
    try:
        return int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _parse_text_blob(text: str) -> dict[str, object]:
    lines = text.splitlines()
    result: dict[str, object] = {}
    if lines:
        match = re.match(r"^(TK-\d+)\s*｜\s*(.*)$", lines[0])
        if match:
            result["code"] = match.group(1)
            result["title"] = match.group(2).strip()
    for index, line in enumerate(lines[1:], start=1):
        if line.startswith("状态："):
            result["status"] = line.split("：", 1)[1].strip()
        elif line.startswith("紧急度："):
            result["urgency"] = line.split("：", 1)[1].strip()
        elif line.startswith("报障人："):
            result["requester"] = line.split("：", 1)[1].strip() or None
        elif line.startswith("预计工时："):
            number = _cell_number(re.sub(r"[^0-9.]", "", line.split("：", 1)[1]))
            if number is not None:
                result["estimated_minutes"] = number
        elif line.startswith("描述："):
            result["description"] = "\n".join(
                [line.split("：", 1)[1], *lines[index + 1:]]
            ).strip() or None
            break
    return result


def _parse_related_codes(db: Session, text: str) -> list[int]:
    found = re.findall(r"TK-\d+", text or "")
    if not found:
        return []
    rows = db.scalars(select(ItTicket.id).where(ItTicket.code.in_(found))).all()
    return [int(item) for item in rows]


def pull_tickets(db: Session, *, codes: list[str] | None = None) -> TicketWecomPullOut:
    cfg = effective_config(db)
    if not cfg.enabled:
        raise ConflictError("企业微信表格同步已禁用")
    token = _get_access_token(cfg)
    records = _get_records(token, cfg)
    query = select(ItTicket)
    if codes:
        query = query.where(ItTicket.code.in_(codes))
    tickets = {ticket.code: ticket for ticket in db.scalars(query)}
    sync_rows = {
        row.ticket_id: row
        for row in db.scalars(select(TicketWecomSync))
    }

    applied = conflicts = skipped = failed = 0
    for record in records:
        record_id = str(record.get("record_id") or "")
        values = record.get("values") or {}
        if not isinstance(values, dict):
            failed += 1
            continue
        parsed = _parse_text_blob(_cell_text(values.get(cfg.text_field)))
        code = str(parsed.get("code") or "")
        ticket = tickets.get(code)
        if ticket is None:
            skipped += 1
            continue
        sync = sync_rows.get(ticket.id)
        current_hash = _content_hash(_values_for(db, ticket, cfg))
        if sync and sync.synced_hash and current_hash != sync.synced_hash:
            conflicts += 1
            continue

        changed: list[str] = []
        title = str(parsed.get("title") or "").strip()
        if title and title != ticket.title:
            ticket.title = title[:200]
            changed.append("title")
        description = parsed.get("description")
        if isinstance(description, str) and description != (ticket.description or ""):
            ticket.description = description[:4000]
            changed.append("description")
        urgency = REVERSE_URGENCY.get(_cell_option(values.get(cfg.urgency_field))) or REVERSE_URGENCY.get(
            str(parsed.get("urgency") or "")
        )
        if urgency and urgency != ticket.urgency:
            ticket.urgency = urgency
            changed.append("urgency")
        status = REVERSE_STATUS.get(_cell_option(values.get(cfg.status_field))) or REVERSE_STATUS.get(
            str(parsed.get("status") or "")
        )
        if status and status != ticket.status:
            ticket.status = status
            changed.append("status")
        minutes = _cell_number(_cell_text(values.get(cfg.minutes_field))) or parsed.get("estimated_minutes")
        if isinstance(minutes, int) and minutes > 0 and minutes != ticket.estimated_minutes:
            ticket.estimated_minutes = minutes
            changed.append("estimated_minutes")
        start_ms = _cell_number(values.get(cfg.start_field))
        end_ms = _cell_number(values.get(cfg.end_field))
        if start_ms and start_ms > 0:
            new_start = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).replace(tzinfo=None)
            duration = ticket.end_at - ticket.start_at
            new_end = (
                datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc).replace(tzinfo=None)
                if end_ms and end_ms > 0
                else new_start + duration
            )
            if new_end <= new_start:
                new_end = new_start + duration
            if new_start != ticket.start_at:
                ticket.start_at = new_start
                changed.append("start_at")
            if new_end != ticket.end_at:
                ticket.end_at = new_end
                changed.append("end_at")
        merge_group = _cell_text(values.get(cfg.merge_group_field)).strip()
        if merge_group != (ticket.merge_group or ""):
            ticket.merge_group = merge_group[:32] or None
            changed.append("merge_group")
        related_ids = _parse_related_codes(db, _cell_text(values.get(cfg.related_field)))
        try:
            current_related = [int(item) for item in json.loads(ticket.related_ticket_ids or "[]")]
        except (TypeError, ValueError):
            current_related = []
        if related_ids != current_related:
            ticket.related_ticket_ids = json.dumps(related_ids)
            changed.append("related_ticket_ids")

        if sync is None:
            sync = TicketWecomSync(ticket_id=ticket.id, last_status="pending")
            db.add(sync)
            sync_rows[ticket.id] = sync
        if record_id:
            sync.record_id = record_id
        sync.synced_hash = _content_hash(_values_for(db, ticket, cfg))
        sync.last_status = "success"
        sync.last_synced_at = _now_text()
        sync.last_message = (
            "反向同步更新：" + "、".join(changed) if changed else "反向同步无变化"
        )
        if changed:
            applied += 1
        else:
            skipped += 1

    db.commit()
    message = (
        f"拉取完成：更新 {applied} 条，跳过 {skipped} 条，"
        f"本地有未推送改动 {conflicts} 条，无法解析 {failed} 条"
    )
    return TicketWecomPullOut(
        total=len(records),
        applied=applied,
        conflicts=conflicts,
        skipped=skipped,
        failed=failed,
        synced_at=datetime.now(timezone.utc),
        message=message,
    )


MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

_IMPORT_STATUS_ALIASES = {
    **{value: key for key, value in STATUS_LABELS.items()},
    **{key: key for key in STATUS_LABELS},
    "待处理": "pending", "未派单": "pending", "待分派": "pending",
    "已分配": "assigned", "派单中": "assigned", "已指派": "assigned",
    "进行中": "in_progress", "正在处理": "in_progress", "inprogress": "in_progress",
    "processing": "in_progress", "处理": "in_progress",
    "挂起": "suspended", "暂停": "suspended", "已暂停": "suspended",
    "完成": "done", "已完成": "done", "已解决": "done", "解决": "done",
    "completed": "done", "close": "done", "closed": "done", "已关闭": "done",
    "取消": "cancelled", "canceled": "cancelled", "关闭": "cancelled",
}


def _decode_import_upload(raw: bytes, filename: str) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ConflictError(f"文件 {filename} 编码无法识别，请另存为 UTF-8 或 GBK 的 CSV")


def _csv_delimiter(text: str) -> str:
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def _parse_csv_import(raw: bytes, filename: str) -> list[dict[str, object]]:
    text = _decode_import_upload(raw, filename)
    delimiter = _csv_delimiter(text)
    rows: list[dict[str, object]] = []
    for line_no, cells in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter), start=1):
        rows.append({
            "line": line_no,
            "cells": [str(cell or "").strip() for cell in cells],
        })
    return rows


def _xlsx_column_index(reference: str) -> int:
    match = re.match(r"^([A-Z]+)", reference or "")
    if not match:
        return 0
    index = 0
    for char in match.group(1):
        index = index * 26 + (ord(char) - ord("A") + 1)
    return max(index - 1, 0)


def _xlsx_text(element: ElementTree.Element | None) -> str:
    if element is None:
        return ""
    return "".join(node.text or "" for node in element.iter(f"{_XLSX_NS}t"))


def _parse_xlsx_import(raw: bytes, filename: str) -> list[dict[str, object]]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            shared: list[str] = []
            shared_name = "xl/sharedStrings.xml"
            if shared_name in archive.namelist():
                root = ElementTree.fromstring(archive.read(shared_name))
                shared = [
                    _xlsx_text(node)
                    for node in root.findall(f"{_XLSX_NS}si")
                ]
            sheet_names = sorted(
                name for name in archive.namelist()
                if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
            )
            if not sheet_names:
                raise ConflictError("Excel 中没有工作表")
            root = ElementTree.fromstring(archive.read(sheet_names[0]))
            rows: list[dict[str, object]] = []
            for row_node in root.iter(f"{_XLSX_NS}row"):
                line_no = int(row_node.attrib.get("r") or (len(rows) + 1))
                cell_map: dict[int, str] = {}
                for cell in row_node.findall(f"{_XLSX_NS}c"):
                    index = _xlsx_column_index(cell.attrib.get("r", ""))
                    cell_type = cell.attrib.get("t")
                    if cell_type == "s":
                        value_node = cell.find(f"{_XLSX_NS}v")
                        try:
                            value = shared[int(value_node.text or "0")]
                        except (ValueError, IndexError):
                            value = ""
                    elif cell_type == "inlineStr":
                        value = _xlsx_text(cell.find(f"{_XLSX_NS}is"))
                    else:
                        value_node = cell.find(f"{_XLSX_NS}v")
                        value = value_node.text if value_node is not None else ""
                    cell_map[index] = str(value or "").strip()
                cells = [cell_map.get(index, "") for index in range(max(cell_map) + 1)] if cell_map else []
                rows.append({"line": line_no, "cells": cells})
            return rows
    except (zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise ConflictError(f"文件 {filename} 不是有效的 xlsx：{exc.__class__.__name__}") from exc


def _normalize_header(value: str) -> str:
    normalized = (value or "").replace("\ufeff", "").strip().lower()
    return re.sub(r"[\s_\-（）()【】\[\]:：|｜/]+", "", normalized)


def _column_matches(cells: list[str], *, code: bool, cfg: EffectiveWecomConfig) -> int | None:
    for index, raw in enumerate(cells):
        header = _normalize_header(raw)
        if not header:
            continue
        if code:
            if header == cfg.text_field.lower() or header == "f04gwj":
                return index
            if "工单编号" in header or header == "文本" or header.startswith("文本") or header.endswith("标题"):
                return index
        else:
            if header == cfg.status_field.lower() or header == "fqmc5":
                return index
            if "状态" in header or header == "status":
                return index
    return None


def _normalize_import_status(raw: object) -> str | None:
    value = str(raw or "").strip()
    if not value:
        return None
    if value.startswith("[") or value.startswith("{"):
        try:
            value = _cell_text(json.loads(value)) or value
        except (TypeError, ValueError):
            pass
    normalized = re.sub(r"\s+", "", value).lower()
    if normalized in _IMPORT_STATUS_ALIASES:
        return _IMPORT_STATUS_ALIASES[normalized]
    for alias, status in _IMPORT_STATUS_ALIASES.items():
        if alias in normalized:
            return status
    return None


def _resolve_import_columns(
    rows: list[dict[str, object]], cfg: EffectiveWecomConfig,
) -> tuple[int | None, int | None, int]:
    for offset, row in enumerate(rows[:10]):
        cells = list(row["cells"])  # type: ignore[arg-type]
        code_index = _column_matches(cells, code=True, cfg=cfg)
        status_index = _column_matches(cells, code=False, cfg=cfg)
        if code_index is not None and status_index is not None:
            return code_index, status_index, offset

    code_scores: dict[int, int] = {}
    status_scores: dict[int, int] = {}
    for row in rows:
        for index, cell in enumerate(row["cells"]):  # type: ignore[union-attr]
            text = str(cell or "")
            if re.search(r"TK-\d+", text):
                code_scores[index] = code_scores.get(index, 0) + 1
            if _normalize_import_status(text):
                status_scores[index] = status_scores.get(index, 0) + 1
    code_index = max(code_scores, key=code_scores.get) if code_scores else None
    status_index = max(status_scores, key=status_scores.get) if status_scores else None
    return code_index, status_index, -1


def import_statuses(
    db: Session, *, raw: bytes, filename: str,
) -> TicketWecomImportOut:
    """从企微导出的 CSV/XLSX 中按工单编号导入状态。"""
    if not raw:
        raise ConflictError("导入文件为空")
    if len(raw) > MAX_IMPORT_BYTES:
        raise ConflictError("导入文件超过 10MB 限制")
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".xlsx" or (suffix not in {".csv", ".txt"} and raw[:2] == b"PK"):
        rows = _parse_xlsx_import(raw, filename)
    else:
        rows = _parse_csv_import(raw, filename)
    if len(rows) > MAX_IMPORT_ROWS:
        raise ConflictError(f"导入数据超过 {MAX_IMPORT_ROWS} 行限制")

    cfg = effective_config(db)
    code_index, status_index, header_offset = _resolve_import_columns(rows, cfg)
    if code_index is None or status_index is None:
        raise ConflictError("无法识别工单编号列或状态列；请导出包含「文本/工单编号」与「状态」的表格")

    parsed: list[dict[str, object]] = []
    failed_errors: list[str] = []
    total = skipped = failed = 0
    for row in rows[header_offset + 1:]:
        cells = list(row["cells"])  # type: ignore[arg-type]
        if not any(str(cell or "").strip() for cell in cells):
            continue
        total += 1
        code_cell = cells[code_index] if code_index < len(cells) else ""
        match = re.search(r"TK-\d+", str(code_cell or ""))
        if match is None:
            match = re.search(r"TK-\d+", " ".join(str(cell or "") for cell in cells))
        if match is None:
            skipped += 1
            failed_errors.append(f"第 {row['line']} 行：未找到工单编号")
            continue
        code = match.group(0)
        status_cell = cells[status_index] if status_index < len(cells) else ""
        status = _normalize_import_status(status_cell)
        if status is None:
            failed += 1
            failed_errors.append(f"第 {row['line']} 行：状态「{str(status_cell or '').strip()[:30]}」无法识别")
            continue
        parsed.append({"line": row["line"], "code": code, "status": status})

    codes = list(dict.fromkeys(str(item["code"]) for item in parsed))
    tickets: dict[str, ItTicket] = {}
    syncs: dict[int, TicketWecomSync] = {}
    if codes:
        found = list(db.scalars(select(ItTicket).where(ItTicket.code.in_(codes))))
        tickets = {ticket.code: ticket for ticket in found}
        ids = [ticket.id for ticket in found]
        if ids:
            syncs = {
                row.ticket_id: row
                for row in db.scalars(select(TicketWecomSync).where(TicketWecomSync.ticket_id.in_(ids)))
            }

    updated = unchanged = 0
    for item in parsed:
        code = str(item["code"])
        status = str(item["status"])
        line = item["line"]
        ticket = tickets.get(code)
        if ticket is None:
            skipped += 1
            failed_errors.append(f"第 {line} 行：未找到工单 {code}")
            continue
        if ticket.status == status:
            unchanged += 1
        else:
            ticket.status = status
            updated += 1
        sync = syncs.get(ticket.id)
        if sync is None:
            sync = TicketWecomSync(ticket_id=ticket.id, last_status="pending")
            db.add(sync)
            syncs[ticket.id] = sync
        sync.synced_hash = _content_hash(_values_for(db, ticket, cfg))
        sync.last_status = "success"
        sync.last_message = f"手动导入状态：{STATUS_LABELS.get(status, status)}"
        sync.last_synced_at = _now_text()
    db.commit()

    message = (
        f"导入完成：总数 {total}，更新 {updated} 条，未变化 {unchanged} 条，"
        f"跳过 {skipped} 条，失败 {failed} 条"
    )
    return TicketWecomImportOut(
        total=total,
        updated=updated,
        unchanged=unchanged,
        skipped=skipped,
        failed=failed,
        errors=failed_errors[:50],
        synced_at=datetime.now(timezone.utc),
        message=message,
    )


__all__ = ["import_statuses", "pull_tickets", "sync_tickets"]
