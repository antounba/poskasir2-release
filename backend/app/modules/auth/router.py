"""Authentication routes (`/api/auth/*`) and admin password verification (`/api/sales/verify-admin`)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import enforce_rate_limit, get_current_user, verify_api_key
from app.modules.auth.schemas import LoginPinRequest, LoginRequest, PinStatusRequest, SetPinRequest, VerifyAdminRequest
from app.modules.auth.service import (
    get_pin_statuses,
    login_with_password,
    login_with_pin,
    set_user_pin,
    verify_admin_password,
)

auth_router = APIRouter(prefix="/auth", tags=["Auth"])
verify_admin_router = APIRouter(prefix="/sales", tags=["Auth"], dependencies=[Depends(verify_api_key)])


@auth_router.post("/login", dependencies=[Depends(enforce_rate_limit("auth_login", 15, 60))])
def post_login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    data = login_with_password(
        db,
        username=body.username,
        password=body.password,
        pin=body.pin if body.pin is not None else body.newPinInput,
        ip_address=request.client.host if request.client else None,
    )
    return {"success": True, "message": "Login berhasil!", "data": data}


@auth_router.post("/set-pin", dependencies=[Depends(enforce_rate_limit("auth_set_pin", 10, 60))])
def post_set_pin(body: SetPinRequest, request: Request, db: Session = Depends(get_db)):
    set_user_pin(
        db,
        username=body.username,
        password=body.password,
        pin=body.pin,
        ip_address=request.client.host if request.client else None,
    )
    return {"success": True, "message": "PIN berhasil diperbarui!"}


@auth_router.post("/login-pin", dependencies=[Depends(enforce_rate_limit("auth_login_pin", 10, 60))])
def post_login_pin(body: LoginPinRequest, request: Request, db: Session = Depends(get_db)):
    data = login_with_pin(
        db,
        username=body.username,
        pin=body.pin,
        ip_address=request.client.host if request.client else None,
    )
    return {"success": True, "message": "Login PIN berhasil!", "data": data}


@auth_router.post("/pin-status", dependencies=[Depends(enforce_rate_limit("auth_pin_status", 30, 60))])
def post_pin_status(body: PinStatusRequest, db: Session = Depends(get_db)):
    return {"success": True, "data": get_pin_statuses(db, body.usernames)}


@verify_admin_router.post(
    "/verify-admin",
    dependencies=[Depends(get_current_user), Depends(enforce_rate_limit("verify_admin", 12, 60))],
)
def post_verify_admin(body: VerifyAdminRequest, db: Session = Depends(get_db)):
    verify_admin_password(db, body.password)
    return {"success": True, "message": "Password admin terverifikasi."}
