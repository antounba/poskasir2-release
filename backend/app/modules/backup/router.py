"""Backup, restore, and database reset routes (`/api/system/*`)."""

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.modules.backup.service import (
    create_json_backup,
    get_auto_backup_enabled,
    get_backup_download_path,
    get_resettable_tables,
    list_backups,
    reset_database,
    restore_from_file,
    restore_from_upload,
    set_auto_backup_enabled,
)

router = APIRouter(prefix="/system", tags=["Backup & Reset"], dependencies=[Depends(verify_api_key)])


class AutoBackupBody(BaseModel):
    enabled: bool = False


class ResetDatabaseBody(BaseModel):
    excludedTables: list[str] = Field(default_factory=list)
    confirmationText: str = ""


@router.get("/tables")
def route_tables(_: AuthenticatedPrincipal = Depends(require_admin)):
    return {"success": True, **get_resettable_tables()}


@router.get("/backup")
def route_create_backup(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    filename = create_json_backup(db, prefix="backup")
    return {"success": True, "message": "Backup database berhasil dibuat!", "fileName": filename}


@router.get("/backups/list")
def route_list_backups(_: AuthenticatedPrincipal = Depends(require_admin)):
    return {"success": True, "files": list_backups()}


@router.get("/backups/download/{filename}")
def route_download_backup(
    filename: str,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    path = get_backup_download_path(filename)
    return FileResponse(path=str(path), filename=path.name, media_type="application/json")


@router.post("/backups/restore/{filename}")
def route_restore_backup(
    filename: str,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    safety = restore_from_file(db, filename, current_user)
    return {"success": True, "message": "Database berhasil direstore!", "safetyBackup": safety}


@router.post("/backups/upload-restore")
async def route_upload_restore(
    sqlFile: UploadFile = File(...),
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    safety = await restore_from_upload(db, sqlFile, current_user)
    return {"success": True, "message": "Database berhasil direstore dari file!", "safetyBackup": safety}


@router.get("/autobackup")
def route_get_autobackup(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return {"success": True, "enabled": get_auto_backup_enabled(db)}


@router.post("/autobackup")
def route_toggle_autobackup(
    body: AutoBackupBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    set_auto_backup_enabled(db, body.enabled)
    return {"success": True, "message": "Pengaturan auto-backup diperbarui!"}


@router.post("/reset")
def route_reset_database(
    body: ResetDatabaseBody,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    safety = reset_database(
        db,
        confirmation_text=body.confirmationText,
        excluded_tables=body.excludedTables,
        actor=current_user,
    )
    return {"success": True, "message": "Database berhasil direset!", "safetyBackup": safety}
