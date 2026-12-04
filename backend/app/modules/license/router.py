"""License status, activation, and online sync routes (`/api/license/*`)."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.modules.license.service import activate_license, evaluate_license_state, sync_online_license

router = APIRouter(prefix="/license", tags=["License"], dependencies=[Depends(verify_api_key)])


class ActivateLicenseBody(BaseModel):
    license_key: str = ""


@router.get("/status")
def route_license_status(db: Session = Depends(get_db)):
    return {"success": True, "data": evaluate_license_state(db)}


@router.post("/activate")
async def route_activate_license(
    body: ActivateLicenseBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    state = await activate_license(db, body.license_key)
    return {"success": True, "message": "Lisensi berhasil diaktifkan!", "data": state}


@router.post("/sync")
async def route_sync_license(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    state = await sync_online_license(db)
    return {"success": True, "message": "Status lisensi berhasil disinkronkan.", "data": state}
