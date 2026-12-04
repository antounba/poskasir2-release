"""Store settings routes (`/api/settings`)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.modules.settings.service import get_public_store_settings, get_store_settings, update_store_settings

router = APIRouter(prefix="/settings", tags=["Settings"], dependencies=[Depends(verify_api_key)])


@router.get("/public")
def get_public_settings_route(db: Session = Depends(get_db)):
    return {"success": True, "data": get_public_store_settings(db)}


@router.get("")
def get_settings_route(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_store_settings(db)}


@router.put("")
async def put_settings_route(
    request: Request,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    await update_store_settings(db, request, current_user)
    return {"success": True, "message": "Pengaturan toko berhasil disimpan!"}
