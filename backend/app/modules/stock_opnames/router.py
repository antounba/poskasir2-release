"""Stock opnames & stock card history routes (`/api/stock-opnames/*`)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    verify_api_key,
)
from app.modules.stock_opnames.schemas import AdjustStockRequest, BatchAdjustRequest, MinStockUpdate
from app.modules.stock_opnames.service import (
    adjust_batch_stock,
    adjust_single_stock,
    get_stock_card_history,
    update_product_min_stock,
)

router = APIRouter(prefix="/stock-opnames", tags=["Stock Opnames"], dependencies=[Depends(verify_api_key)])


@router.post("/adjust")
def post_adjust_stock(
    body: AdjustStockRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    saldo = adjust_single_stock(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Stok berhasil disesuaikan!", "saldo_stok": saldo}


@router.post("/adjust-batch")
def post_adjust_batch(
    body: BatchAdjustRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    results = adjust_batch_stock(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": f"{len(results)} produk berhasil disesuaikan!", "data": results}


@router.get("/cards/{product_id}")
def get_cards(
    product_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_stock_card_history(db, product_id, branch_id)}


@router.put("/threshold/{product_id}")
def put_threshold(
    product_id: int,
    body: MinStockUpdate,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    val = update_product_min_stock(db, product_id, body.stok_minimal)
    return {"success": True, "message": "Batas stok minimal berhasil diperbarui!", "stok_minimal": val}
