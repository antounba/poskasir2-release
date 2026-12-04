"""Google Drive backup routes (`/api/system/google-drive/*`)."""

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.modules.google_drive.service import (
    backup_now_to_drive,
    create_connect_url,
    get_google_drive_status,
    handle_oauth_callback,
    save_drive_config,
    save_oauth_config,
)

google_drive_public_router = APIRouter(prefix="/system/google-drive", tags=["Google Drive"])
google_drive_router = APIRouter(prefix="/system/google-drive", tags=["Google Drive"], dependencies=[Depends(verify_api_key)])


class OAuthConfigBody(BaseModel):
    clientId: str | None = None
    clientSecret: str | None = None
    redirectUri: str | None = None
    frontendUrl: str | None = None
    encryptionKey: str | None = None


class DriveConfigBody(BaseModel):
    enabled: bool = False
    folderId: str | None = None


@google_drive_public_router.get("/callback")
async def route_google_callback(
    state: str | None = Query(default=None),
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    redirect_to = await handle_oauth_callback(db, state=state, code=code, error=error)
    return RedirectResponse(url=redirect_to, status_code=302)


@google_drive_router.get("/status")
def route_drive_status(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, **get_google_drive_status(db)}


@google_drive_router.put("/oauth-config")
def route_save_oauth_config(
    body: OAuthConfigBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    save_oauth_config(db, body.model_dump(exclude_unset=True))
    return {"success": True, "message": "Konfigurasi OAuth Google Drive disimpan!"}


@google_drive_router.post("/connect")
def route_drive_connect(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, "authorizationUrl": create_connect_url(db)}


@google_drive_router.post("/config")
def route_save_drive_config(
    body: DriveConfigBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    save_drive_config(db, enabled=body.enabled, folder_id=body.folderId)
    return {"success": True, "message": "Pengaturan backup Google Drive disimpan!"}


@google_drive_router.post("/backup")
async def route_backup_drive_now(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    res = await backup_now_to_drive(db)
    return {"success": True, "message": "Backup berhasil diunggah ke Google Drive!", **res}
