"""Telegram bot settings, dynamic menu sync, webhook registration, test message, and webhook handler."""

import hmac
import logging
import re
import secrets
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.integrations.bot_assistant import (
    DEFAULT_BOT_MENUS,
    escape_html,
    mask_token,
    normalize_menus,
    parse_menus,
    resolve_bot_reply,
)
from app.models.integration_models import TelegramBotSetting

logger = logging.getLogger(__name__)

telegram_public_router = APIRouter(prefix="/telegram", tags=["Telegram Bot"])
telegram_router = APIRouter(prefix="/telegram", tags=["Telegram Bot"], dependencies=[Depends(verify_api_key)])

_chat_mode_map: dict[str, str] = {}


class TelegramSettingsBody(BaseModel):
    enabled: bool = False
    allowed_chat_ids: str | None = ""
    bot_token: str | None = None
    gemini_api_key: str | None = None
    clear_gemini_key: bool = False
    webhook_url: str | None = None
    menus: Any = None


class RegisterWebhookBody(BaseModel):
    bot_token: str | None = None
    webhookUrl: str = ""


def _ensure_telegram(db: Session) -> TelegramBotSetting:
    row = db.get(TelegramBotSetting, 1)
    if row is None:
        row = TelegramBotSetting(
            id=1,
            enabled=False,
            webhook_secret=f"tg_{secrets.token_hex(16)}",
            menus_json=[dict(m) for m in DEFAULT_BOT_MENUS],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    elif not row.webhook_secret:
        row.webhook_secret = f"tg_{secrets.token_hex(16)}"
        db.commit()
        db.refresh(row)
    return row


def build_reply_keyboard(menus: list[dict[str, Any]]) -> dict[str, Any]:
    active = [m for m in normalize_menus(menus) if m["enabled"]]
    rows: list[list[dict[str, str]]] = []
    for i in range(0, len(active), 2):
        pair = [{"text": active[i]["label"]}]
        if i + 1 < len(active):
            pair.append({"text": active[i + 1]["label"]})
        rows.append(pair)
    return {
        "keyboard": rows if rows else [[{"text": "📋 Menu"}]],
        "resize_keyboard": True,
        "is_persistent": True,
    }


async def sync_telegram_commands(bot_token: str | None, menus: list[dict[str, Any]]) -> bool:
    clean_token = re.sub(r"\s+", "", str(bot_token or ""))
    if not clean_token or get_settings().APP_ENV.lower() == "test":
        return False

    active = [m for m in normalize_menus(menus) if m["enabled"] and m.get("command")]
    seen: set[str] = set()
    commands: list[dict[str, str]] = []
    for m in active:
        cmd = m["command"]
        if cmd in seen:
            continue
        seen.add(cmd)
        commands.append({"command": cmd, "description": (m.get("description") or m["label"])[:250]})
    if "menu" not in seen:
        commands.insert(0, {"command": "menu", "description": "Tampilkan tombol menu cepat"})

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"https://api.telegram.org/bot{clean_token}/setMyCommands",
                json={"commands": commands[:100]},
            )
            data = resp.json() if resp.content else {}
            return bool(resp.status_code < 400 and data.get("ok"))
    except Exception:
        return False


async def send_telegram_message(
    bot_token: str | None,
    chat_id: str,
    text: str,
    menus: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    clean_token = re.sub(r"\s+", "", str(bot_token or ""))
    if not clean_token or not chat_id:
        return {"ok": False}
    if get_settings().APP_ENV.lower() == "test":
        return {"ok": True, "test": True}
    payload = {
        "chat_id": chat_id,
        "text": str(text or "")[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": build_reply_keyboard(menus or DEFAULT_BOT_MENUS),
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://api.telegram.org/bot{clean_token}/sendMessage",
            json=payload,
        )
        data = resp.json() if resp.content else {"ok": resp.status_code < 400}
        if not data.get("ok") and "parse entities" in str(data.get("description") or "").lower():
            fallback_payload = {k: v for k, v in payload.items() if k != "parse_mode"}
            fallback_payload["text"] = re.sub(r"<[^>]+>", "", fallback_payload["text"])
            resp2 = await client.post(
                f"https://api.telegram.org/bot{clean_token}/sendMessage",
                json=fallback_payload,
            )
            data = resp2.json() if resp2.content else {"ok": resp2.status_code < 400}
        if not data.get("ok"):
            logger.warning("Telegram sendMessage failed for chat_id=%s: %s", chat_id, data.get("description"))
        return data


async def _fetch_telegram_webhook_info(bot_token: str | None) -> dict[str, Any] | None:
    clean_token = re.sub(r"\s+", "", str(bot_token or ""))
    if not clean_token or get_settings().APP_ENV.lower() == "test":
        return None
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"https://api.telegram.org/bot{clean_token}/getWebhookInfo")
            data = resp.json() if resp.content else {}
        if not data.get("ok") or not isinstance(data.get("result"), dict):
            return None
        r = data["result"]
        return {
            "url": r.get("url") or "",
            "pending_update_count": int(r.get("pending_update_count") or 0),
            "last_error_message": r.get("last_error_message") or "",
            "last_error_date": r.get("last_error_date"),
            "ip_address": r.get("ip_address") or "",
        }
    except Exception:
        return None


async def _probe_webhook_endpoint(url: str) -> str | None:
    """Return friendly error string if the URL clearly hits a non-API server (e.g. 404 frontend)."""
    if get_settings().APP_ENV.lower() == "test":
        return None
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=False) as client:
            resp = await client.post(url, json={"ping": True})
    except Exception:
        # Hairpin NAT / local network restriction should not block Telegram registration
        return None

    ctype = (resp.headers.get("content-type") or "").lower()
    if resp.status_code == 401 and "application/json" in ctype:
        return None
    if resp.status_code in (404, 405, 301, 302) or "text/html" in ctype:
        parsed = urlparse(url)
        host = parsed.netloc or ""
        suggestion = ""
        if host and not host.lower().startswith("api-"):
            suggestion = f" Coba gunakan domain API backend Anda, misal: https://api-{host}/api/telegram/webhook"
        return (
            f"URL Webhook mengembalikan HTTP {resp.status_code} (bukan endpoint API POSKasir V2 — kemungkinan mengarah ke halaman frontend)."
            f"{suggestion}"
        )
    return None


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
            "webhook_secret": row.webhook_secret or "",
            "webhook_url": row.webhook_url or "",
            "menus": parse_menus(row.menus_json),
        },
    }


@telegram_router.put("/settings")
async def route_save_telegram_settings(
    body: TelegramSettingsBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    row.enabled = bool(body.enabled)
    row.allowed_chat_ids = (body.allowed_chat_ids or "").strip()
    if body.bot_token and body.bot_token.strip():
        row.bot_token = re.sub(r"\s+", "", body.bot_token)
    if body.clear_gemini_key:
        row.gemini_api_key = None
    elif body.gemini_api_key and body.gemini_api_key.strip():
        row.gemini_api_key = body.gemini_api_key.strip()
    if body.webhook_url is not None:
        row.webhook_url = body.webhook_url.strip()[:500] or None

    menus = normalize_menus(body.menus) if body.menus is not None else parse_menus(row.menus_json)
    row.menus_json = menus
    db.commit()
    db.refresh(row)

    commands_synced = await sync_telegram_commands(row.bot_token, menus) if row.bot_token else False
    return {
        "success": True,
        "message": (
            "Pengaturan & menu dinamis Telegram disimpan dan disinkronkan ke Telegram!"
            if commands_synced
            else "Pengaturan Telegram Bot & menu dinamis berhasil disimpan!"
        ),
        "data": {"menus": menus, "webhook_url": row.webhook_url or "", "commandsSynced": commands_synced},
    }


@telegram_router.get("/webhook-info")
async def route_get_telegram_webhook_info(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    info = await _fetch_telegram_webhook_info(row.bot_token)
    return {"success": True, "data": info}


@telegram_router.post("/register-webhook")
async def route_register_telegram_webhook(
    body: RegisterWebhookBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    token = re.sub(r"\s+", "", str(body.bot_token or row.bot_token or ""))
    url = (body.webhookUrl or row.webhook_url or "").strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Simpan dulu Telegram Bot Token."})
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "success": False,
                "message": "Format Bot Token Telegram tidak valid. Pastikan menyalin token lengkap dari @BotFather (contoh: 7123456789:AAH...).",
            },
        )
    if not url.startswith("https://"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "URL Webhook Telegram wajib HTTPS (contoh: https://api-domain-anda.com/api/telegram/webhook)."})

    probe_err = await _probe_webhook_endpoint(url)
    if probe_err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": probe_err})

    changed = False
    if body.bot_token and token != row.bot_token:
        row.bot_token = token
        changed = True
    if url != (row.webhook_url or ""):
        row.webhook_url = url[:500]
        changed = True
    if changed:
        db.commit()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://api.telegram.org/bot{token}/setWebhook",
            json={
                "url": url,
                "secret_token": row.webhook_secret,
                "drop_pending_updates": True,
            },
        )
        data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or not data.get("ok"):
        desc_text = str(data.get("description") or "")
        friendly = (
            "Bot Token ditolak Telegram (Unauthorized). Pastikan token dari @BotFather benar & belum di-revoke, lalu Simpan Pengaturan."
            if "unauthorized" in desc_text.lower()
            else (desc_text or "Gagal registrasi webhook Telegram.")
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": friendly})

    menus = parse_menus(row.menus_json)
    await sync_telegram_commands(token, menus)
    webhook_info = await _fetch_telegram_webhook_info(token)
    return {
        "success": True,
        "message": "Webhook Telegram berhasil didaftarkan & diverifikasi!",
        "data": data,
        "webhook_info": webhook_info,
    }


@telegram_router.post("/test")
async def route_test_telegram(
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    row = _ensure_telegram(db)
    chat_ids = [c.strip() for c in (row.allowed_chat_ids or "").split(",") if c.strip()]
    if not row.bot_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Bot Token belum diisi."})
    if not chat_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Isi dulu minimal 1 Allowed Chat ID."})

    menus = parse_menus(row.menus_json)
    tg_resp = await send_telegram_message(
        row.bot_token,
        chat_ids[0],
        "<b>Tes Koneksi POS Kasir</b>\nBot Telegram berhasil terhubung ke server POS Anda.",
        menus=menus,
    )
    if not tg_resp.get("ok"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": tg_resp.get("description") or "Gagal mengirim pesan tes ke Telegram."},
        )
    return {"success": True, "message": f"Pesan tes terkirim ke Chat ID {chat_ids[0]}!"}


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
    if not chat_id or not text or not row.bot_token:
        return {"ok": True}

    menus = parse_menus(row.menus_json)
    allowed = {c.strip() for c in (row.allowed_chat_ids or "").split(",") if c.strip()}
    if allowed and chat_id not in allowed:
        try:
            await send_telegram_message(
                row.bot_token,
                chat_id,
                f"Akses ditolak. Chat ID Anda (<code>{escape_html(chat_id)}</code>) belum terdaftar di pengaturan POS.",
                menus=menus,
            )
        except Exception:
            pass
        return {"ok": True}

    try:
        reply = await resolve_bot_reply(
            db,
            text=text,
            sender_key=chat_id,
            menus=menus,
            gemini_api_key=row.gemini_api_key,
            chat_mode_map=_chat_mode_map,
            style="html",
            allow_numeric_pick=False,
            id_label="Chat ID Anda",
            id_value=chat_id,
        )
        await send_telegram_message(row.bot_token, chat_id, reply, menus=menus)
    except Exception:
        logger.exception("Telegram webhook handler error for chat_id=%s", chat_id)
    return {"ok": True}
