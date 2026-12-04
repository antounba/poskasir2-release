"""Categories CRUD routes (`/api/categories`)."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.core_models import Category
from app.modules.audit_logs.service import record_audit

router = APIRouter(prefix="/categories", tags=["Categories"], dependencies=[Depends(verify_api_key)])


class CategoryPayload(BaseModel):
    nama_kategori: str = ""
    keterangan: str | None = ""


@router.get("")
def get_categories(_: AuthenticatedPrincipal = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Category).order_by(Category.nama_kategori.asc())).all()
    return {
        "success": True,
        "data": [{"id": r.id, "nama_kategori": r.nama_kategori, "keterangan": r.keterangan} for r in rows],
    }


@router.post("")
def create_category(
    body: CategoryPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    name = body.nama_kategori.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama kategori wajib diisi."})
    dup = db.scalar(select(Category).where(func.lower(Category.nama_kategori) == name.lower()))
    if dup is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kategori sudah terdaftar."})
    cat = Category(nama_kategori=name, keterangan=(body.keterangan or "").strip())
    db.add(cat)
    db.flush()
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="CREATE_CATEGORY", entity_type="categories", entity_id=cat.id, new_values={"nama_kategori": name})
    db.commit()
    return {"success": True, "message": "Kategori berhasil ditambahkan!"}


@router.put("/{category_id}")
def update_category(
    category_id: int,
    body: CategoryPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cat = db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Kategori tidak ditemukan."})
    name = body.nama_kategori.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama kategori wajib diisi."})
    dup = db.scalar(select(Category).where(func.lower(Category.nama_kategori) == name.lower(), Category.id != category_id))
    if dup is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kategori sudah terdaftar."})
    cat.nama_kategori = name
    cat.keterangan = (body.keterangan or "").strip()
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="UPDATE_CATEGORY", entity_type="categories", entity_id=cat.id, new_values={"nama_kategori": name})
    db.commit()
    return {"success": True, "message": "Kategori berhasil diperbarui!"}


@router.delete("/{category_id}")
def delete_category(
    category_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cat = db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Kategori tidak ditemukan."})
    record_audit(db, user_id=current_user.id, branch_id=current_user.branch_id, action="DELETE_CATEGORY", entity_type="categories", entity_id=cat.id, old_values={"nama_kategori": cat.nama_kategori})
    db.delete(cat)
    db.commit()
    return {"success": True, "message": "Kategori berhasil dihapus!"}
