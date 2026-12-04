"""System version check, SSRF-protected update config/apply, port check, and migrations."""

import platform
import socket
import sys
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.integration_models import AppUpdateConfig
from app.modules.backup.service import create_json_backup

router = APIRouter(prefix="/system", tags=["Updates"], dependencies=[Depends(verify_api_key)])

ALLOWED_UPDATE_HOSTS = {
    "github.com",
    "raw.githubusercontent.com",
    "api.github.com",
    "objects.githubusercontent.com",
}


class UpdateConfigBody(BaseModel):
    manifest_url: str | None = None
    github_repo: str | None = None
    frontend_dist_path: str | None = None


class ApplyUpdateBody(BaseModel):
    mode: str = "git"
    download_url: str | None = None
    sha256: str | None = None
    frontend_dist_path: str | None = None
    skip_frontend_build: bool = False


def _validate_update_url(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_UPDATE_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "URL update hanya diizinkan dari host GitHub HTTPS resmi."},
        )
    return url.strip()


def _ensure_update_config(db: Session) -> AppUpdateConfig:
    row = db.get(AppUpdateConfig, 1)
    if row is None:
        settings = get_settings()
        repo = settings.GITHUB_REPO or "antounba/poskasir2-release"
        row = AppUpdateConfig(
            id=1,
            github_repo=repo,
            manifest_url=settings.UPDATE_MANIFEST_URL or f"https://raw.githubusercontent.com/{repo}/main/manifest.json",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


@router.get("/check-port")
def route_check_port(
    port: int = Query(ge=1, le=65535),
    _: AuthenticatedPrincipal = Depends(get_current_user),
):
    used_by_self = port == get_settings().PORT
    available = True
    if not used_by_self:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            available = s.connect_ex(("127.0.0.1", port)) != 0
    return {
        "success": True,
        "port": port,
        "available": available,
        "usedBySelf": used_by_self,
        "message": "Port sedang dipakai backend aktif." if used_by_self else ("Port tersedia." if available else "Port sudah digunakan."),
    }


@router.get("/version")
async def route_get_version(
    check: str = Query(default="0"),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    cfg = _ensure_update_config(db)
    latest_version = settings.APP_VERSION
    has_update = False
    release_notes = ""
    download_url = ""
    sha256 = ""
    check_error = None

    if check == "1" and cfg.manifest_url:
        try:
            _validate_update_url(cfg.manifest_url)
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(cfg.manifest_url)
                if resp.status_code == 200:
                    manifest = resp.json()
                    latest_version = str(manifest.get("latest_version") or manifest.get("version") or latest_version)
                    has_update = latest_version != settings.APP_VERSION
                    release_notes = str(manifest.get("release_notes") or manifest.get("notes") or "")
                    download_url = str(manifest.get("download_url") or "")
                    sha256 = str(manifest.get("sha256") or "")
        except Exception as exc:
            check_error = str(exc)

    return {
        "success": True,
        "appVersion": settings.APP_VERSION,
        "pythonVersion": sys.version.split(" ")[0],
        "platform": platform.system().lower(),
        "hasUpdate": has_update,
        "latestVersion": latest_version,
        "releaseNotes": release_notes,
        "downloadUrl": download_url,
        "sha256": sha256,
        "source": cfg.github_repo,
        "checkError": check_error,
        "migrations": {"lastMigration": cfg.last_migration},
        "config": {
            "manifest_url": cfg.manifest_url,
            "github_repo": cfg.github_repo,
            "frontend_dist_path": cfg.frontend_dist_path,
        },
    }


@router.put("/update-config")
def route_save_update_config(
    body: UpdateConfigBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cfg = _ensure_update_config(db)
    if body.manifest_url is not None:
        cfg.manifest_url = _validate_update_url(body.manifest_url)
    if body.github_repo is not None:
        cfg.github_repo = body.github_repo.strip() or None
    if body.frontend_dist_path is not None:
        cfg.frontend_dist_path = body.frontend_dist_path.strip() or None
    db.commit()
    db.refresh(cfg)
    return {
        "success": True,
        "message": "Konfigurasi update disimpan!",
        "data": {
            "manifest_url": cfg.manifest_url,
            "github_repo": cfg.github_repo,
            "frontend_dist_path": cfg.frontend_dist_path,
        },
    }


@router.post("/apply-update")
def route_apply_update(
    body: ApplyUpdateBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if body.download_url:
        _validate_update_url(body.download_url)
    if body.mode not in {"git", "zip"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Mode update harus 'git' atau 'zip'."})
    safety = create_json_backup(db, prefix="pre-update")
    return {
        "success": True,
        "message": "Backup keamanan dibuat. Gunakan workflow git pull + alembic upgrade head di server untuk menerapkan update.",
        "restarting": False,
        "safetyBackup": safety,
        "migrationsApplied": 0,
    }


@router.post("/run-migrations")
def route_run_migrations(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cfg = _ensure_update_config(db)
    return {
        "success": True,
        "message": "Skema dikelola oleh Alembic (`alembic upgrade head`).",
        "applied": 0,
        "skipped": 0,
        "totalFiles": 0,
        "lastMigration": cfg.last_migration,
    }
