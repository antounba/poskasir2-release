"""Sales routes (`/api/sales/*`) — static subpaths ordered before `/{sale_id}`."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    verify_api_key,
)
from app.modules.sales.schemas import PaymentStatusUpdateRequest, SaleCreateRequest, SaleUpdateRequest
from app.modules.sales.service import (
    create_sale,
    delete_sale,
    generate_next_invoice,
    get_pending_sales,
    get_sale_details,
    get_sales_history,
    get_single_sale,
    update_payment_status,
    update_sale,
)

router = APIRouter(prefix="/sales", tags=["Sales"], dependencies=[Depends(verify_api_key)])


@router.get("/next-invoice")
def route_next_invoice(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "next_no_faktur": generate_next_invoice(db, branch_id)}


@router.get("/pending")
def route_pending_sales(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_pending_sales(db, branch_id)}


@router.get("")
def route_sales_history(
    date: str | None = Query(default=None),
    startDate: str | None = Query(default=None),
    endDate: str | None = Query(default=None),
    user_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    rows = get_sales_history(
        db,
        branch_id=branch_id,
        date_filter=date,
        start_date=startDate,
        end_date=endDate,
        user_id=user_id,
        status_filter=status,
    )
    return {"success": True, "data": rows}


@router.post("")
def route_create_sale(
    body: SaleCreateRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    res = create_sale(db, body.model_dump(), branch_id, current_user)
    return {
        "success": True,
        "message": "Transaksi penjualan berhasil disimpan!",
        "saleId": res["saleId"],
        "no_faktur": res["no_faktur"],
        "data": res["data"],
    }


@router.get("/{sale_id}/details")
def route_sale_details(
    sale_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_sale_details(db, sale_id, branch_id)}


@router.put("/{sale_id}/payment-status")
@router.patch("/{sale_id}/payment-status")
def route_update_payment_status(
    sale_id: int,
    body: PaymentStatusUpdateRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    data = update_payment_status(db, sale_id, body.model_dump(exclude_unset=True), branch_id, current_user)
    return {"success": True, "message": "Status pembayaran berhasil diperbarui!", "data": data}


@router.get("/{sale_id}")
def route_get_sale(
    sale_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_single_sale(db, sale_id, branch_id)}


@router.put("/{sale_id}")
def route_update_sale(
    sale_id: int,
    body: SaleUpdateRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    update_sale(db, sale_id, body.model_dump(exclude_unset=True), branch_id, current_user)
    return {"success": True, "message": "Transaksi penjualan berhasil diperbarui!"}


@router.delete("/{sale_id}")
def route_delete_sale(
    sale_id: int,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    delete_sale(db, sale_id, branch_id, current_user)
    return {"success": True, "message": "Transaksi/Antrian dihapus"}
