"""Menu access routes (`/api/system/menu-access`)."""

from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.modules.menu_access.service import get_menu_access_map, save_menu_access_map

router = APIRouter(prefix="/system", tags=["Menu Access"], dependencies=[Depends(verify_api_key)])


class MenuAccessSaveRequest(BaseModel):
    data: Any = None


@router.get("/menu-access")
def route_get_menu_access(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_menu_access_map(db)}


@router.post("/menu-access")
def route_save_menu_access(
    body: MenuAccessSaveRequest,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    normalized = save_menu_access_map(db, body.model_dump(), current_user)
    return {"success": True, "message": "Hak akses menu berhasil disimpan!", "data": normalized}
