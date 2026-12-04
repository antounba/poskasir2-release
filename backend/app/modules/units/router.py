"""Units CRUD routes (`/api/units`)."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.core_models import Unit
from app.modules.audit_logs.service import record_audit

router = APIRouter(prefix="/units", tags=["Units"], dependencies=[Depends(verify_api_key)])


class UnitPayload(BaseModel):
    nama_satuan: str = ""


@router.get("")
def get_units(_: AuthenticatedPrincipal = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Unit).order_by(Unit.nama_satuan.asc())).all()
    return {"success": True, "data": [{"id": r.id, "nama_satuan": r.nama_satuan} for r in rows]}


@router.post("")
def create_unit(
    body: UnitPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    name = body.nama_satuan.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama satuan wajib diisi."})
    unit = Unit(nama_satuan=name)
    db.add(unit)
    db.flush()
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="CREATE_UNIT", entity_type="units", entity_id=unit.id, new_values={"nama_satuan": name})
    db.commit()
    return {"success": True, "message": "Satuan berhasil ditambahkan!"}


@router.put("/{unit_id}")
def update_unit(
    unit_id: int,
    body: UnitPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Satuan tidak ditemukan."})
    name = body.nama_satuan.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama satuan wajib diisi."})
    old_name = unit.nama_satuan
    unit.nama_satuan = name
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="UPDATE_UNIT", entity_type="units", entity_id=unit.id, old_values={"nama_satuan": old_name}, new_values={"nama_satuan": name})
    db.commit()
    return {"success": True, "message": "Satuan berhasil diperbarui!"}


@router.delete("/{unit_id}")
def delete_unit(
    unit_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Satuan tidak ditemukan."})
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="DELETE_UNIT", entity_type="units", entity_id=unit.id, old_values={"nama_satuan": unit.nama_satuan})
    db.delete(unit)
    db.commit()
    return {"success": True, "message": "Satuan berhasil dihapus!"}
