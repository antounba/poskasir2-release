"""System version check, SSRF-protected update config/apply, port check, and migrations."""

from datetime import datetime, timezone
import hashlib
import io
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable
from urllib.parse import urlparse
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.integration_models import AppUpdateConfig
from app.modules.backup.service import create_json_backup

logger = logging.getLogger("poskasir.updates")

router = APIRouter(prefix="/system", tags=["Updates"], dependencies=[Depends(verify_api_key)])

ALLOWED_UPDATE_HOSTS = {
    "github.com",
    "raw.githubusercontent.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}

_BACKEND_PROTECTED_DIRS = {".venv", "venv", "uploads", "backups", "logs", "__pycache__", ".pytest_cache", ".git"}
_BACKEND_PROTECTED_EXTS = {".db", ".sqlite", ".sqlite3", ".log"}
_FRONTEND_PROTECTED_FILES = {"config.js", ".user.ini", ".htaccess"}


class UpdateConfigBody(BaseModel):
    manifest_url: str | None = None
    github_repo: str | None = None
    frontend_dist_path: str | None = None


class ApplyUpdateBody(BaseModel):
    mode: str = "zip"
    download_url: str | None = None
    sha256: str | None = None
    frontend_dist_path: str | None = None
    skip_frontend_build: bool = False


def _get_app_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _get_backend_dir() -> Path:
    return _get_app_root() / "backend"


def _get_default_dist_dir() -> Path:
    return _get_app_root() / "pos-app" / "dist"


def _version_tuple(ver: str) -> tuple[int, ...]:
    cleaned = str(ver or "").strip().lstrip("vV")
    core = cleaned.split("-", 1)[0]
    nums = [int(part) for part in re.findall(r"\d+", core)]
    if not nums:
        return (0, 0, 0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _is_newer_version(latest: str, current: str) -> bool:
    return _version_tuple(latest) > _version_tuple(current)


def _validate_update_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").lower()
    allowed = hostname in ALLOWED_UPDATE_HOSTS or hostname.endswith(".githubusercontent.com")
    if parsed.scheme != "https" or not hostname or not allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "URL update hanya diizinkan dari host GitHub HTTPS resmi."},
        )
    return cleaned


def _ensure_update_config(db: Session) -> AppUpdateConfig:
    settings = get_settings()
    default_repo = (settings.GITHUB_REPO or "antounba/poskasir2-release").strip()
    default_manifest = (
        settings.UPDATE_MANIFEST_URL or f"https://raw.githubusercontent.com/{default_repo}/main/manifest.json"
    ).strip()
    default_dist = str(_get_default_dist_dir())

    row = db.get(AppUpdateConfig, 1)
    if row is None:
        row = AppUpdateConfig(
            id=1,
            github_repo=default_repo,
            manifest_url=default_manifest,
            frontend_dist_path=default_dist,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    changed = False
    repo_val = (row.github_repo or "").strip()
    if not repo_val or repo_val.lower().endswith("/poskasir-release") or repo_val.lower() == "poskasir-release":
        row.github_repo = default_repo
        changed = True

    manifest_val = (row.manifest_url or "").strip()
    if not manifest_val or "/poskasir-release/" in manifest_val.lower():
        row.manifest_url = default_manifest
        changed = True

    dist_val = (row.frontend_dist_path or "").strip()
    dist_lower = dist_val.lower()
    is_v1_dist = "\\poskasir\\pos-app" in dist_lower or "/poskasir/pos-app" in dist_lower
    dist_path = Path(dist_val) if dist_val else None
    is_stale_internal_dist = bool(
        dist_path
        and dist_path.name.lower() == "dist"
        and dist_path.parent.name.lower() == "pos-app"
        and dist_path.resolve(strict=False) != _get_default_dist_dir().resolve(strict=False)
    )
    needs_dist_heal = (
        not dist_val
        or is_v1_dist
        or is_stale_internal_dist
        or (os.name != "nt" and "\\" in dist_val)
        or not Path(dist_val).exists()
    )
    if needs_dist_heal and dist_val != default_dist:
        row.frontend_dist_path = default_dist
        changed = True

    if changed:
        db.commit()
        db.refresh(row)
    return row


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_protected_backend_rel(rel: Path) -> bool:
    if not rel.parts:
        return False
    if rel.parts[0] in _BACKEND_PROTECTED_DIRS or "__pycache__" in rel.parts:
        return True
    name = rel.name
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    return rel.suffix.lower() in _BACKEND_PROTECTED_EXTS


def _is_protected_dist_rel(rel: Path) -> bool:
    return rel.name in _FRONTEND_PROTECTED_FILES


def _is_protected_deploy_rel(rel: Path) -> bool:
    return rel.name.startswith("generated-") and rel.name.endswith(".conf")


def _copy_tree_safe(
    src_dir: Path,
    dest_dir: Path,
    skip_predicate: Callable[[Path], bool] | None = None,
    ignore_names_on_perm_error: set[str] | None = None,
) -> tuple[int, list[str]]:
    if not src_dir.is_dir():
        return 0, []
    updated = 0
    warnings: list[str] = []
    dest_dir.mkdir(parents=True, exist_ok=True)
    for src_item in src_dir.rglob("*"):
        rel = src_item.relative_to(src_dir)
        if skip_predicate and skip_predicate(rel):
            continue
        dest_item = dest_dir / rel
        if src_item.is_dir():
            dest_item.mkdir(parents=True, exist_ok=True)
            continue
        dest_item.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(src_item, dest_item)
            updated += 1
        except PermissionError:
            if ignore_names_on_perm_error and src_item.name in ignore_names_on_perm_error:
                warnings.append(f"Lewati file terproteksi: {dest_item}")
            else:
                raise
    return updated, warnings


def _detect_zip_payload_root(tmp_path: Path) -> Path:
    if (tmp_path / "backend").is_dir() or (tmp_path / "pos-app").is_dir():
        return tmp_path
    subdirs = [p for p in tmp_path.iterdir() if p.is_dir()]
    if len(subdirs) == 1:
        candidate = subdirs[0]
        if (candidate / "backend").is_dir() or (candidate / "pos-app").is_dir():
            return candidate
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"success": False, "message": "Struktur arsip ZIP update tidak dikenali (folder backend/pos-app tidak ada)."},
    )


def _apply_zip_bytes(
    zip_bytes: bytes,
    app_root: Path,
    frontend_dist_dir: Path,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    if expected_sha256:
        actual_hash = hashlib.sha256(zip_bytes).hexdigest().lower()
        if actual_hash != expected_sha256.strip().lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "Checksum SHA-256 paket update tidak cocok!"},
            )

    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "File arsip ZIP rusak atau tidak valid."},
        ) from exc

    with zf_ctx as zf, tempfile.TemporaryDirectory(prefix="poskasir_upd_") as tmp_dir:
        tmp_path = Path(tmp_dir).resolve()
        for member in zf.infolist():
            norm_name = member.filename.replace("\\", "/")
            if not norm_name or norm_name.startswith("/"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"success": False, "message": "Arsip ZIP tidak valid (path absolut terdeteksi)."},
                )
            target_path = (tmp_path / norm_name).resolve()
            if not target_path.is_relative_to(tmp_path):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"success": False, "message": "Arsip ZIP tidak valid (path traversal terdeteksi)."},
                )
            if member.is_dir() or norm_name.endswith("/"):
                target_path.mkdir(parents=True, exist_ok=True)
            else:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_fp, open(target_path, "wb") as dst_fp:
                    shutil.copyfileobj(src_fp, dst_fp)

        payload_root = _detect_zip_payload_root(tmp_path)
        backend_dir = app_root / "backend"
        req_before = _sha256_file(backend_dir / "requirements.txt")

        files_updated = 0
        warnings: list[str] = []

        if (payload_root / "backend").is_dir():
            cnt, w = _copy_tree_safe(payload_root / "backend", backend_dir, skip_predicate=_is_protected_backend_rel)
            files_updated += cnt
            warnings.extend(w)

        if (payload_root / "pos-app" / "dist").is_dir():
            cnt, w = _copy_tree_safe(
                payload_root / "pos-app" / "dist",
                frontend_dist_dir,
                skip_predicate=_is_protected_dist_rel,
                ignore_names_on_perm_error={".user.ini"},
            )
            files_updated += cnt
            warnings.extend(w)

        for optional_name, predicate in (("deploy", _is_protected_deploy_rel), ("pos-print-agent", None)):
            src_opt = payload_root / optional_name
            if src_opt.is_dir():
                try:
                    cnt, w = _copy_tree_safe(src_opt, app_root / optional_name, skip_predicate=predicate)
                    files_updated += cnt
                    warnings.extend(w)
                except PermissionError:
                    warnings.append(f"Folder {optional_name}/ dilewati karena tidak memiliki izin tulis.")

        src_index_php = payload_root / "index.php"
        if src_index_php.is_file():
            try:
                shutil.copy2(src_index_php, app_root / "index.php")
                files_updated += 1
            except PermissionError:
                warnings.append("File index.php dilewati karena tidak memiliki izin tulis.")

        req_after = _sha256_file(backend_dir / "requirements.txt")
        return {
            "files_updated": files_updated,
            "requirements_changed": req_before != req_after,
            "warnings": warnings,
        }


def _run_alembic_upgrade(backend_dir: Path) -> tuple[bool, str, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        return False, output, ""

    cur_proc = subprocess.run(
        [sys.executable, "-m", "alembic", "current"],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        timeout=30,
    )
    rev = (cur_proc.stdout or "").strip().splitlines()[-1] if (cur_proc.stdout or "").strip() else "head"
    return True, output, f"{rev[:64]} ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})"


def _schedule_restart() -> bool:
    if get_settings().APP_ENV.lower() == "test":
        return False

    sig = signal.SIGINT if os.name != "nt" else signal.SIGTERM

    def _trigger() -> None:
        try:
            os.kill(os.getpid(), sig)
        except Exception as exc:  # pragma: no cover - shutdown hook
            logger.warning("Gagal mengirim sinyal restart: %s", exc)

    def _force_exit() -> None:
        # Pastikan proses benar-benar keluar agar systemd (Restart=always) memuat kode baru
        # meskipun koneksi SSE /api/qris/stream masih terbuka.
        os._exit(0)  # pragma: no cover - shutdown fallback

    timer = threading.Timer(1.5, _trigger)
    timer.daemon = True
    timer.start()

    # Fallback paksa keluar 3 detik setelah sinyal graceful agar tidak tersangkut SSE
    force_timer = threading.Timer(4.5, _force_exit)
    force_timer.daemon = True
    force_timer.start()
    return True


def _resolve_frontend_dist_dir(requested_path: str | None, cfg: AppUpdateConfig) -> Path:
    default_dist = _get_default_dist_dir()
    candidate = (requested_path or cfg.frontend_dist_path or "").strip()
    if not candidate:
        return default_dist
    if os.name != "nt" and "\\" in candidate:
        return default_dist
    return Path(candidate)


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
    apk_url = ""
    apk_version = ""
    apk_filename = ""
    apk_sha256 = ""
    check_error = None

    if check == "1" and cfg.manifest_url:
        try:
            _validate_update_url(cfg.manifest_url)
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(cfg.manifest_url)
                if resp.status_code == 200:
                    manifest = resp.json()
                    latest_version = str(manifest.get("latest_version") or manifest.get("version") or latest_version)
                    has_update = _is_newer_version(latest_version, settings.APP_VERSION)
                    release_notes = str(manifest.get("release_notes") or manifest.get("notes") or "")
                    download_url = str(manifest.get("download_url") or "")
                    sha256 = str(manifest.get("sha256") or "")
                    apk_url = str(manifest.get("apk_url") or "")
                    apk_version = str(manifest.get("apk_version") or (latest_version if apk_url else ""))
                    apk_filename = str(manifest.get("apk_filename") or "")
                    apk_sha256 = str(manifest.get("apk_sha256") or "")
                else:
                    check_error = f"Manifest merespons HTTP {resp.status_code}"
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
        "apkUrl": apk_url,
        "apkVersion": apk_version,
        "apkFilename": apk_filename,
        "apkSha256": apk_sha256,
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


def _git_pull(app_root: Path) -> tuple[bool, str]:
    try:
        git_proc = subprocess.run(
            ["git", "-c", f"safe.directory={app_root}", "pull", "--ff-only"],
            cwd=str(app_root),
            capture_output=True,
            text=True,
            timeout=120,
        )
        msg = (git_proc.stderr or git_proc.stdout or "").strip()
        return git_proc.returncode == 0, msg or "git pull selesai"
    except Exception as exc:
        return False, str(exc)


@router.post("/apply-update")
def route_apply_update(
    body: ApplyUpdateBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if body.mode not in {"git", "zip"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Mode update harus 'git' atau 'zip'."},
        )

    cfg = _ensure_update_config(db)
    app_root = _get_app_root()
    backend_dir = _get_backend_dir()
    frontend_dist_dir = _resolve_frontend_dist_dir(body.frontend_dist_path, cfg)

    safety = create_json_backup(db, prefix="pre-update")
    files_updated = 0
    requirements_changed = False
    warnings: list[str] = []
    req_before = _sha256_file(backend_dir / "requirements.txt")
    used_git = False

    if body.mode == "zip" and (app_root / ".git").is_dir():
        ok_git, git_msg = _git_pull(app_root)
        if ok_git:
            used_git = True
        else:
            warnings.append(f"git pull gagal ({git_msg}), beralih ke paket ZIP.")

    if body.mode == "zip" and not used_git:
        download_url = (body.download_url or "").strip()
        expected_sha256 = (body.sha256 or "").strip() or None

        if not download_url:
            if not cfg.manifest_url:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"success": False, "message": "URL manifest update belum dikonfigurasi."},
                )
            _validate_update_url(cfg.manifest_url)
            with httpx.Client(timeout=15.0) as client:
                m_resp = client.get(cfg.manifest_url)
            if m_resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail={"success": False, "message": f"Gagal mengambil manifest rilis (HTTP {m_resp.status_code})."},
                )
            manifest = m_resp.json()
            download_url = str(manifest.get("download_url") or "").strip()
            if not expected_sha256 and manifest.get("sha256"):
                expected_sha256 = str(manifest.get("sha256")).strip()

        if not download_url:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "URL paket ZIP tidak ditemukan di manifest."},
            )
        _validate_update_url(download_url)

        with httpx.Client(timeout=120.0, follow_redirects=True) as client:
            zip_resp = client.get(download_url)
        _validate_update_url(str(zip_resp.url))
        if zip_resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={"success": False, "message": f"Gagal mengunduh paket ZIP rilis (HTTP {zip_resp.status_code})."},
            )

        zip_result = _apply_zip_bytes(zip_resp.content, app_root, frontend_dist_dir, expected_sha256)
        files_updated = zip_result["files_updated"]
        requirements_changed = zip_result["requirements_changed"]
        warnings.extend(zip_result["warnings"])
    elif body.mode == "git":
        if not (app_root / ".git").exists():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "Folder aplikasi tidak menggunakan Git. Gunakan mode update Paket Rilis Resmi (ZIP)."},
            )
        ok_git, git_msg = _git_pull(app_root)
        if not ok_git:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"success": False, "message": f"git pull gagal: {git_msg}", "safetyBackup": safety},
            )
        used_git = True

    if used_git:
        requirements_changed = req_before != _sha256_file(backend_dir / "requirements.txt")

    if requirements_changed:
        try:
            pip_proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", "requirements.txt", "--quiet"],
                cwd=str(backend_dir),
                capture_output=True,
                text=True,
                timeout=180,
            )
            if pip_proc.returncode != 0:
                warnings.append("Update dependency pip mengembalikan warning; cek log backend bila perlu.")
        except Exception as exc:
            logger.warning("pip install saat update gagal: %s", exc)
            warnings.append(f"Instalasi dependency baru dilewati: {exc}")

    ok_mig, mig_out, rev_summary = _run_alembic_upgrade(backend_dir)
    if not ok_mig:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "success": False,
                "message": f"File diperbarui, namun migrasi Alembic gagal: {mig_out}",
                "safetyBackup": safety,
            },
        )

    cfg.last_migration = rev_summary
    db.commit()
    restarting = _schedule_restart()

    return {
        "success": True,
        "message": "Update berhasil diterapkan dan migrasi database selesai! Server akan restart otomatis...",
        "restarting": restarting,
        "safetyBackup": safety,
        "migrationsApplied": 1,
        "filesUpdated": files_updated,
        "warnings": warnings,
    }


@router.post("/run-migrations")
def route_run_migrations(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cfg = _ensure_update_config(db)
    ok_mig, mig_out, rev_summary = _run_alembic_upgrade(_get_backend_dir())
    if not ok_mig:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"success": False, "message": f"Migrasi Alembic gagal: {mig_out}"},
        )
    cfg.last_migration = rev_summary
    db.commit()
    return {
        "success": True,
        "message": "Migrasi Alembic (alembic upgrade head) selesai dijalankan.",
        "applied": 1,
        "skipped": 0,
        "totalFiles": 1,
        "lastMigration": cfg.last_migration,
        "output": mig_out,
    }
