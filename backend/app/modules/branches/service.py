"""Branch CRUD and default branch bootstrapping."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.core_models import Branch, User
from app.models.transaction_models import Sale, StockCard
from app.modules.audit_logs.service import record_audit


def ensure_default_branch(db: Session) -> Branch:
    """Ensure branch id=1 ('PUSAT') exists."""
    branch = db.get(Branch, 1)
    if branch is not None:
        return branch
    existing = db.scalar(select(Branch).where(Branch.code == "PUSAT"))
    if existing is not None:
        return existing
    branch = Branch(
        id=1,
        code="PUSAT",
        name="Cabang Pusat",
        is_active=True,
        is_default=True,
    )
    db.add(branch)
    db.commit()
    db.refresh(branch)
    return branch


def serialize_branch(branch: Branch) -> dict:
    return {
        "id": branch.id,
        "code": branch.code,
        "name": branch.name,
        "address": branch.address,
        "phone": branch.phone,
        "is_active": branch.is_active,
        "is_default": branch.is_default,
        "created_at": branch.created_at.isoformat() if branch.created_at else None,
        "updated_at": branch.updated_at.isoformat() if branch.updated_at else None,
    }


def list_branches(db: Session) -> list[dict]:
    ensure_default_branch(db)
    rows = db.scalars(select(Branch).order_by(Branch.id.asc())).all()
    return [serialize_branch(r) for r in rows]


def create_branch(db: Session, payload: dict, actor_id: int) -> dict:
    code = payload["code"].strip().upper()
    name = payload["name"].strip()
    dup = db.scalar(select(Branch).where(Branch.code == code))
    if dup is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kode cabang sudah digunakan."})

    branch = Branch(
        code=code,
        name=name,
        address=(payload.get("address") or "").strip() or None,
        phone=(payload.get("phone") or "").strip() or None,
        is_active=bool(payload.get("is_active", True)),
        is_default=False,
    )
    db.add(branch)
    db.flush()
    record_audit(
        db,
        user_id=actor_id,
        branch_id=branch.id,
        action="CREATE_BRANCH",
        entity_type="branches",
        entity_id=branch.id,
        new_values={"code": code, "name": name},
    )
    db.commit()
    db.refresh(branch)
    return serialize_branch(branch)


def update_branch(db: Session, branch_id: int, payload: dict, actor_id: int) -> dict:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Cabang tidak ditemukan."})

    old_values = {"code": branch.code, "name": branch.name, "is_active": branch.is_active}
    if payload.get("code"):
        new_code = payload["code"].strip().upper()
        dup = db.scalar(select(Branch).where(Branch.code == new_code, Branch.id != branch_id))
        if dup is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kode cabang sudah digunakan."})
        branch.code = new_code
    if payload.get("name"):
        branch.name = payload["name"].strip()
    if "address" in payload and payload["address"] is not None:
        branch.address = payload["address"].strip() or None
    if "phone" in payload and payload["phone"] is not None:
        branch.phone = payload["phone"].strip() or None
    if "is_active" in payload and payload["is_active"] is not None:
        if branch.is_default and not payload["is_active"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Cabang default tidak dapat dinonaktifkan."})
        branch.is_active = bool(payload["is_active"])

    record_audit(
        db,
        user_id=actor_id,
        branch_id=branch.id,
        action="UPDATE_BRANCH",
        entity_type="branches",
        entity_id=branch.id,
        old_values=old_values,
        new_values={"code": branch.code, "name": branch.name, "is_active": branch.is_active},
    )
    db.commit()
    db.refresh(branch)
    return serialize_branch(branch)


def delete_branch(db: Session, branch_id: int, actor_id: int) -> None:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Cabang tidak ditemukan."})
    if branch.is_default or branch.id == 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Cabang pusat/default tidak dapat dihapus."})

    has_users = db.scalar(select(User.id).where(User.branch_id == branch_id).limit(1))
    has_sales = db.scalar(select(Sale.id).where(Sale.branch_id == branch_id).limit(1))
    has_stock = db.scalar(select(StockCard.id).where(StockCard.branch_id == branch_id).limit(1))
    if has_users or has_sales or has_stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Cabang sudah memiliki data pengguna/transaksi/stok. Nonaktifkan cabang sebagai gantinya."},
        )

    record_audit(
        db,
        user_id=actor_id,
        branch_id=branch.id,
        action="DELETE_BRANCH",
        entity_type="branches",
        entity_id=branch.id,
        old_values={"code": branch.code, "name": branch.name},
    )
    db.delete(branch)
    db.commit()
