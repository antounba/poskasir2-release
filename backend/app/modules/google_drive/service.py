"""Google Drive OAuth2, AES-256-GCM token encryption, and multipart backup upload."""

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
import secrets
import time
from typing import Any
from urllib.parse import urlencode

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException, status
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.core_models import Setting
from app.modules.backup.service import create_json_backup

_OAUTH_STATES: dict[str, float] = {}


def _get_setting_row(db: Session) -> Setting:
    row = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    if row is None:
        row = Setting(branch_id=1)
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _aes_key(db: Session) -> bytes:
    row = _get_setting_row(db)
    raw = (row.google_token_encryption_key or get_settings().GOOGLE_TOKEN_ENCRYPTION_KEY or get_settings().JWT_SECRET or "poskasir-gdrive-dev").strip()
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_refresh_token(db: Session, token: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(_aes_key(db)).encrypt(nonce, token.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_refresh_token(db: Session, encrypted: str) -> str:
    raw = base64.urlsafe_b64decode(encrypted.encode("ascii"))
    nonce, ct = raw[:12], raw[12:]
    return AESGCM(_aes_key(db)).decrypt(nonce, ct, None).decode("utf-8")


def _oauth_credentials(db: Session) -> tuple[str, str, str, str]:
    s = get_settings()
    row = _get_setting_row(db)
    client_id = (row.google_client_id or s.GOOGLE_CLIENT_ID or "").strip()
    client_secret = (row.google_client_secret or s.GOOGLE_CLIENT_SECRET or "").strip()
    redirect_uri = (row.google_redirect_uri or s.GOOGLE_REDIRECT_URI or "").strip()
    frontend_url = (row.google_frontend_url or s.FRONTEND_URL or "http://localhost:5173").strip().rstrip("/")
    return client_id, client_secret, redirect_uri, frontend_url


def get_google_drive_status(db: Session) -> dict[str, Any]:
    row = _get_setting_row(db)
    client_id, client_secret, redirect_uri, frontend_url = _oauth_credentials(db)
    configured = bool(client_id and client_secret and redirect_uri)
    connected = bool(row.google_drive_refresh_token)
    return {
        "configured": configured,
        "connected": connected,
        "email": row.google_drive_email,
        "autoBackup": bool(row.google_drive_auto_backup),
        "folderId": row.google_drive_folder_id or "",
        "lastBackupAt": row.google_drive_last_backup_at.isoformat() if row.google_drive_last_backup_at else None,
        "oauth": {
            "clientId": client_id,
            "hasClientSecret": bool(client_secret),
            "redirectUri": redirect_uri,
            "frontendUrl": frontend_url,
            "hasEncryptionKey": bool(row.google_token_encryption_key or get_settings().GOOGLE_TOKEN_ENCRYPTION_KEY),
        },
    }


def save_oauth_config(db: Session, payload: dict[str, Any]) -> None:
    row = _get_setting_row(db)
    if payload.get("clientId") is not None:
        row.google_client_id = str(payload["clientId"]).strip() or None
    if payload.get("clientSecret"):
        row.google_client_secret = str(payload["clientSecret"]).strip()
    if payload.get("redirectUri") is not None:
        row.google_redirect_uri = str(payload["redirectUri"]).strip() or None
    if payload.get("frontendUrl") is not None:
        row.google_frontend_url = str(payload["frontendUrl"]).strip() or None
    if payload.get("encryptionKey"):
        row.google_token_encryption_key = str(payload["encryptionKey"]).strip()
    db.commit()


def create_connect_url(db: Session) -> str:
    client_id, client_secret, redirect_uri, _ = _oauth_credentials(db)
    if not (client_id and client_secret and redirect_uri):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Konfigurasi OAuth Google Drive belum lengkap."})
    state = secrets.token_urlsafe(24)
    _OAUTH_STATES[state] = time.time() + 600
    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/userinfo.email",
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"


async def handle_oauth_callback(db: Session, *, state: str | None, code: str | None, error: str | None) -> str:
    _, _, _, frontend_url = _oauth_credentials(db)
    exp = _OAUTH_STATES.pop(state or "", 0)
    if not state or exp < time.time():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "State OAuth tidak valid atau kadaluarsa."})
    if error or not code:
        return f"{frontend_url}/?googleDrive=error"

    client_id, client_secret, redirect_uri, frontend_url = _oauth_credentials(db)
    async with httpx.AsyncClient(timeout=15.0) as client:
        tok_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        tok_data = tok_resp.json()
        refresh_tok = tok_data.get("refresh_token")
        access_tok = tok_data.get("access_token")
        if tok_resp.status_code >= 400 or not access_tok:
            return f"{frontend_url}/?googleDrive=error"

        email = None
        info_resp = await client.get("https://www.googleapis.com/oauth2/v2/userinfo", headers={"Authorization": f"Bearer {access_tok}"})
        if info_resp.status_code == 200:
            email = info_resp.json().get("email")

    row = _get_setting_row(db)
    if refresh_tok:
        row.google_drive_refresh_token = encrypt_refresh_token(db, refresh_tok)
    if email:
        row.google_drive_email = email
    db.commit()
    return f"{frontend_url}/?googleDrive=connected"


def save_drive_config(db: Session, *, enabled: bool, folder_id: str | None) -> None:
    row = _get_setting_row(db)
    row.google_drive_auto_backup = enabled
    row.google_drive_folder_id = (folder_id or "").strip() or None
    db.commit()


async def backup_now_to_drive(db: Session) -> dict[str, Any]:
    row = _get_setting_row(db)
    if not row.google_drive_refresh_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Akun Google Drive belum terhubung."})

    client_id, client_secret, _, _ = _oauth_credentials(db)
    if not (client_id and client_secret):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Konfigurasi OAuth Google Drive belum lengkap."})

    try:
        refresh_token = decrypt_refresh_token(db, row.google_drive_refresh_token)
    except Exception as exc:
        row.google_drive_refresh_token = None
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "success": False,
                "message": "Token Google Drive lama (dari database V1 / kunci enkripsi berbeda) tidak dapat dibaca. Perbarui Redirect URI lalu klik 'Hubungkan akun lain' untuk menghubungkan ulang akun Google.",
            },
        ) from exc

    filename = create_json_backup(db, prefix="backup")
    file_bytes = (get_settings().backup_path / filename).read_bytes()

    async with httpx.AsyncClient(timeout=30.0) as client:
        tok_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        try:
            tok_data = tok_resp.json()
        except Exception:
            tok_data = {}
        access_tok = tok_data.get("access_token")
        if tok_resp.status_code >= 400 or not access_tok:
            err = str(tok_data.get("error") or "").strip()
            if err in {"invalid_grant", "unauthorized_client", "invalid_client"}:
                row.google_drive_refresh_token = None
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "success": False,
                        "message": f"Akses Google Drive ditolak ({err}). Silakan klik 'Hubungkan akun lain' untuk menghubungkan ulang.",
                    },
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": f"Gagal memperbarui access token Google Drive ({err or tok_resp.status_code})."},
            )

        metadata: dict[str, Any] = {"name": filename, "mimeType": "application/json"}
        if row.google_drive_folder_id:
            metadata["parents"] = [row.google_drive_folder_id]

        boundary = "poskasir_drive_boundary"
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(metadata)}\r\n"
            f"--{boundary}\r\nContent-Type: application/json\r\n\r\n"
        ).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        up_resp = await client.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,webViewLink",
            headers={"Authorization": f"Bearer {access_tok}", "Content-Type": f"multipart/related; boundary={boundary}"},
            content=body,
        )
        if up_resp.status_code >= 400:
            err_detail = ""
            try:
                err_detail = str(up_resp.json().get("error", {}).get("message") or "").strip()
            except Exception:
                err_detail = ""
            msg = f"Gagal mengunggah backup ke Google Drive ({err_detail})." if err_detail else "Gagal mengunggah backup ke Google Drive."
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail={"success": False, "message": msg})
        up_data = up_resp.json()

    row.google_drive_last_backup_at = datetime.now(timezone.utc)
    db.commit()
    return {"fileName": filename, "webViewLink": up_data.get("webViewLink")}
