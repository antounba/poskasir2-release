"""Database-backed 17-key menu access configuration."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import MenuAccess
from app.modules.audit_logs.service import record_audit

DEFAULT_MENU_KEYS: dict[str, dict[str, bool]] = {
    "pos": {"enabled": True, "requireAdminPassword": False},
    "riwayat": {"enabled": True, "requireAdminPassword": False},
    "cashbon": {"enabled": True, "requireAdminPassword": False},
    "qris_tarik": {"enabled": True, "requireAdminPassword": False},
    "barcode": {"enabled": True, "requireAdminPassword": True},
    "master": {"enabled": True, "requireAdminPassword": True},
    "pembelian": {"enabled": True, "requireAdminPassword": True},
    "opname": {"enabled": True, "requireAdminPassword": True},
    "laporan": {"enabled": True, "requireAdminPassword": True},
    "receipt_designer": {"enabled": True, "requireAdminPassword": True},
    "setting": {"enabled": True, "requireAdminPassword": True},
    "master.barang": {"enabled": True, "requireAdminPassword": True},
    "master.kategori": {"enabled": True, "requireAdminPassword": True},
    "master.satuan": {"enabled": True, "requireAdminPassword": True},
    "master.pelanggan": {"enabled": True, "requireAdminPassword": True},
    "master.deposit": {"enabled": True, "requireAdminPassword": True},
    "master.supplier": {"enabled": True, "requireAdminPassword": True},
}


def get_menu_access_map(db: Session) -> dict[str, dict[str, bool]]:
    rows = {r.menu_key: r for r in db.scalars(select(MenuAccess)).all()}
    result: dict[str, dict[str, bool]] = {}
    for key, defaults in DEFAULT_MENU_KEYS.items():
        row = rows.get(key)
        if row is not None:
            result[key] = {
                "enabled": bool(row.enabled),
                "requireAdminPassword": bool(row.require_admin_password),
            }
        else:
            result[key] = dict(defaults)
    return result


def save_menu_access_map(db: Session, payload: dict, actor: AuthenticatedPrincipal) -> dict[str, dict[str, bool]]:
    raw_data = payload.get("data")
    if not isinstance(raw_data, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Payload data menu access harus berupa object."},
        )

    for key, defaults in DEFAULT_MENU_KEYS.items():
        incoming = raw_data.get(key) if isinstance(raw_data.get(key), dict) else {}
        enabled = bool(incoming.get("enabled", defaults["enabled"]))
        require_pwd = bool(incoming.get("requireAdminPassword", defaults["requireAdminPassword"]))
        existing = db.get(MenuAccess, key)
        if existing is None:
            db.add(MenuAccess(menu_key=key, enabled=enabled, require_admin_password=require_pwd))
        else:
            existing.enabled = enabled
            existing.require_admin_password = require_pwd

    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="SAVE_MENU_ACCESS",
        entity_type="menu_access",
        entity_id="global",
    )
    db.commit()
    return get_menu_access_map(db)
