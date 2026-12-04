"""Customer deposits routes (`/api/deposits`)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    verify_api_key,
)
from app.modules.deposits.schemas import DepositPayload
from app.modules.deposits.service import create_deposit, delete_deposit, list_deposits, update_deposit

router = APIRouter(prefix="/deposits", tags=["Deposits"], dependencies=[Depends(verify_api_key)])


@router.get("")
def route_get_deposits(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": list_deposits(db, branch_id)}


@router.post("")
def route_create_deposit(
    body: DepositPayload,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    data = create_deposit(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Deposit berhasil dicatat!", "data": data}


@router.put("/{deposit_id}")
def route_update_deposit(
    deposit_id: int,
    body: DepositPayload,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    data = update_deposit(db, deposit_id, body.model_dump(exclude_unset=True), branch_id, current_user)
    return {"success": True, "message": "Deposit berhasil diperbarui!", "data": data}


@router.delete("/{deposit_id}")
def route_delete_deposit(
    deposit_id: int,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    delete_deposit(db, deposit_id, branch_id, current_user)
    return {"success": True, "message": "Deposit berhasil dihapus!"}
