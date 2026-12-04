"""WhatsApp Fonnte bot settings, test sender, and hardened webhook handler."""

import hmac
import re
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
import httpx
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.integrations.bot_assistant import answer_bot_query, mask_token
from app.models.core_models import Setting
from app.models.integration_models import WhatsappBotSetting

whatsapp_public_router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Bot"])
whatsapp_router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Bot"], dependencies=[Depends(verify_api_key)])
_LAST_WEBHOOK: dict[str, Any] = {}


class WhatsappSettingsBody(BaseModel):
    enabled: bool = False
    allowed_phones: str | None = ""
    fonnte_token: str | None = None
    gemini_api_key: str | None = None
    clear_gemini_key: bool = False
    menus: Any = None


def _ensure_whatsapp(db: Session) -> WhatsappBotSetting:
    row = db.get(WhatsappBotSetting, 1)
    if row is None:
        row = WhatsappBotSetting(id=1, enabled=False, menus_json=[])
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _normalize_phone(phone: str | None) -> str:
    digits = re.sub(r"\D", "", (phone or "").strip())
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    return digits


@whatsapp_router.get("/settings")
def route_get_whatsapp_settings(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_whatsapp(db)
    store = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    return {
        "success": True,
        "data": {
            "enabled": 1 if row.enabled else 0,
            "has_fonnte_token": bool(row.fonnte_token),
            "has_store_fonnte_token": bool(store and store.fonnte_token),
            "fonnte_token_masked": mask_token(row.fonnte_token),
            "allowed_phones": row.allowed_phones or "",
            "has_gemini_api_key": bool(row.gemini_api_key),
            "gemini_api_key_masked": mask_token(row.gemini_api_key),
            "menus": row.menus_json or [],
            "last_webhook": _LAST_WEBHOOK or None,
        },
    }


@whatsapp_router.put("/settings")
def route_save_whatsapp_settings(
    body: WhatsappSettingsBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_whatsapp(db)
    row.enabled = bool(body.enabled)
    row.allowed_phones = (body.allowed_phones or "").strip()
    if body.fonnte_token:
        row.fonnte_token = body.fonnte_token.strip()
    if body.clear_gemini_key:
        row.gemini_api_key = None
    elif body.gemini_api_key:
        row.gemini_api_key = body.gemini_api_key.strip()
    if body.menus is not None:
        row.menus_json = body.menus
    db.commit()
    db.refresh(row)
    return {"success": True, "message": "Pengaturan WhatsApp Bot disimpan!", "data": {"menus": row.menus_json or []}}


@whatsapp_router.post("/test")
async def route_test_whatsapp(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_whatsapp(db)
    store = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    token = (row.fonnte_token or (store.fonnte_token if store else None) or "").strip()
    phones = [_normalize_phone(p) for p in (row.allowed_phones or "").split(",") if p.strip()]
    if not token or not phones:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Token Fonnte dan allowed_phones wajib diisi."})
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.fonnte.com/send",
            headers={"Authorization": token},
            data={"target": phones[0], "message": "Tes koneksi WhatsApp Bot POSKasir V2 berhasil!"},
        )
        if resp.status_code >= 400:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Gagal mengirim pesan tes WhatsApp."})
    return {"success": True, "message": "Pesan tes WhatsApp terkirim!"}


@whatsapp_public_router.get("/webhook")
def route_whatsapp_webhook_ready():
    return {"status": True, "message": "Fonnte WhatsApp webhook ready"}


@whatsapp_public_router.post("/webhook")
async def route_whatsapp_webhook(
    request: Request,
    x_webhook_secret: str | None = Header(default=None, alias="x-webhook-secret"),
    db: Session = Depends(get_db),
):
    expected_secret = get_settings().API_SECRET_KEY
    if expected_secret and get_settings().APP_ENV.lower() == "production":
        if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, expected_secret):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"status": False, "message": "Unauthorized webhook"})

    row = _ensure_whatsapp(db)
    body = await request.json()
    if not isinstance(body, dict):
        return {"status": True}

    sender = _normalize_phone(body.get("sender") or body.get("pengirim") or body.get("from"))
    message = str(body.get("message") or body.get("pesan") or body.get("text") or "").strip()
    if body.get("fromMe") or body.get("isGroup") or not row.enabled or not sender or not message:
        return {"status": True}

    allowed = {_normalize_phone(p) for p in (row.allowed_phones or "").split(",") if p.strip()}
    if not allowed or sender not in allowed:
        return {"status": True}

    _LAST_WEBHOOK.clear()
    _LAST_WEBHOOK.update({"sender": sender, "message": message[:120]})

    reply = await answer_bot_query(db, prompt=message, gemini_api_key=row.gemini_api_key)
    store = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    token = (row.fonnte_token or (store.fonnte_token if store else None) or "").strip()
    if token:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post("https://api.fonnte.com/send", headers={"Authorization": token}, data={"target": sender, "message": reply})
        except Exception:
            pass
    return {"status": True}
