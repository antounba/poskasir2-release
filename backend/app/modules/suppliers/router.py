"""Suppliers CRUD routes (`/api/suppliers`)."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.core_models import Supplier
from app.modules.audit_logs.service import record_audit

router = APIRouter(prefix="/suppliers", tags=["Suppliers"], dependencies=[Depends(verify_api_key)])


class SupplierPayload(BaseModel):
    nama: str = ""
    telepon: str | None = ""
    alamat: str | None = ""


@router.get("")
def get_suppliers(_: AuthenticatedPrincipal = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Supplier).order_by(Supplier.nama.asc())).all()
    return {
        "success": True,
        "data": [
            {
                "id": r.id,
                "nama": r.nama,
                "telepon": r.telepon or "",
                "alamat": r.alamat or "",
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.post("")
def create_supplier(
    body: SupplierPayload,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    nama = body.nama.strip()
    if not nama:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama supplier wajib diisi!"})
    sup = Supplier(nama=nama, telepon=(body.telepon or "").strip(), alamat=(body.alamat or "").strip())
    db.add(sup)
    db.flush()
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="CREATE_SUPPLIER", entity_type="suppliers", entity_id=sup.id, new_values={"nama": nama})
    db.commit()
    return {"success": True, "id": sup.id, "message": "Supplier berhasil ditambahkan!"}


@router.put("/{supplier_id}")
def update_supplier(
    supplier_id: int,
    body: SupplierPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sup = db.get(Supplier, supplier_id)
    if sup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Supplier tidak ditemukan."})
    nama = body.nama.strip()
    if not nama:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama supplier wajib diisi!"})
    sup.nama = nama
    sup.telepon = (body.telepon or "").strip()
    sup.alamat = (body.alamat or "").strip()
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="UPDATE_SUPPLIER", entity_type="suppliers", entity_id=sup.id, new_values={"nama": nama})
    db.commit()
    return {"success": True, "message": "Supplier berhasil diperbarui!"}


@router.delete("/{supplier_id}")
def delete_supplier(
    supplier_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sup = db.get(Supplier, supplier_id)
    if sup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Supplier tidak ditemukan."})
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="DELETE_SUPPLIER", entity_type="suppliers", entity_id=sup.id, old_values={"nama": sup.nama})
    db.delete(sup)
    db.commit()
    return {"success": True, "message": "Supplier berhasil dihapus!"}
