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


ALLOWED_CATEGORY_COLORS = {
    "",
    "yellow",
    "amber",
    "orange",
    "red",
    "rose",
    "pink",
    "purple",
    "indigo",
    "blue",
    "sky",
    "cyan",
    "teal",
    "emerald",
    "green",
    "lime",
    "slate",
}


def _normalize_color(raw: str | None) -> str | None:
    val = str(raw or "").strip().lower()
    if not val or val in {"default", "none", "netral"}:
        return None
    if val not in ALLOWED_CATEGORY_COLORS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": f"Pilihan warna '{val}' tidak valid."},
        )
    return val


class CategoryPayload(BaseModel):
    nama_kategori: str = ""
    keterangan: str | None = ""
    warna: str | None = None


class CategoryColorPayload(BaseModel):
    warna: str | None = ""


@router.get("")
def get_categories(_: AuthenticatedPrincipal = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Category).order_by(Category.nama_kategori.asc())).all()
    return {
        "success": True,
        "data": [
            {
                "id": r.id,
                "nama_kategori": r.nama_kategori,
                "keterangan": r.keterangan,
                "warna": r.warna or "",
            }
            for r in rows
        ],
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
    color = _normalize_color(body.warna)
    cat = Category(nama_kategori=name, keterangan=(body.keterangan or "").strip(), warna=color)
    db.add(cat)
    db.flush()
    record_audit(
        db,
        user_id=current_user.id,
        branch_id=current_user.branch_id,
        action="CREATE_CATEGORY",
        entity_type="categories",
        entity_id=cat.id,
        new_values={"nama_kategori": name, "warna": color or ""},
    )
    db.commit()
    return {
        "success": True,
        "message": "Kategori berhasil ditambahkan!",
        "data": {"id": cat.id, "nama_kategori": cat.nama_kategori, "keterangan": cat.keterangan, "warna": cat.warna or ""},
    }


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
    if body.warna is not None:
        cat.warna = _normalize_color(body.warna)
    record_audit(
        db,
        user_id=current_user.id,
        branch_id=current_user.branch_id,
        action="UPDATE_CATEGORY",
        entity_type="categories",
        entity_id=cat.id,
        new_values={"nama_kategori": name, "warna": cat.warna or ""},
    )
    db.commit()
    return {
        "success": True,
        "message": "Kategori berhasil diperbarui!",
        "data": {"id": cat.id, "nama_kategori": cat.nama_kategori, "keterangan": cat.keterangan, "warna": cat.warna or ""},
    }


@router.patch("/{category_id}/color")
def update_category_color(
    category_id: int,
    body: CategoryColorPayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cat = db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Kategori tidak ditemukan."})
    old_color = cat.warna or ""
    new_color = _normalize_color(body.warna)
    cat.warna = new_color
    record_audit(
        db,
        user_id=current_user.id,
        branch_id=current_user.branch_id,
        action="UPDATE_CATEGORY_COLOR",
        entity_type="categories",
        entity_id=cat.id,
        old_values={"warna": old_color},
        new_values={"warna": new_color or ""},
    )
    db.commit()
    return {
        "success": True,
        "message": f"Warna kategori {cat.nama_kategori} diperbarui!",
        "data": {"id": cat.id, "nama_kategori": cat.nama_kategori, "keterangan": cat.keterangan, "warna": cat.warna or ""},
    }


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
