"""Store settings service with secret masking and validated image uploads."""

from decimal import Decimal, InvalidOperation
from pathlib import Path
import time
import uuid

from fastapi import HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Setting
from app.modules.audit_logs.service import record_audit

ALLOWED_IMAGE_MIMES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
MAX_SETTING_IMAGE_BYTES = 5 * 1024 * 1024


def _mask_secret(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 6:
        return "******"
    return f"{value[:2]}****{value[-2:]}"


def _get_wa_gateway_fields() -> tuple[str, str]:
    try:
        from app.modules.whatsapp_bot.gateway_config import get_wa_gateway_config
        cfg = get_wa_gateway_config()
        return str(cfg.get("mode") or "fonnte"), str(cfg.get("local_url") or "http://127.0.0.1:5200")
    except Exception:
        return "fonnte", "http://127.0.0.1:5200"


def serialize_settings(row: Setting | None) -> dict | None:
    """Serialize store settings while strictly withholding sensitive secrets."""
    if row is None:
        return None
    return {
        "id": row.id,
        "branch_id": row.branch_id,
        "nama_toko": row.nama_toko,
        "alamat_toko": row.alamat_toko,
        "telepon_toko": row.telepon_toko,
        "header_struk": row.header_struk,
        "footer_struk": row.footer_struk,
        "paper_size": row.paper_size,
        "auto_print_struk": 1 if row.auto_print_struk else 0,
        "logo_toko": row.logo_toko,
        "stempel_toko": row.stempel_toko,
        "auto_backup": 1 if row.auto_backup else 0,
        "min_profit_percent": f"{row.min_profit_percent:.2f}" if row.min_profit_percent is not None else "2.00",
        "uppercase_nama_jasa": 1 if row.uppercase_nama_jasa else 0,
        "uppercase_nama_barang": 1 if row.uppercase_nama_barang else 0,
        "google_drive_email": row.google_drive_email,
        "google_drive_auto_backup": 1 if row.google_drive_auto_backup else 0,
        "google_drive_folder_id": row.google_drive_folder_id,
        "google_drive_last_backup_at": row.google_drive_last_backup_at.isoformat() if row.google_drive_last_backup_at else None,
        "has_fonnte_token": bool(row.fonnte_token),
        "fonnte_token_masked": _mask_secret(row.fonnte_token),
        "wa_gateway_mode": _get_wa_gateway_fields()[0],
        "wa_gateway_local_url": _get_wa_gateway_fields()[1],
        "has_google_client_secret": bool(row.google_client_secret),
        "has_google_token_encryption_key": bool(row.google_token_encryption_key),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def save_validated_upload(upload: UploadFile, subdir: str = "", max_bytes: int = MAX_SETTING_IMAGE_BYTES) -> str:
    """Validate MIME type and size, then store uploaded image safely under UPLOAD_DIR."""
    content_type = (upload.content_type or "").lower()
    ext = ALLOWED_IMAGE_MIMES.get(content_type)
    if ext is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Format file tidak didukung. Gunakan JPG, PNG, WEBP, atau GIF."},
        )

    raw = await upload.read()
    if len(raw) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "File unggahan kosong."})
    if len(raw) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": f"Ukuran file melebihi batas {max_bytes // (1024 * 1024)}MB."},
        )

    root = get_settings().upload_path
    target_dir = root / subdir if subdir else root
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:10]}{ext}"
    (target_dir / filename).write_bytes(raw)
    rel = f"{subdir}/{filename}" if subdir else filename
    return f"/uploads/{rel}"


def get_store_settings(db: Session) -> dict | None:
    row = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    return serialize_settings(row)


def get_public_store_settings(db: Session) -> dict:
    """Return strictly non-sensitive store identity fields for unauthenticated login screen."""
    row = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    return {
        "nama_toko": row.nama_toko if row and row.nama_toko else "POSKasir",
        "logo_toko": row.logo_toko if row else None,
    }


async def update_store_settings(db: Session, request: Request, actor: AuthenticatedPrincipal) -> None:
    content_type = (request.headers.get("content-type") or "").lower()
    form_data: dict = {}
    logo_file: UploadFile | None = None
    stempel_file: UploadFile | None = None

    if "multipart/form-data" in content_type:
        form = await request.form()
        for key, value in form.multi_items():
            if isinstance(value, UploadFile) or hasattr(value, "filename"):
                if key == "logo_toko" and getattr(value, "filename", None):
                    logo_file = value
                elif key == "stempel_toko" and getattr(value, "filename", None):
                    stempel_file = value
            else:
                form_data[key] = value
    else:
        try:
            body = await request.json()
            if isinstance(body, dict):
                form_data = body
        except Exception:
            form_data = {}

    row = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    if row is None:
        row = Setting(branch_id=1)
        db.add(row)
        db.flush()

    for field in ("nama_toko", "alamat_toko", "telepon_toko", "header_struk", "footer_struk", "paper_size"):
        if field in form_data and form_data[field] is not None:
            setattr(row, field, str(form_data[field]))

    if "auto_print_struk" in form_data and form_data["auto_print_struk"] is not None:
        val = str(form_data["auto_print_struk"]).strip().lower()
        row.auto_print_struk = val in {"1", "true", "yes"}

    if "uppercase_nama_jasa" in form_data and form_data["uppercase_nama_jasa"] is not None:
        val = str(form_data["uppercase_nama_jasa"]).strip().lower()
        row.uppercase_nama_jasa = val in {"1", "true", "yes"}

    if "uppercase_nama_barang" in form_data and form_data["uppercase_nama_barang"] is not None:
        val = str(form_data["uppercase_nama_barang"]).strip().lower()
        row.uppercase_nama_barang = val in {"1", "true", "yes"}

    if "min_profit_percent" in form_data and form_data["min_profit_percent"] is not None:
        try:
            pct = Decimal(str(form_data["min_profit_percent"]))
            if pct < 0:
                pct = Decimal("0.00")
            row.min_profit_percent = pct.quantize(Decimal("0.01"))
        except InvalidOperation as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "Nilai min_profit_percent tidak valid."},
            ) from exc

    if "fonnte_token" in form_data:
        raw_token = str(form_data["fonnte_token"] or "").strip()
        row.fonnte_token = raw_token or None

    if logo_file is not None:
        row.logo_toko = await save_validated_upload(logo_file)
    if stempel_file is not None:
        row.stempel_toko = await save_validated_upload(stempel_file)

    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="UPDATE_SETTINGS",
        entity_type="settings",
        entity_id=row.id,
    )
    db.commit()
