"""Brands CRUD routes (`/api/brands`)."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.core_models import Brand
from app.modules.audit_logs.service import record_audit

router = APIRouter(prefix="/brands", tags=["Brands"], dependencies=[Depends(verify_api_key)])


class BrandPayload(BaseModel):
    nama_merek: str = ""


@router.get("")
def get_brands(_: AuthenticatedPrincipal = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Brand).order_by(Brand.nama_merek.asc())).all()
    return {"success": True, "data": [{"id": r.id, "nama_merek": r.nama_merek} for r in rows]}


@router.post("")
def create_brand(
    body: BrandPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    name = body.nama_merek.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama merek wajib diisi."})
    dup = db.scalar(select(Brand).where(func.lower(Brand.nama_merek) == name.lower()))
    if dup is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Merek sudah terdaftar."})
    brand = Brand(nama_merek=name)
    db.add(brand)
    db.flush()
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="CREATE_BRAND", entity_type="brands", entity_id=brand.id, new_values={"nama_merek": name})
    db.commit()
    return {"success": True, "message": "Merek berhasil ditambahkan!"}


@router.put("/{brand_id}")
def update_brand(
    brand_id: int,
    body: BrandPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    brand = db.get(Brand, brand_id)
    if brand is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Merek tidak ditemukan."})
    name = body.nama_merek.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama merek wajib diisi."})
    dup = db.scalar(select(Brand).where(func.lower(Brand.nama_merek) == name.lower(), Brand.id != brand_id))
    if dup is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Merek sudah terdaftar."})
    brand.nama_merek = name
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="UPDATE_BRAND", entity_type="brands", entity_id=brand.id, new_values={"nama_merek": name})
    db.commit()
    return {"success": True, "message": "Merek berhasil diperbarui!"}


@router.delete("/{brand_id}")
def delete_brand(
    brand_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    brand = db.get(Brand, brand_id)
    if brand is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Merek tidak ditemukan."})
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="DELETE_BRAND", entity_type="brands", entity_id=brand.id, old_values={"nama_merek": brand.nama_merek})
    db.delete(brand)
    db.commit()
    return {"success": True, "message": "Merek berhasil dihapus!"}
