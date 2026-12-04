"""Customers CRUD routes (`/api/customers`)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, verify_api_key
from app.modules.customers.schemas import CustomerPayload
from app.modules.customers.service import create_customer, delete_customer, list_customers, update_customer

router = APIRouter(prefix="/customers", tags=["Customers"], dependencies=[Depends(verify_api_key)])


@router.get("")
def get_customers(_: AuthenticatedPrincipal = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"success": True, "data": list_customers(db)}


@router.post("")
def post_customer(
    body: CustomerPayload,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    new_id = create_customer(db, body.model_dump())
    return {"success": True, "message": "Pelanggan berhasil ditambahkan!", "id": new_id}


@router.put("/{customer_id}")
def put_customer(
    customer_id: int,
    body: CustomerPayload,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    update_customer(db, customer_id, body.model_dump(exclude_unset=True))
    return {"success": True, "message": "Data pelanggan berhasil diperbarui!"}


@router.delete("/{customer_id}")
def remove_customer(
    customer_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    delete_customer(db, customer_id)
    return {"success": True, "message": "Pelanggan berhasil dihapus!"}
