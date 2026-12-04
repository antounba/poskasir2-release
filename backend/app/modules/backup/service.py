"""JSON v1.0 backup/restore, retention management, and safe selective database reset."""

from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import time
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import Base
from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Setting
from app.modules.audit_logs.service import record_audit
from app.modules.branches.service import ensure_default_branch
from app.modules.customers.service import ensure_default_customer
from app.modules.license.service import get_machine_id

PROTECTED_TABLES = [
    "settings",
    "nota_template",
    "barcode_templates",
    "users",
    "menu_access",
    "app_license",
    "app_update_config",
    "qris_accounts",
    "qris_notif_settings",
    "units",
    "categories",
    "brands",
    "branches",
    "alembic_version",
    "schema_migrations",
    "telegram_bot_settings",
    "whatsapp_bot_settings",
]

BACKUP_FILENAME_PATTERN = re.compile(r"^(?:backup|autobackup|pre-restore|pre-reset|pre-update)-\d+\.json$")
MAX_UPLOAD_BACKUP_BYTES = 100 * 1024 * 1024


def _backup_dir() -> Path:
    d = get_settings().backup_path
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_backup_file(filename: str) -> Path:
    clean = Path(filename).name
    if clean != filename or not BACKUP_FILENAME_PATTERN.match(clean):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama file backup tidak valid."})
    return _backup_dir() / clean


def _serialize_cell(val: Any) -> Any:
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, Decimal):
        return str(val)
    return val


def _deserialize_cell(val: Any, column) -> Any:
    if val is None:
        return None
    py_type = getattr(column.type, "python_type", None)
    if py_type is datetime and isinstance(val, str):
        return datetime.fromisoformat(val.replace("Z", "+00:00"))
    if py_type is date and isinstance(val, str):
        return date.fromisoformat(val[:10])
    if py_type is Decimal:
        return Decimal(str(val))
    if py_type is bool:
        if isinstance(val, bool):
            return val
        return str(val).lower() in {"1", "true", "yes"}
    return val


def _cleanup_old_backups(keep: int = 10) -> None:
    files = sorted(
        (f for f in _backup_dir().glob("*.json") if BACKUP_FILENAME_PATTERN.match(f.name)),
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    for old in files[keep:]:
        old.unlink(missing_ok=True)


def create_json_backup(db: Session, prefix: str = "backup") -> str:
    payload: dict[str, Any] = {
        "version": "1.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "machine_id": get_machine_id(),
        "tables": {},
    }
    for table in Base.metadata.sorted_tables:
        rows = db.execute(select(table)).mappings().all()
        payload["tables"][table.name] = [{k: _serialize_cell(v) for k, v in dict(r).items()} for r in rows]

    filename = f"{prefix}-{int(time.time() * 1000)}.json"
    target = _backup_dir() / filename
    tmp = _backup_dir() / f"{filename}.tmp"
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    _cleanup_old_backups(keep=10)
    return filename


def list_backups() -> list[dict[str, Any]]:
    files = sorted(
        (f for f in _backup_dir().glob("*.json") if BACKUP_FILENAME_PATTERN.match(f.name)),
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    return [
        {
            "filename": f.name,
            "size": f.stat().st_size,
            "createdAt": datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(),
        }
        for f in files
    ]


def get_backup_download_path(filename: str) -> Path:
    path = _safe_backup_file(filename)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "File backup tidak ditemukan."})
    return path


def _restore_payload(db: Session, payload: dict[str, Any]) -> None:
    tables_data = payload.get("tables")
    if not isinstance(tables_data, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Format file backup JSON tidak valid."})

    backup_machine = payload.get("machine_id")
    different_machine = bool(backup_machine and backup_machine != get_machine_id())
    skip_tables = {"app_license", "app_update_config"} if different_machine else set()

    ordered_tables = [t for t in Base.metadata.sorted_tables if t.name in tables_data and t.name not in skip_tables]
    for table in reversed(ordered_tables):
        db.execute(delete(table))
    db.expire_all()

    for table in ordered_tables:
        raw_rows = tables_data.get(table.name) or []
        col_map = {c.name: c for c in table.columns}
        clean_rows = []
        for raw_row in raw_rows:
            if not isinstance(raw_row, dict):
                continue
            item = {
                col_name: _deserialize_cell(raw_row[col_name], col_map[col_name])
                for col_name in raw_row
                if col_name in col_map
            }
            if item:
                clean_rows.append(item)
        if clean_rows:
            db.execute(table.insert(), clean_rows)

    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        for table in ordered_tables:
            if "id" in table.c:
                db.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), COALESCE((SELECT MAX(id) FROM {table.name}), 1), true)"
                    )
                )


def restore_from_file(db: Session, filename: str, actor: AuthenticatedPrincipal) -> str:
    target = get_backup_download_path(filename)
    payload = json.loads(target.read_text(encoding="utf-8"))
    safety = create_json_backup(db, prefix="pre-restore")
    _restore_payload(db, payload)
    record_audit(db, user_id=actor.id, branch_id=actor.branch_id, action="RESTORE_BACKUP", entity_type="system", entity_id=filename)
    db.commit()
    return safety


async def restore_from_upload(db: Session, upload: UploadFile, actor: AuthenticatedPrincipal) -> str:
    if not (upload.filename or "").lower().endswith(".json"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "File restore harus berformat .json."})
    raw = await upload.read()
    if len(raw) == 0 or len(raw) > MAX_UPLOAD_BACKUP_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Ukuran file restore tidak valid."})
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Isi file JSON tidak valid."}) from exc

    safety = create_json_backup(db, prefix="pre-restore")
    _restore_payload(db, payload)
    record_audit(db, user_id=actor.id, branch_id=actor.branch_id, action="UPLOAD_RESTORE_BACKUP", entity_type="system", entity_id=upload.filename)
    db.commit()
    return safety


def get_resettable_tables() -> dict[str, Any]:
    all_names = [t.name for t in Base.metadata.sorted_tables]
    tables = [name for name in all_names if name not in PROTECTED_TABLES]
    return {"tables": tables, "protectedTables": PROTECTED_TABLES, "defaultExceptions": []}


def reset_database(db: Session, *, confirmation_text: str, excluded_tables: list[str], actor: AuthenticatedPrincipal) -> str:
    if (confirmation_text or "").strip() != "RESET DATA":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Ketik 'RESET DATA' untuk mengonfirmasi reset database."})

    safety = create_json_backup(db, prefix="pre-reset")
    protected = set(PROTECTED_TABLES) | {str(t).strip() for t in (excluded_tables or [])}

    for table in reversed(Base.metadata.sorted_tables):
        if table.name in protected:
            continue
        db.execute(delete(table))

    db.expire_all()
    db.flush()
    ensure_default_branch(db)
    ensure_default_customer(db, commit=False)
    record_audit(db, user_id=actor.id, branch_id=actor.branch_id, action="RESET_DATABASE", entity_type="system", entity_id="reset", new_values={"safetyBackup": safety})
    db.commit()
    return safety


def get_auto_backup_enabled(db: Session) -> bool:
    setting = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    return bool(setting.auto_backup) if setting else False


def set_auto_backup_enabled(db: Session, enabled: bool) -> None:
    setting = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    if setting is None:
        setting = Setting(branch_id=1, auto_backup=enabled)
        db.add(setting)
    else:
        setting.auto_backup = enabled
    db.commit()
