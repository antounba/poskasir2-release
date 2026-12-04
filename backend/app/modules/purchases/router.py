"""Purchases routes (`/api/purchases/*`)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    require_admin,
    verify_api_key,
)
from app.models.core_models import Supplier
from app.modules.purchases.schemas import PurchasePayload
from app.modules.purchases.service import (
    create_purchase,
    delete_purchase,
    get_purchase_by_id,
    list_purchases,
    update_purchase,
)

router = APIRouter(prefix="/purchases", tags=["Purchases"], dependencies=[Depends(verify_api_key)])


@router.get("")
def route_get_purchases(
    startDate: str | None = Query(default=None),
    endDate: str | None = Query(default=None),
    _: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": list_purchases(db, branch_id, start_date=startDate, end_date=endDate)}


@router.get("/suppliers")
def route_purchase_suppliers(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(Supplier).order_by(Supplier.nama.asc())).all()
    return {
        "success": True,
        "data": [{"id": r.id, "nama": r.nama, "telepon": r.telepon or "", "alamat": r.alamat or ""} for r in rows],
    }


@router.get("/{purchase_id}")
def route_get_purchase_detail(
    purchase_id: int,
    _: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_purchase_by_id(db, purchase_id, branch_id)}


@router.post("")
def route_create_purchase(
    body: PurchasePayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    inv = create_purchase(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Pembelian berhasil disimpan!", "invoice_no": inv}


@router.put("/{purchase_id}")
def route_update_purchase(
    purchase_id: int,
    body: PurchasePayload,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    inv = update_purchase(db, purchase_id, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Pembelian berhasil diperbarui!", "invoice_no": inv}


@router.delete("/{purchase_id}")
def route_delete_purchase(
    purchase_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    delete_purchase(db, purchase_id, branch_id, current_user)
    return {"success": True, "message": "Data pembelian berhasil dihapus!"}
