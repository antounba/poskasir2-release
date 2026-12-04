"""Cashbon management routes (`/api/cashbon/*`)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    verify_api_key,
)
from app.modules.cashbon.schemas import PayAllCashbonRequest, PayCashbonRequest
from app.modules.cashbon.service import (
    get_cashbon_sale_detail,
    get_customer_cashbon_sales,
    get_customers_with_cashbon,
    get_payment_receipt,
    pay_all_customer_cashbon,
    pay_cashbon,
)

router = APIRouter(prefix="/cashbon", tags=["Cashbon"], dependencies=[Depends(verify_api_key)])


@router.get("/customers")
def route_cashbon_customers(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_customers_with_cashbon(db, branch_id)}


@router.get("/customer/{customer_id}/sales")
def route_customer_cashbon_sales(
    customer_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_customer_cashbon_sales(db, customer_id, branch_id)}


@router.get("/sale/{sale_id}")
def route_cashbon_sale_detail(
    sale_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_cashbon_sale_detail(db, sale_id, branch_id)}


@router.post("/pay")
def route_pay_cashbon(
    body: PayCashbonRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    data = pay_cashbon(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Pembayaran cashbon berhasil dicatat!", "data": data}


@router.post("/pay-all")
def route_pay_all_cashbon(
    body: PayAllCashbonRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    res = pay_all_customer_cashbon(db, body.model_dump(), branch_id, current_user)
    if res["already_paid"]:
        return {"success": True, "message": "Seluruh cashbon pelanggan sudah lunas.", "settled_sales": []}
    return {"success": True, "message": "Pelunasan cashbon berhasil!", "data": res["data"]}


@router.get("/receipt/{payment_id}")
def route_cashbon_receipt(
    payment_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_payment_receipt(db, payment_id, branch_id)}
