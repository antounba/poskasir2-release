"""User management routes (`/api/users/*`)."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.modules.users.schemas import ChangeOwnPasswordRequest, ResetPasswordRequest, UserCreate, UserUpdate
from app.modules.users.service import (
    change_own_password,
    create_user,
    delete_user,
    list_users,
    reset_user_password,
    update_user,
)

router = APIRouter(prefix="/users", tags=["Users"], dependencies=[Depends(verify_api_key)])


@router.get("")
def get_users(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": list_users(db)}


@router.post("")
def post_user(
    body: UserCreate,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    create_user(db, body.model_dump(), current_user)
    return {"success": True, "message": "User berhasil ditambahkan!"}


@router.post("/change-own-password")
def post_change_own_password(
    body: ChangeOwnPasswordRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    change_own_password(db, body.model_dump(), current_user)
    return {"success": True, "message": "Password Anda berhasil diperbarui!"}


@router.put("/{user_id}")
def put_user(
    user_id: int,
    body: UserUpdate,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    update_user(db, user_id, body.model_dump(), current_user)
    return {"success": True, "message": "Data user berhasil diperbarui!"}


@router.post("/{user_id}/reset-password")
def post_reset_password(
    user_id: int,
    body: ResetPasswordRequest,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    reset_user_password(db, user_id, body.newPassword, current_user)
    return {"success": True, "message": "Password user berhasil direset!"}


@router.delete("/{user_id}")
def remove_user(
    user_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    delete_user(db, user_id, current_user)
    return {"success": True, "message": "User berhasil dihapus!"}
