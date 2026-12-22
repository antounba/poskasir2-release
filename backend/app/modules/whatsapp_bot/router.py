"""WhatsApp Fonnte bot settings, dynamic menus, test sender, and hardened webhook handler."""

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
from app.integrations.bot_assistant import (
    DEFAULT_BOT_MENUS,
    mask_token,
    normalize_menus,
    parse_menus,
    resolve_bot_reply,
)
from app.models.core_models import Setting
from app.models.integration_models import WhatsappBotSetting
from app.modules.whatsapp_bot.gateway_config import get_wa_gateway_config, save_wa_gateway_config

whatsapp_public_router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Bot"])
whatsapp_router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Bot"], dependencies=[Depends(verify_api_key)])
_LAST_WEBHOOK: dict[str, Any] = {}
_wa_chat_mode_map: dict[str, str] = {}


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
        row = WhatsappBotSetting(id=1, enabled=False, menus_json=[dict(m) for m in DEFAULT_BOT_MENUS])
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
            "menus": parse_menus(row.menus_json),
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
    if body.fonnte_token and body.fonnte_token.strip():
        row.fonnte_token = body.fonnte_token.strip()
    if body.clear_gemini_key:
        row.gemini_api_key = None
    elif body.gemini_api_key and body.gemini_api_key.strip():
        row.gemini_api_key = body.gemini_api_key.strip()
    menus = normalize_menus(body.menus) if body.menus is not None else parse_menus(row.menus_json)
    row.menus_json = menus
    db.commit()
    db.refresh(row)
    return {"success": True, "message": "Pengaturan WhatsApp Bot & menu dinamis disimpan!", "data": {"menus": menus}}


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
            data={"target": phones[0], "message": "*Tes Koneksi POS Kasir*\nWhatsApp Bot berhasil terhubung ke server POS Anda."},
        )
        if resp.status_code >= 400:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Gagal mengirim pesan tes WhatsApp."})
    return {"success": True, "message": "Pesan tes WhatsApp terkirim!"}


class FonnteConnectQrBody(BaseModel):
    device_number: str | None = None
    device_name: str | None = None
    account_token: str | None = None
    device_token: str | None = None
    mode: str = "qr"  # "qr" | "code"


class FonnteAccountTokenBody(BaseModel):
    account_token: str


class FonnteDeviceTokenBody(BaseModel):
    device_token: str | None = None
    device_number: str | None = None


def _get_store_setting(db: Session) -> Setting:
    store = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    if store is None:
        store = Setting(nama_toko="TOKO POS KASIR")
        db.add(store)
        db.commit()
        db.refresh(store)
    return store


def _safe_json(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {"raw": data}
    except Exception:
        return {"reason": resp.text[:250] if resp.text else f"HTTP {resp.status_code}"}


def _same_phone(a: str | None, b: str | None) -> bool:
    na = _normalize_phone(a)
    nb = _normalize_phone(b)
    return bool(na and nb and na == nb)


@whatsapp_router.post("/fonnte/devices")
async def route_fonnte_list_devices(
    body: FonnteAccountTokenBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    acc_token = (body.account_token or "").strip()
    if not acc_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Account Token Fonnte wajib diisi untuk melihat daftar device."})
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post("https://api.fonnte.com/get-devices", headers={"Authorization": acc_token})
    data = _safe_json(resp)
    if resp.status_code >= 400 or data.get("status") is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": data.get("reason") or data.get("detail") or "Gagal memuat daftar device dari Fonnte."},
        )
    raw_devices = data.get("data") if isinstance(data.get("data"), list) else []
    devices = [
        {
            "name": str(d.get("name") or "Device"),
            "device": str(d.get("device") or ""),
            "status": str(d.get("status") or "disconnect"),
            "token": str(d.get("token") or ""),
            "token_masked": mask_token(str(d.get("token") or "")),
            "quota": d.get("quota"),
            "package": d.get("package"),
        }
        for d in raw_devices
        if isinstance(d, dict)
    ]
    return {"success": True, "data": devices}


@whatsapp_router.post("/fonnte/select-device")
def route_fonnte_select_device(
    body: FonnteDeviceTokenBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    token = (body.device_token or "").strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Device Token tidak boleh kosong."})
    store = _get_store_setting(db)
    store.fonnte_token = token
    db.commit()
    db.refresh(store)
    return {
        "success": True,
        "message": f"Device {body.device_number or ''} berhasil dipilih & token otomatis tersimpan!",
        "data": {
            "has_fonnte_token": True,
            "fonnte_token_masked": mask_token(token),
        },
    }


@whatsapp_router.post("/fonnte/connect-qr")
async def route_fonnte_connect_qr(
    body: FonnteConnectQrBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    store = _get_store_setting(db)
    acc_token = (body.account_token or "").strip()
    device_token = (body.device_token or "").strip()
    clean_phone = _normalize_phone(body.device_number)
    device_name = (body.device_name or store.nama_toko or "POS Kasir").strip()[:30]
    if len(device_name) < 2:
        device_name = "POS Kasir"
    token_auto_saved = False

    async with httpx.AsyncClient(timeout=25.0) as client:
        # Jika Account Token + Nomor WA diberikan, cari device di akun atau buat otomatis (add-device)
        if acc_token and clean_phone:
            dev_resp = await client.post("https://api.fonnte.com/get-devices", headers={"Authorization": acc_token})
            dev_data = _safe_json(dev_resp)
            raw_devices = dev_data.get("data") if isinstance(dev_data.get("data"), list) else []
            matched = next((d for d in raw_devices if isinstance(d, dict) and _same_phone(d.get("device"), clean_phone)), None)
            if matched and matched.get("token"):
                device_token = str(matched["token"]).strip()
            else:
                add_resp = await client.post(
                    "https://api.fonnte.com/add-device",
                    headers={"Authorization": acc_token},
                    data={
                        "name": device_name,
                        "device": clean_phone,
                        "autoread": "false",
                        "personal": "false",
                        "group": "false",
                    },
                )
                add_data = _safe_json(add_resp)
                if add_resp.status_code >= 400 or add_data.get("status") is False:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={"success": False, "message": add_data.get("reason") or add_data.get("detail") or "Gagal mendaftarkan nomor device baru di Fonnte."},
                    )
                if add_data.get("token"):
                    device_token = str(add_data["token"]).strip()
                else:
                    # Ambil ulang daftar device untuk mendapatkan token device yang baru dibuat
                    refetch = _safe_json(await client.post("https://api.fonnte.com/get-devices", headers={"Authorization": acc_token}))
                    refetch_list = refetch.get("data") if isinstance(refetch.get("data"), list) else []
                    found_new = next((d for d in refetch_list if isinstance(d, dict) and _same_phone(d.get("device"), clean_phone)), None)
                    if found_new and found_new.get("token"):
                        device_token = str(found_new["token"]).strip()

        if not device_token:
            device_token = (store.fonnte_token or "").strip()

        if not device_token:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "Masukkan Account Token Fonnte + Nomor WhatsApp Device, atau isi API Token Fonnte terlebih dahulu."},
            )

        # Simpan otomatis device token ke database Pengaturan Toko
        if store.fonnte_token != device_token:
            store.fonnte_token = device_token
            db.commit()
            db.refresh(store)
            token_auto_saved = True

        # Minta QR Code / Pairing Code langsung dari Fonnte
        qr_payload: dict[str, str] = {"type": "code" if body.mode == "code" else "qr"}
        if body.mode == "code" and clean_phone:
            qr_payload["whatsapp"] = clean_phone

        qr_resp = await client.post(
            "https://api.fonnte.com/qr",
            headers={"Authorization": device_token},
            data=qr_payload,
        )
        qr_data = _safe_json(qr_resp)

    reason_text = str(qr_data.get("reason") or qr_data.get("detail") or "")
    reason_lower = reason_text.lower()
    already_connected = "already connect" in reason_lower or (
        "connected" in reason_lower and "dis" not in reason_lower and "not " not in reason_lower
    )
    qr_b64 = str(qr_data.get("url") or "").strip()
    pairing_code = str(qr_data.get("code") or "").strip()

    if not qr_b64 and not pairing_code and not already_connected and (qr_resp.status_code >= 400 or qr_data.get("status") is False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": reason_text or "Gagal mengambil QR Code dari Fonnte."},
        )

    return {
        "success": True,
        "data": {
            "already_connected": already_connected,
            "qr_data_url": f"data:image/png;base64,{qr_b64}" if qr_b64 and not qr_b64.startswith("data:") else qr_b64,
            "pairing_code": pairing_code,
            "reason": reason_text,
            "device_number": clean_phone,
            "token_auto_saved": token_auto_saved,
            "has_fonnte_token": True,
            "fonnte_token_masked": mask_token(device_token),
        },
    }


@whatsapp_router.post("/fonnte/device-status")
async def route_fonnte_device_status(
    body: FonnteDeviceTokenBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    store = _get_store_setting(db)
    token = (body.device_token or store.fonnte_token or "").strip()
    if not token:
        return {"success": True, "data": {"connected": False, "status": "no_token", "device": "", "name": ""}}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post("https://api.fonnte.com/device", headers={"Authorization": token})
    data = _safe_json(resp)
    device_status = str(data.get("device_status") or data.get("status") or "").lower()
    connected = device_status in ("connect", "connected", "true")
    return {
        "success": True,
        "data": {
            "connected": connected,
            "status": "connected" if connected else (device_status or "disconnect"),
            "device": str(data.get("device") or ""),
            "name": str(data.get("name") or ""),
            "quota": data.get("quota"),
            "expired": data.get("expired"),
            "reason": data.get("reason"),
        },
    }


@whatsapp_router.post("/fonnte/disconnect")
async def route_fonnte_disconnect(
    body: FonnteDeviceTokenBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    store = _get_store_setting(db)
    token = (body.device_token or store.fonnte_token or "").strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Token Fonnte belum tersedia."})
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post("https://api.fonnte.com/disconnect", headers={"Authorization": token})
    data = _safe_json(resp)
    if resp.status_code >= 400 or data.get("status") is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": data.get("reason") or "Gagal memutuskan sesi WhatsApp Fonnte."},
        )
    return {"success": True, "message": "Sesi WhatsApp berhasil diputuskan. Anda bisa scan ulang atau ganti nomor baru."}


class WaGatewayConfigBody(BaseModel):
    mode: str = "fonnte"  # "fonnte" | "local"
    local_url: str | None = None


class LocalWaConnectBody(BaseModel):
    fresh: bool = False
    local_url: str | None = None


class LocalWaTestBody(BaseModel):
    target_phone: str
    message: str | None = None
    local_url: str | None = None


@whatsapp_router.get("/gateway/config")
def route_get_wa_gateway_config(
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    return {"success": True, "data": get_wa_gateway_config()}


@whatsapp_router.put("/gateway/config")
def route_save_wa_gateway_config(
    body: WaGatewayConfigBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    saved = save_wa_gateway_config(mode=body.mode, local_url=body.local_url)
    label = "Server Aplikasi Sendiri (Lokal)" if saved["mode"] == "local" else "Pihak Ketiga (Fonnte)"
    return {"success": True, "message": f"Mode WhatsApp Gateway diubah ke: {label}", "data": saved}


@whatsapp_router.get("/local/status")
async def route_local_wa_status(
    local_url: str | None = None,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    cfg = get_wa_gateway_config()
    base_url = (local_url or cfg["local_url"]).strip().rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(f"{base_url}/status")
        data = _safe_json(resp)
        return {
            "success": True,
            "data": {
                "server_online": True,
                "connected": bool(data.get("connected")),
                "status": str(data.get("status") or "disconnected"),
                "phone": str(data.get("phone") or ""),
                "name": str(data.get("name") or ""),
                "qr_data_url": str(data.get("qr_data_url") or ""),
                "last_error": str(data.get("last_error") or ""),
                "local_url": base_url,
            },
        }
    except Exception:
        return {
            "success": True,
            "data": {
                "server_online": False,
                "connected": False,
                "status": "offline",
                "phone": "",
                "name": "",
                "qr_data_url": "",
                "last_error": f"Server WA Lokal ({base_url}) belum berjalan.",
                "local_url": base_url,
            },
        }


@whatsapp_router.post("/local/connect")
async def route_local_wa_connect(
    body: LocalWaConnectBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    cfg = get_wa_gateway_config()
    base_url = (body.local_url or cfg["local_url"]).strip().rstrip("/")
    if body.local_url:
        save_wa_gateway_config(mode="local", local_url=base_url)
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(f"{base_url}/connect", json={"fresh": bool(body.fresh)})
        data = _safe_json(resp)
        if resp.status_code >= 400 or data.get("ok") is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": data.get("message") or "Gagal meminta QR dari Server WA Lokal."})
        return {
            "success": True,
            "data": {
                "server_online": True,
                "connected": bool(data.get("connected")),
                "status": str(data.get("status") or "connecting"),
                "phone": str(data.get("phone") or ""),
                "name": str(data.get("name") or ""),
                "qr_data_url": str(data.get("qr_data_url") or ""),
                "last_error": str(data.get("last_error") or ""),
            },
        }
    except httpx.ConnectError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"success": False, "message": f"Server WA Lokal ({base_url}) belum berjalan. Jalankan pos-wa-gateway\\start-wa-gateway.bat terlebih dahulu."},
        )


@whatsapp_router.post("/local/disconnect")
async def route_local_wa_disconnect(
    body: LocalWaConnectBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    cfg = get_wa_gateway_config()
    base_url = (body.local_url or cfg["local_url"]).strip().rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{base_url}/disconnect", json={})
        data = _safe_json(resp)
        return {"success": True, "message": data.get("message") or "Sesi WhatsApp lokal diputuskan. Siap scan nomor baru!"}
    except httpx.ConnectError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"success": False, "message": f"Server WA Lokal ({base_url}) belum berjalan."},
        )


@whatsapp_router.post("/local/test")
async def route_local_wa_test(
    body: LocalWaTestBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cfg = get_wa_gateway_config()
    base_url = (body.local_url or cfg["local_url"]).strip().rstrip("/")
    store = _get_store_setting(db)
    msg = (body.message or f"*Tes Koneksi Server WA Lokal - {store.nama_toko or 'POS Kasir'}*\nServer WhatsApp Gateway lokal berhasil terhubung!").strip()
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(f"{base_url}/send", json={"target": body.target_phone, "message": msg})
        data = _safe_json(resp)
        if resp.status_code >= 400 or data.get("ok") is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": data.get("message") or "Gagal mengirim pesan tes."})
        return {"success": True, "message": "Pesan tes berhasil dikirim lewat Server WA Lokal!"}
    except httpx.ConnectError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"success": False, "message": f"Server WA Lokal ({base_url}) belum berjalan. Jalankan pos-wa-gateway\\start-wa-gateway.bat terlebih dahulu."},
        )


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

    menus = parse_menus(row.menus_json)
    reply = await resolve_bot_reply(
        db,
        text=message,
        sender_key=sender,
        menus=menus,
        gemini_api_key=row.gemini_api_key,
        chat_mode_map=_wa_chat_mode_map,
        style="wa",
        allow_numeric_pick=True,
        id_label="Nomor WA Anda",
        id_value=sender,
    )
    store = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    token = (row.fonnte_token or (store.fonnte_token if store else None) or "").strip()
    if token and get_settings().APP_ENV.lower() != "test":
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post("https://api.fonnte.com/send", headers={"Authorization": token}, data={"target": sender, "message": reply})
        except Exception:
            pass
    return {"status": True}
