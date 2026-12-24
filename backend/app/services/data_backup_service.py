"""数据备份：数据库快照 / 全量归档 + 站点共享目录副本 + 安全还原。

设计要点：
- 文件复制耗时操作不持有数据库写事务，避免 SQLite 写锁；
- 共享目录密码复用凭据保管库加密存储，接口不返回明文；
- 全量归档包含数据库一致性快照、凭据主密钥、配置与运行时数据文件；
- 设备配置备份只导出配置备份模块采集（source='ssh'）的设备全量配置，正文明文写入归档便于查看核对，不触发远程采集；
- 还原前先校验备份、保留当前现场快照，再覆盖运行库或追加配置版本。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import log_action
from app.core.config import PROJECT_ROOT, settings
from app.core.database import SessionLocal, engine, init_db
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import logger
from app.models.assets import Device, Site
from app.models.network import BackupRecord, CollectionTask, DeviceConfigBackup, SiteBackupConfig
from app.schemas.backups import (
    BackupRecordOut, BackupRunOut, RestoreOut, SiteBackupConfigOut, SiteBackupConfigUpdate,
)
from app.security import credential_vault
from app.services import backup_service, remote_service
from app.services.share_client import share_access, validate_share_path

_BACKUP_LOCK = threading.RLock()
_FILE_NAME_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff_-]+")
_VALID_SCOPES = {"database", "full", "device_config"}
_DEVICE_CONFIG_ROOT = "data/device_config_backups"
_FULL_ROOTS = ("data", "config", "resources/icons")
_EXCLUDED_PARTS = {"backups", "logs", "__pycache__"}
_EXCLUDED_NAMES = {"netops.db", "netops.db-wal", "netops.db-shm", "netops.pid"}


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _backup_dir() -> Path:
    path = settings.database.resolved_path.parent / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _foreign_key_details(con: sqlite3.Connection) -> list[str]:
    """列出外键不一致明细：哪张表的哪一行、指向哪张表、哪一列。

    PRAGMA foreign_key_check 返回 (table, rowid, parent, fkid)；
    这里补充外键定义与实际缺失值，让报错可直接定位、可自助修复。
    """
    details: list[str] = []
    for table, rowid, parent, fkid in con.execute("PRAGMA foreign_key_check"):
        column = ""
        missing = None
        try:
            for fk in con.execute(f'PRAGMA foreign_key_list("{table}")'):
                if int(fk[0]) != int(fkid):
                    continue
                column = str(fk[3])
                parent_column = str(fk[4])
                break
            if column:
                cursor = con.execute(
                    f'SELECT "{column}" FROM "{table}" WHERE rowid = ?', (rowid,)
                )
                row = cursor.fetchone()
                value = row[0] if row else None
                if value is not None:
                    exists = con.execute(
                        f'SELECT 1 FROM "{parent}" WHERE id = ?', (value,)
                    ).fetchone()
                    if exists is None:
                        missing = value
        except sqlite3.DatabaseError:
            missing = None
        label = f"{table}.{column or '未知列'} 行 {rowid}"
        if missing is not None:
            details.append(f"{label} 指向 {parent} 中不存在的 id={missing}")
        else:
            details.append(f"{label} 指向 {parent} 不一致")
    return details


def _validate_database(path: Path) -> None:
    """还原/备份前校验 SQLite 文件，避免把损坏文件送到共享目录或覆盖运行库。"""
    if not path.exists() or path.stat().st_size == 0:
        raise ConflictError(f"备份文件不存在或为空：{path.name}")
    con = sqlite3.connect(str(path), timeout=10)
    try:
        result = con.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise ConflictError(f"备份文件完整性校验失败：{result[0] if result else '未知错误'}")
        foreign_keys = list(con.execute("PRAGMA foreign_key_check"))
        if foreign_keys:
            details = _foreign_key_details(con)
            head = f"备份文件存在 {len(foreign_keys)} 处外键不一致"
            # 最多展示 5 条明细，其余折叠，避免错误信息过长
            shown = "；".join(details[:5])
            more = f"（另有 {len(details) - 5} 处）" if len(details) > 5 else ""
            raise ConflictError(
                f"{head}：{shown}{more}。"
                "可在「数据备份 → 数据完整性体检」中查看明细并一键修复"
            )
    except sqlite3.DatabaseError as exc:
        raise ConflictError(f"备份文件不是有效的 SQLite 数据库：{exc}") from exc
    finally:
        con.close()


def _create_snapshot(*, prefix: str = "netops", site_name: str | None = None) -> tuple[Path, str, int]:
    source = settings.database.resolved_path
    if not source.exists():
        raise ConflictError(f"数据库文件不存在：{source}")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_name = _FILE_NAME_RE.sub("_", site_name or "").strip("_")[:40]
    file_name = f"{prefix}_{safe_name + '_' if safe_name else ''}{stamp}.db"
    final_path = _backup_dir() / file_name
    temp_path = _backup_dir() / f".{file_name}.tmp"
    try:
        src = sqlite3.connect(str(source), timeout=30)
        dst = sqlite3.connect(str(temp_path), timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        _validate_database(temp_path)
        temp_path.replace(final_path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
    return final_path, _sha256(final_path), final_path.stat().st_size


def _validate_relative_path(rel: str) -> str:
    """校验归档内的相对路径，防止路径穿越或写入非数据目录。"""
    value = rel.replace("\\", "/")
    parts = [part for part in value.split("/") if part]
    if not value or value.startswith("/") or ".." in parts:
        raise ConflictError(f"备份归档包含非法路径：{rel}")
    if any(part in _EXCLUDED_PARTS for part in parts):
        raise ConflictError(f"备份归档包含不应恢复的路径：{rel}")
    if not (
        value.startswith("data/")
        or value == "config"
        or value.startswith("config/")
        or value == "resources/icons"
        or value.startswith("resources/icons/")
    ):
        raise ConflictError(f"备份归档包含非数据路径：{rel}")
    return value


def _full_payload_files() -> list[tuple[str, Path]]:
    """收集全量备份需要包含的运行时文件（不含数据库与日志/历史备份）。"""
    files: list[tuple[str, Path]] = []
    for root_rel in _FULL_ROOTS:
        root = PROJECT_ROOT / root_rel
        if not root.exists():
            continue
        for item in root.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(PROJECT_ROOT)
            if any(part in _EXCLUDED_PARTS for part in rel.parts):
                continue
            if root_rel == "data" and item.name in _EXCLUDED_NAMES:
                continue
            files.append((rel.as_posix(), item))
    return sorted(files, key=lambda pair: pair[0])


def _validate_full_archive(path: Path) -> dict[str, object]:
    if not path.exists() or path.stat().st_size == 0:
        raise ConflictError(f"全量备份文件不存在或为空：{path.name}")
    try:
        with zipfile.ZipFile(path) as archive:
            broken = archive.testzip()
            if broken:
                raise ConflictError(f"全量备份归档损坏：{broken}")
            names = set(archive.namelist())
            if "manifest.json" not in names:
                raise ConflictError("全量备份归档缺少 manifest.json")
            for name in names:
                if name != "manifest.json":
                    _validate_relative_path(name)
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict):
                raise ConflictError("全量备份归档清单格式无效")
            if manifest.get("scope") != "full":
                raise ConflictError("备份归档不是全量备份类型")
            entries = manifest.get("files")
            if not isinstance(entries, list):
                raise ConflictError("全量备份归档文件清单无效")
            if "data/netops.db" not in names:
                raise ConflictError("全量备份归档缺少数据库快照")
            listed: set[str] = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ConflictError("全量备份归档文件清单包含无效条目")
                rel = _validate_relative_path(str(entry.get("path", "")))
                if rel in listed:
                    raise ConflictError(f"全量备份归档文件清单重复：{rel}")
                listed.add(rel)
                if rel not in names:
                    raise ConflictError(f"全量备份归档缺少文件：{rel}")
                expected = str(entry.get("sha256", "")).lower()
                if not re.fullmatch(r"[0-9a-f]{64}", expected):
                    raise ConflictError(f"全量备份归档文件指纹无效：{rel}")
                if _sha256_bytes(archive.read(rel)) != expected:
                    raise ConflictError(f"全量备份归档文件校验失败：{rel}")
            if listed != {name for name in names if name != "manifest.json"}:
                raise ConflictError("全量备份归档文件与清单不一致")
            return manifest
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ConflictError(f"全量备份归档无法解析：{exc}") from exc


def _create_full_archive(
    *, prefix: str = "netops_full", site_name: str | None = None
) -> tuple[Path, str, int]:
    """把数据库一致性快照与运行时数据文件打包成全量归档。"""
    db_snapshot, db_sha, _db_size = _create_snapshot(prefix="netops_db", site_name=site_name)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_name = _FILE_NAME_RE.sub("_", site_name or "").strip("_")[:40]
    file_name = f"{prefix}_{safe_name + '_' if safe_name else ''}{stamp}.zip"
    final_path = _backup_dir() / file_name
    temp_path = _backup_dir() / f".{file_name}.tmp"
    try:
        entries: list[dict[str, str]] = [
            {"path": "data/netops.db", "sha256": db_sha},
        ]
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(db_snapshot, "data/netops.db")
            for rel, source in _full_payload_files():
                archive.write(source, rel)
                entries.append({"path": rel, "sha256": _sha256(source)})
            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "version": 1,
                        "scope": "full",
                        "created_at": _now_text(),
                        "files": entries,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        manifest = _validate_full_archive(temp_path)
        if manifest.get("scope") != "full":
            raise ConflictError("全量备份归档校验失败")
        temp_path.replace(final_path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        db_snapshot.unlink(missing_ok=True)
    return final_path, _sha256(final_path), final_path.stat().st_size


def _build_device_config_files(
    db: Session, site_id: int, site_name: str
) -> tuple[list[tuple[str, bytes]], list[dict[str, object]], int]:
    """读取配置备份模块采集（source='ssh'）的全量配置，生成可直接查看的明文文件。"""
    devices = list(db.scalars(
        select(Device).where(Device.site_id == site_id).order_by(Device.id)
    ))
    device_ids = [device.id for device in devices]
    device_by_id = {device.id: device for device in devices}
    backups: list[DeviceConfigBackup] = []
    if device_ids:
        backups = list(db.scalars(
            select(DeviceConfigBackup)
            .where(
                DeviceConfigBackup.device_id.in_(device_ids),
                DeviceConfigBackup.source == "ssh",
            )
            .order_by(DeviceConfigBackup.device_id, DeviceConfigBackup.version)
        ))
    files: list[tuple[str, bytes]] = []
    configs: list[dict[str, object]] = []
    for backup in backups:
        device = device_by_id.get(backup.device_id)
        content = backup.config_text.encode("utf-8")
        base_name = (device.name if device else "") or f"device_{backup.device_id}"
        safe_name = _FILE_NAME_RE.sub("_", base_name).strip("_")[:40] or f"device_{backup.device_id}"
        rel = f"{_DEVICE_CONFIG_ROOT}/{safe_name}_id{backup.device_id}_v{backup.version}.txt"
        files.append((rel, content))
        configs.append({
            "device_id": backup.device_id,
            "device_name": device.name if device else None,
            "management_ip": device.management_ip if device else None,
            "version": backup.version,
            "source": backup.source,
            "config_hash": backup.config_hash,
            "sha256": _sha256_bytes(content),
            "file": rel,
            "collected_at": backup.collected_at,
            "notes": backup.notes,
            "created_at": backup.created_at.isoformat() if backup.created_at else None,
            "updated_at": backup.updated_at.isoformat() if backup.updated_at else None,
        })
    if not configs:
        raise ConflictError(
            f"站点「{site_name}」没有配置备份模块采集的配置，请先在配置备份模块采集，或选择有设备的站点"
        )
    return files, configs, len(configs)


def _validate_device_config_archive(path: Path) -> dict[str, object]:
    if not path.exists() or path.stat().st_size == 0:
        raise ConflictError(f"设备配置备份文件不存在或为空：{path.name}")
    try:
        with zipfile.ZipFile(path) as archive:
            broken = archive.testzip()
            if broken:
                raise ConflictError(f"设备配置备份归档损坏：{broken}")
            names = set(archive.namelist())
            if "manifest.json" not in names:
                raise ConflictError("设备配置备份归档缺少 manifest.json")
            for name in names:
                if name != "manifest.json":
                    _validate_relative_path(name)
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict):
                raise ConflictError("设备配置备份清单格式无效")
            if manifest.get("scope") != "device_config":
                raise ConflictError("备份归档不是设备配置备份类型")
            if manifest.get("version") != 2:
                raise ConflictError("设备配置备份归档格式不受支持")
            entries = manifest.get("files")
            if not isinstance(entries, list) or not entries:
                raise ConflictError("设备配置备份归档文件清单无效")
            listed: set[str] = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ConflictError("设备配置备份归档文件清单包含无效条目")
                rel = _validate_relative_path(str(entry.get("path", "")))
                if rel in listed:
                    raise ConflictError(f"设备配置备份归档文件清单重复：{rel}")
                listed.add(rel)
                if rel not in names:
                    raise ConflictError(f"设备配置备份归档缺少文件：{rel}")
                expected = str(entry.get("sha256", "")).lower()
                if not re.fullmatch(r"[0-9a-f]{64}", expected):
                    raise ConflictError(f"设备配置备份文件指纹无效：{rel}")
                if _sha256_bytes(archive.read(rel)) != expected:
                    raise ConflictError(f"设备配置备份文件校验失败：{rel}")
            if listed != {name for name in names if name != "manifest.json"}:
                raise ConflictError("设备配置备份归档文件与清单不一致")
            configs = manifest.get("configs")
            if not isinstance(configs, list):
                raise ConflictError("设备配置备份配置清单无效")
            for config in configs:
                if not isinstance(config, dict):
                    raise ConflictError("设备配置备份配置清单包含无效条目")
                rel = _validate_relative_path(str(config.get("file", "")))
                if rel not in names:
                    raise ConflictError(f"设备配置备份缺少配置文件：{rel}")
                expected = str(config.get("sha256", "")).lower()
                if not re.fullmatch(r"[0-9a-f]{64}", expected) or _sha256_bytes(archive.read(rel)) != expected:
                    raise ConflictError(f"设备配置备份配置校验失败：{rel}")
                try:
                    text = archive.read(rel).decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ConflictError(f"设备配置备份文件不是 UTF-8 文本：{rel}") from exc
                if backup_service._config_hash(text) != str(config.get("config_hash", "")).lower():
                    raise ConflictError(f"设备配置备份内容指纹校验失败：{rel}")
            return manifest
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ConflictError(f"设备配置备份归档无法解析：{exc}") from exc


def _create_device_config_archive(
    *,
    files: list[tuple[str, bytes]],
    configs: list[dict[str, object]],
    site_id: int,
    site_name: str | None,
    prefix: str = "netops_device_config",
) -> tuple[Path, str, int]:
    """把采集到的设备全量配置按版本写成明文文件并打包为可校验的归档。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_name = _FILE_NAME_RE.sub("_", site_name or "").strip("_")[:40]
    file_name = f"{prefix}_{safe_name + '_' if safe_name else ''}{stamp}.zip"
    final_path = _backup_dir() / file_name
    temp_path = _backup_dir() / f".{file_name}.tmp"
    manifest = {
        "version": 2,
        "scope": "device_config",
        "created_at": _now_text(),
        "site_id": site_id,
        "site_name": site_name,
        "encryption": "none",
        "config_count": len(configs),
        "configs": configs,
        "files": [{"path": rel, "sha256": _sha256_bytes(content)} for rel, content in files],
    }
    try:
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel, content in files:
                archive.writestr(rel, content)
            archive.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
        _validate_device_config_archive(temp_path)
        temp_path.replace(final_path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
    return final_path, _sha256(final_path), final_path.stat().st_size


def _restore_device_config_archive(db: Session, path: Path) -> dict[str, int]:
    """校验明文配置并追加版本；只匹配现有设备，不创建设备也不覆盖数据库。"""
    manifest = _validate_device_config_archive(path)
    site_id = manifest.get("site_id")
    if not isinstance(site_id, int):
        raise ConflictError("设备配置备份缺少站点信息")
    configs = manifest.get("configs", [])
    devices = list(db.scalars(select(Device).where(Device.site_id == site_id)))
    by_ip = {device.management_ip.strip(): device for device in devices if device.management_ip}
    by_name = {device.name.strip(): device for device in devices if device.name}
    prepared: list[tuple[Device, str, str, str | None, str | None]] = []
    unmatched = 0
    with zipfile.ZipFile(path) as archive:
        for raw in configs:
            if not isinstance(raw, dict):
                raise ConflictError("设备配置备份配置清单包含无效条目")
            text = archive.read(str(raw["file"])).decode("utf-8")
            device = by_ip.get(str(raw.get("management_ip") or "").strip()) or by_name.get(
                str(raw.get("device_name") or "").strip()
            )
            if device is None:
                unmatched += 1
                continue
            source = str(raw.get("source") or "ssh")[:32]
            notes = raw.get("notes") if isinstance(raw.get("notes"), str) else None
            collected_at = raw.get("collected_at") if isinstance(raw.get("collected_at"), str) else None
            prepared.append((device, text, source, notes, collected_at))

    imported = duplicates = 0
    for device, text, source, notes, collected_at in prepared:
        try:
            backup_service._store_backup(db, device.id, text, source, notes, collected_at)
            imported += 1
        except ConflictError as exc:
            if "配置内容未变化" not in str(exc):
                raise
            duplicates += 1
    return {
        "total": len(configs),
        "matched": len(prepared),
        "imported": imported,
        "duplicates": duplicates,
        "unmatched": unmatched,
    }


def _extract_full_archive(path: Path, target_dir: Path) -> dict[str, object]:
    manifest = _validate_full_archive(path)
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name == "manifest.json":
                continue
            _validate_relative_path(name)
        archive.extractall(target_dir)
    return manifest


def _restore_full_files(extracted_dir: Path, manifest: dict[str, object]) -> None:
    """只恢复清单中列出的运行时数据文件，不触碰代码与静态前端资源。"""
    entries = manifest.get("files", [])
    if not isinstance(entries, list):
        raise ConflictError("全量备份归档文件清单无效")
    for entry in entries:
        rel = _validate_relative_path(str(entry.get("path", "")))
        if rel == "data/netops.db":
            continue
        source = extracted_dir / rel
        if not source.exists():
            raise ConflictError(f"全量备份归档中缺少文件：{rel}")
        target = PROJECT_ROOT / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def _decrypt_share_secret(config: SiteBackupConfig) -> str | None:
    if not config.secret_ciphertext:
        return None
    try:
        return credential_vault.decrypt_secret(
            config.secret_ciphertext, config.secret_nonce or "", config.key_source or ""
        )
    except credential_vault.CredentialVaultError as exc:
        raise ConflictError(f"共享目录凭据解密失败：{exc}") from exc


def _config_to_out(db: Session, config: SiteBackupConfig) -> SiteBackupConfigOut:
    site = db.get(Site, config.site_id)
    return SiteBackupConfigOut(
        id=config.id,
        site_id=config.site_id,
        site_name=site.name if site else None,
        enabled=config.enabled,
        scope=config.scope,
        share_path=config.share_path,
        username=config.username,
        has_secret=bool(config.secret_ciphertext),
        interval_hours=config.interval_hours,
        retain_count=config.retain_count,
        last_backup_at=config.last_backup_at,
        last_status=config.last_status,
        last_message=config.last_message,
    )


def _record_to_out(db: Session, record: BackupRecord) -> BackupRecordOut:
    site = db.get(Site, record.site_id) if record.site_id else None
    return BackupRecordOut(
        id=record.id,
        site_id=record.site_id,
        site_name=site.name if site else None,
        kind=record.kind,
        scope=record.scope,
        location=record.location,
        status=record.status,
        file_name=record.file_name,
        file_path=record.file_path,
        size_bytes=record.size_bytes,
        sha256=record.sha256,
        message=record.message,
        created_at=record.created_at,
    )


def get_config(db: Session, site_id: int) -> SiteBackupConfig | None:
    return db.scalar(select(SiteBackupConfig).where(SiteBackupConfig.site_id == site_id))


def get_config_out(db: Session, site_id: int) -> SiteBackupConfigOut:
    if db.get(Site, site_id) is None:
        raise NotFoundError(f"站点不存在：{site_id}")
    config = get_config(db, site_id)
    if config is None:
        raise NotFoundError("该站点尚未配置共享目录备份")
    return _config_to_out(db, config)


def list_configs(db: Session) -> list[SiteBackupConfigOut]:
    configs = db.scalars(select(SiteBackupConfig).order_by(SiteBackupConfig.site_id))
    return [_config_to_out(db, config) for config in configs]


def upsert_config(
    db: Session, site_id: int, payload: SiteBackupConfigUpdate
) -> SiteBackupConfigOut:
    if db.get(Site, site_id) is None:
        raise NotFoundError(f"站点不存在：{site_id}")
    config = get_config(db, site_id)
    if config is None:
        config = SiteBackupConfig(site_id=site_id, share_path="")
        db.add(config)
        db.flush()

    data = payload.model_dump(exclude_unset=True)
    if "enabled" in data and data["enabled"] is not None:
        config.enabled = bool(data["enabled"])
    if "scope" in data and data["scope"] is not None:
        if data["scope"] not in _VALID_SCOPES:
            raise ConflictError("备份类型只支持 database、full 或 device_config")
        config.scope = data["scope"]
    if "share_path" in data:
        raw_path = data["share_path"]
        config.share_path = validate_share_path(raw_path) if raw_path else ""
    if "username" in data:
        config.username = (data["username"] or "").strip() or None
    if data.get("clear_secret"):
        config.secret_ciphertext = None
        config.secret_nonce = None
        config.key_source = None
    elif data.get("secret"):
        try:
            ciphertext, nonce, key_source = credential_vault.encrypt_secret(data["secret"])
        except credential_vault.CredentialVaultError as exc:
            raise ConflictError(f"共享目录凭据加密失败：{exc}") from exc
        config.secret_ciphertext = ciphertext
        config.secret_nonce = nonce
        config.key_source = key_source
    if "interval_hours" in data and data["interval_hours"] is not None:
        config.interval_hours = int(data["interval_hours"])
    if "retain_count" in data and data["retain_count"] is not None:
        config.retain_count = int(data["retain_count"])

    if config.enabled and not config.share_path:
        raise ConflictError("启用自动备份前必须填写共享目录路径")
    db.flush()
    return _config_to_out(db, config)


def list_records(db: Session, site_id: int | None = None) -> list[BackupRecordOut]:
    query = select(BackupRecord)
    if site_id is not None:
        query = query.where(BackupRecord.site_id == site_id)
    records = db.scalars(query.order_by(BackupRecord.id.desc()))
    return [_record_to_out(db, record) for record in records]


def due_configs(db: Session) -> list[int]:
    """返回到期的启用备份站点 id。"""
    configs = db.scalars(select(SiteBackupConfig).where(SiteBackupConfig.enabled.is_(True)))
    now = datetime.now(timezone.utc)
    due: list[int] = []
    for config in configs:
        if not config.share_path:
            continue
        if not config.last_backup_at:
            due.append(config.site_id)
            continue
        try:
            last = datetime.fromisoformat(config.last_backup_at)
        except ValueError:
            due.append(config.site_id)
            continue
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if (now - last).total_seconds() >= config.interval_hours * 3600:
            due.append(config.site_id)
    db.commit()
    return due


def _mark_config(db: Session, config_id: int, status: str, message: str, *, success: bool = False) -> None:
    db.rollback()
    config = db.get(SiteBackupConfig, config_id)
    if config is None:
        return
    config.last_status = status
    config.last_message = message[:500]
    if success:
        config.last_backup_at = _now_text()
    db.commit()


def _enforce_retention(db: Session, config: SiteBackupConfig, scope: str) -> None:
    """按站点 + scope 清理远程副本，避免不同备份类型互相挤掉。"""
    records = list(db.scalars(
        select(BackupRecord)
        .where(
            BackupRecord.site_id == config.site_id,
            BackupRecord.scope == scope,
            BackupRecord.location == "remote",
            BackupRecord.status == "success",
        )
        .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
    ))
    stale = records[config.retain_count:]
    if not stale:
        return
    secret = _decrypt_share_secret(config)
    try:
        with share_access(config.share_path, config.username, secret) as root:
            for record in stale:
                name = Path(record.file_path).name
                if name.startswith("netops_"):
                    try:
                        (root / name).unlink(missing_ok=True)
                    except OSError as exc:
                        logger.warning("清理旧备份文件失败：%s %s", name, exc)
    except Exception as exc:
        logger.warning("连接共享目录清理旧备份失败：%s", exc)
    for record in stale:
        db.delete(record)
    db.commit()


def backup_site(
    db: Session, site_id: int, *, trigger: str = "manual", scope: str | None = None
) -> BackupRunOut:
    """生成本地快照/全量归档并复制到站点共享目录。"""
    with _BACKUP_LOCK:
        config = get_config(db, site_id)
        if config is None:
            raise ConflictError("该站点尚未配置共享目录备份")
        site = db.get(Site, site_id)
        if site is None:
            raise NotFoundError(f"站点不存在：{site_id}")
        selected_scope = scope or config.scope or "database"
        if selected_scope not in _VALID_SCOPES:
            raise ConflictError("备份类型只支持 database、full 或 device_config")
        device_config_files: list[tuple[str, bytes]] = []
        device_config_entries: list[dict[str, object]] = []
        device_config_count = 0
        if selected_scope == "device_config":
            device_config_files, device_config_entries, device_config_count = _build_device_config_files(
                db, site_id, site.name
            )
        # 读取后立即结束事务，文件复制期间绝不持有 SQLite 写锁。
        db.commit()
        config_id, site_name = config.id, site.name
        share_path = config.share_path
        username = config.username
        try:
            secret = _decrypt_share_secret(config)
            if selected_scope == "device_config":
                local_path, sha256, size = _create_device_config_archive(
                    files=device_config_files,
                    configs=device_config_entries,
                    site_id=site_id,
                    site_name=site_name,
                )
                local_message = (
                    f"本地配置备份模块采集配置明文归档（{device_config_count} 个版本）"
                    if device_config_count
                    else "本地配置备份模块采集配置明文归档（该站点暂无采集版本）"
                )
            elif selected_scope == "full":
                local_path, sha256, size = _create_full_archive(site_name=site_name)
                local_message = "本地全量归档（数据库 + 凭据 + 配置 + 数据文件）"
            else:
                local_path, sha256, size = _create_snapshot(site_name=site_name)
                local_message = "本地数据库一致性快照"
            with share_access(share_path, username, secret) as root:
                root.mkdir(parents=True, exist_ok=True)
                remote_path = root / local_path.name
                temp_remote = root / f".{local_path.name}.tmp"
                shutil.copy2(local_path, temp_remote)
                temp_remote.replace(remote_path)

            db.rollback()
            local_record = BackupRecord(
                site_id=site_id, kind=trigger, scope=selected_scope, location="local",
                status="success", file_name=local_path.name, file_path=str(local_path),
                size_bytes=size, sha256=sha256, message=local_message,
            )
            remote_record = BackupRecord(
                site_id=site_id, kind=trigger, scope=selected_scope, location="remote",
                status="success", file_name=remote_path.name, file_path=str(remote_path),
                size_bytes=size, sha256=sha256, message=f"已备份至 {share_path}",
            )
            db.add_all([local_record, remote_record])
            db.flush()
            refreshed = db.get(SiteBackupConfig, config_id)
            if refreshed is not None:
                refreshed.last_status = "success"
                refreshed.last_message = f"最近备份：{remote_path.name}"
                refreshed.last_backup_at = _now_text()
            db.commit()
            if refreshed is not None:
                _enforce_retention(db, refreshed, selected_scope)
            return BackupRunOut(
                local_record_id=local_record.id,
                remote_record_id=remote_record.id,
                scope=selected_scope,
                file_name=remote_path.name,
                file_path=str(remote_path),
                size_bytes=size,
                sha256=sha256,
                message=f"已备份至 {share_path}",
            )
        except Exception as exc:
            _mark_config(db, config_id, "failed", f"备份失败：{exc}")
            if isinstance(exc, ConflictError):
                raise
            raise ConflictError(f"备份失败：{exc}") from exc


def _restore_source(
    db: Session, record: BackupRecord, temp_dir: Path
) -> Path:
    if record.status != "success":
        raise ConflictError("失败的备份记录不能用于还原")
    if record.location == "local":
        path = Path(record.file_path).resolve()
        allowed = _backup_dir().resolve()
        if allowed not in path.parents:
            raise ConflictError("本地备份文件路径不在备份目录内，拒绝还原")
        if not path.exists():
            raise ConflictError("本地备份文件已不存在，无法还原")
        return path

    config = get_config(db, record.site_id) if record.site_id else None
    if config is None:
        raise ConflictError("该远程备份缺少站点共享目录配置，无法还原")
    secret = _decrypt_share_secret(config)
    with share_access(config.share_path, config.username, secret) as root:
        source = root / Path(record.file_path).name
        if not source.exists():
            raise ConflictError(f"共享目录中未找到备份文件：{source.name}")
        target = temp_dir / source.name
        shutil.copy2(source, target)
        return target


def restore_record(
    record_id: int,
    *,
    confirm: bool,
    user_id: int,
    username: str,
) -> RestoreOut:
    """校验备份、保留现场后覆盖运行数据库，或导入设备配置版本。"""
    if not confirm:
        raise ConflictError("还原会覆盖当前数据库或导入配置版本，请显式确认")

    with _BACKUP_LOCK:
        db = SessionLocal()
        temp_dir: Path | None = None
        try:
            record = db.get(BackupRecord, record_id)
            if record is None:
                raise NotFoundError(f"备份记录不存在：{record_id}")

            temp_dir = Path(tempfile.mkdtemp(prefix="restore-", dir=_backup_dir()))
            source_path = _restore_source(db, record, temp_dir)
            selected_scope = record.scope or "database"
            if selected_scope == "device_config":
                safety_path, _sha, _size = _create_snapshot(prefix="pre_config_restore")
                summary = _restore_device_config_archive(db, source_path)
                db.commit()
                restored_at = _now_text()
                audit_db = SessionLocal()
                try:
                    log_action(
                        audit_db, "system.data_backup.config.restore",
                        user_id=user_id, username=username,
                        target_type="backup_record", target_id=record_id,
                        after={
                            "file_name": record.file_name,
                            "scope": selected_scope,
                            "safety_backup": str(safety_path),
                            **summary,
                        },
                    )
                except Exception:
                    logger.exception("设备配置还原审计日志写入失败")
                finally:
                    audit_db.close()
                return RestoreOut(
                    record_id=record_id,
                    file_name=record.file_name,
                    scope=selected_scope,
                    restored_at=restored_at,
                    safety_backup_path=str(safety_path),
                    message=(
                        f"设备配置备份已导入：共 {summary['total']} 个版本，匹配 {summary['matched']} 个，"
                        f"新增 {summary['imported']} 个，重复跳过 {summary['duplicates']} 个，"
                        f"未匹配 {summary['unmatched']} 个；现场已保留为还原前快照"
                    ),
                )
            manifest: dict[str, object] | None = None
            if selected_scope == "full":
                manifest = _extract_full_archive(source_path, temp_dir)
                source_database = temp_dir / "data" / "netops.db"
            elif selected_scope == "database":
                source_database = source_path
            else:
                raise ConflictError(f"未知的备份类型：{selected_scope}")
            _validate_database(source_database)

            active_sessions = remote_service.active_session_ids()
            if active_sessions:
                raise ConflictError(
                    f"仍有 {len(active_sessions)} 个远程终端会话在线，请先断开后再还原"
                )
            running_tasks = db.scalar(
                select(func.count()).select_from(CollectionTask).where(CollectionTask.status == "running")
            ) or 0
            if running_tasks:
                raise ConflictError(f"仍有 {running_tasks} 个采集任务运行中，请等待完成后再还原")

            if selected_scope == "full":
                safety_path, _sha, _size = _create_full_archive(prefix="pre_restore")
            else:
                safety_path, _sha, _size = _create_snapshot(prefix="pre_restore")
            db.close()
            engine.dispose()
            src = dst = None
            try:
                src = sqlite3.connect(str(source_database), timeout=30)
                dst = sqlite3.connect(str(settings.database.resolved_path), timeout=30)
                src.backup(dst)
            finally:
                if dst is not None:
                    dst.close()
                if src is not None:
                    src.close()
                engine.dispose()
            init_db()
            _validate_database(settings.database.resolved_path)
            if selected_scope == "full" and manifest is not None:
                _restore_full_files(temp_dir, manifest)

            restored_at = _now_text()
            audit_db = SessionLocal()
            try:
                log_action(
                    audit_db, "system.data_backup.restore",
                    user_id=user_id, username=username,
                    target_type="backup_record", target_id=record_id,
                    after={
                        "file_name": record.file_name,
                        "scope": selected_scope,
                        "safety_backup": str(safety_path),
                    },
                )
            except Exception:
                logger.exception("还原审计日志写入失败")
            finally:
                audit_db.close()

            return RestoreOut(
                record_id=record_id,
                file_name=record.file_name,
                scope=selected_scope,
                restored_at=restored_at,
                safety_backup_path=str(safety_path),
                message=(
                    "全量数据已还原（数据库、凭据、配置与数据文件），现场已保留为还原前归档；配置文件变更请重启服务后生效"
                    if selected_scope == "full"
                    else "数据库已还原，当前数据已保留为还原前快照"
                ),
            )
        except Exception as exc:
            if isinstance(exc, ConflictError):
                raise
            raise ConflictError(f"还原失败：{exc}") from exc
        finally:
            if db.is_active:
                db.close()
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)


__all__ = [
    "backup_site",
    "due_configs",
    "get_config_out",
    "list_configs",
    "list_records",
    "restore_record",
    "upsert_config",
]
