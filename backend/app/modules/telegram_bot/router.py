"""Telegram bot settings, webhook registration, test message, and secret-verified webhook handler."""

import hmac
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.integrations.bot_assistant import answer_bot_query, mask_token
from app.models.integration_models import TelegramBotSetting

telegram_public_router = APIRouter(prefix="/telegram", tags=["Telegram Bot"])
telegram_router = APIRouter(prefix="/telegram", tags=["Telegram Bot"], dependencies=[Depends(verify_api_key)])


class TelegramSettingsBody(BaseModel):
    enabled: bool = False
    allowed_chat_ids: str | None = ""
    bot_token: str | None = None
    gemini_api_key: str | None = None
    clear_gemini_key: bool = False
    menus: Any = None


class RegisterWebhookBody(BaseModel):
    bot_token: str | None = None
    webhookUrl: str = ""


def _ensure_telegram(db: Session) -> TelegramBotSetting:
    row = db.get(TelegramBotSetting, 1)
    if row is None:
        row = TelegramBotSetting(id=1, enabled=False, webhook_secret=secrets.token_hex(16), menus_json=[])
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


@telegram_router.get("/settings")
def route_get_telegram_settings(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    return {
        "success": True,
        "data": {
            "enabled": 1 if row.enabled else 0,
            "has_bot_token": bool(row.bot_token),
            "bot_token_masked": mask_token(row.bot_token),
            "allowed_chat_ids": row.allowed_chat_ids or "",
            "has_gemini_api_key": bool(row.gemini_api_key),
            "gemini_api_key_masked": mask_token(row.gemini_api_key),
            "webhook_secret": row.webhook_secret,
            "menus": row.menus_json or [],
        },
    }


@telegram_router.put("/settings")
def route_save_telegram_settings(
    body: TelegramSettingsBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    row.enabled = bool(body.enabled)
    row.allowed_chat_ids = (body.allowed_chat_ids or "").strip()
    if body.bot_token:
        row.bot_token = body.bot_token.strip()
    if body.clear_gemini_key:
        row.gemini_api_key = None
    elif body.gemini_api_key:
        row.gemini_api_key = body.gemini_api_key.strip()
    if body.menus is not None:
        row.menus_json = body.menus
    db.commit()
    db.refresh(row)
    return {
        "success": True,
        "message": "Pengaturan Telegram Bot disimpan!",
        "data": {"menus": row.menus_json or [], "commandsSynced": False},
    }


@telegram_router.post("/register-webhook")
async def route_register_telegram_webhook(
    body: RegisterWebhookBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    token = (body.bot_token or row.bot_token or "").strip()
    url = body.webhookUrl.strip()
    if not token or not url.startswith("https://"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Bot token dan webhookUrl HTTPS wajib diisi."})
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://api.telegram.org/bot{token}/setWebhook",
            json={"url": url, "secret_token": row.webhook_secret},
        )
        data = resp.json()
    if resp.status_code >= 400 or not data.get("ok"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": data.get("description") or "Gagal registrasi webhook Telegram."})
    return {"success": True, "message": "Webhook Telegram berhasil didaftarkan!", "data": data}


@telegram_router.post("/test")
async def route_test_telegram(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    chat_ids = [c.strip() for c in (row.allowed_chat_ids or "").split(",") if c.strip()]
    if not row.bot_token or not chat_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Bot token dan allowed_chat_ids wajib diisi."})
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://api.telegram.org/bot{row.bot_token}/sendMessage",
            json={"chat_id": chat_ids[0], "text": "Tes koneksi Bot Telegram POSKasir V2 berhasil!"},
        )
        if resp.status_code >= 400:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Gagal mengirim pesan tes Telegram."})
    return {"success": True, "message": "Pesan tes Telegram terkirim!"}


@telegram_public_router.post("/webhook")
async def route_telegram_webhook(
    request: Request,
    secret_header: str | None = Header(default=None, alias="x-telegram-bot-api-secret-token"),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    if not row.webhook_secret or not secret_header or not hmac.compare_digest(secret_header, row.webhook_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"ok": False, "message": "Secret token tidak valid."})

    if not row.enabled:
        return {"ok": True}

    update = await request.json()
    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = str((msg.get("chat") or {}).get("id") or "").strip()
    text = str(msg.get("text") or "").strip()
    allowed = {c.strip() for c in (row.allowed_chat_ids or "").split(",") if c.strip()}
    if not chat_id or (allowed and chat_id not in allowed) or not text:
        return {"ok": True}

    reply = await answer_bot_query(db, prompt=text, gemini_api_key=row.gemini_api_key)
    if row.bot_token:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"https://api.telegram.org/bot{row.bot_token}/sendMessage",
                    json={"chat_id": chat_id, "text": reply},
                )
        except Exception:
            pass
    return {"ok": True}
