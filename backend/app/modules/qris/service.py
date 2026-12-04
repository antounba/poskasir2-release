"""QRIS accounts, SSE hub, DANA SNAP BI signature verification, and Tarik QRIS reports."""

import asyncio
import base64
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import HTTPException, Request, UploadFile, status
import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.database import apply_row_lock
from app.core.dependencies import AuthenticatedPrincipal
from app.models.integration_models import QrisAccount, QrisDanaNotification, QrisNotifSetting, QrisTarikHistory
from app.models.transaction_models import Sale
from app.modules.audit_logs.service import record_audit
from app.modules.sales.service import _deduct_sale_stock
from app.modules.settings.service import save_validated_upload

MAX_QRIS_IMAGE_BYTES = 5 * 1024 * 1024


class QrisSseHub:
    """In-memory SSE pub/sub hub for QRIS incoming notifications."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def broadcast(self, payload: dict[str, Any]) -> int:
        encoded = f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
        notified = 0
        for q in list(self._subscribers):
            try:
                q.put_nowait(encoded)
                notified += 1
            except asyncio.QueueFull:
                pass
        return notified


qris_sse_hub = QrisSseHub()


def _dec(val, default: str = "0.00") -> Decimal:
    try:
        return Decimal(str(val if val is not None and str(val).strip() != "" else default)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _to_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"1", "true", "yes"}


def _serialize_qris_account(row: QrisAccount) -> dict[str, Any]:
    return {
        "id": row.id,
        "branch_id": row.branch_id,
        "nama": row.nama,
        "provider": row.provider,
        "image_path": row.image_path,
        "qris_payload": row.qris_payload,
        "is_default": 1 if row.is_default else 0,
        "is_active": 1 if row.is_active else 0,
        "is_realtime": 1 if row.is_realtime else 0,
        "limit_tarik": f"{row.limit_tarik:.2f}" if row.limit_tarik is not None else "0.00",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_qris_accounts(db: Session, active_only: bool = False) -> list[dict[str, Any]]:
    stmt = select(QrisAccount).order_by(desc(QrisAccount.is_default), QrisAccount.id.asc())
    if active_only:
        stmt = stmt.where(QrisAccount.is_active.is_(True))
    return [_serialize_qris_account(r) for r in db.scalars(stmt).all()]


async def _parse_qris_request(request: Request) -> tuple[dict[str, Any], UploadFile | None]:
    ct = (request.headers.get("content-type") or "").lower()
    data: dict[str, Any] = {}
    image_file: UploadFile | None = None
    if "multipart/form-data" in ct:
        form = await request.form()
        for k, v in form.multi_items():
            if isinstance(v, UploadFile) or hasattr(v, "filename"):
                if k == "qris_image" and getattr(v, "filename", None):
                    image_file = v
            else:
                data[k] = v
    else:
        try:
            body = await request.json()
            if isinstance(body, dict):
                data = body
        except Exception:
            data = {}
    return data, image_file


async def create_qris_account(db: Session, request: Request, branch_id: int) -> dict[str, Any]:
    data, image_file = await _parse_qris_request(request)
    nama = str(data.get("nama") or "").strip()
    if not nama:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama akun QRIS wajib diisi."})

    provider = str(data.get("provider") or "QRIS").strip() or "QRIS"
    qris_payload = str(data.get("qris_payload") or "").strip() or None
    if image_file is None and not qris_payload:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Gambar QRIS atau payload EMVCo wajib diisi."})

    image_path = await save_validated_upload(image_file, subdir="qris", max_bytes=MAX_QRIS_IMAGE_BYTES) if image_file is not None else None
    is_default = _to_bool(data.get("is_default"), False)
    is_active = _to_bool(data.get("is_active"), True)
    is_realtime = _to_bool(data.get("is_realtime"), provider.upper() == "DANA")
    limit_tarik = _dec(data.get("limit_tarik"), "5000000.00" if provider.upper() in {"BRI", "BRIS"} else "0.00")

    if is_default:
        db.query(QrisAccount).update({QrisAccount.is_default: False})

    acc = QrisAccount(
        branch_id=branch_id,
        nama=nama,
        provider=provider,
        image_path=image_path,
        qris_payload=qris_payload,
        is_default=is_default,
        is_active=is_active,
        is_realtime=is_realtime,
        limit_tarik=limit_tarik,
    )
    db.add(acc)
    db.commit()
    db.refresh(acc)
    return _serialize_qris_account(acc)


async def update_qris_account(db: Session, qris_id: int, request: Request) -> dict[str, Any]:
    acc = db.get(QrisAccount, qris_id)
    if acc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Akun QRIS tidak ditemukan."})

    data, image_file = await _parse_qris_request(request)
    if data.get("nama"):
        acc.nama = str(data["nama"]).strip()
    if data.get("provider"):
        acc.provider = str(data["provider"]).strip()
    if "qris_payload" in data:
        acc.qris_payload = str(data["qris_payload"] or "").strip() or None
    if image_file is not None:
        acc.image_path = await save_validated_upload(image_file, subdir="qris", max_bytes=MAX_QRIS_IMAGE_BYTES)
    if "is_active" in data:
        acc.is_active = _to_bool(data["is_active"], acc.is_active)
    if "is_realtime" in data:
        acc.is_realtime = _to_bool(data["is_realtime"], acc.is_realtime)
    if "limit_tarik" in data:
        acc.limit_tarik = _dec(data["limit_tarik"])
    if "is_default" in data:
        is_def = _to_bool(data["is_default"], False)
        if is_def:
            db.query(QrisAccount).filter(QrisAccount.id != qris_id).update({QrisAccount.is_default: False})
        acc.is_default = is_def

    db.commit()
    db.refresh(acc)
    return _serialize_qris_account(acc)


def set_default_qris(db: Session, qris_id: int) -> None:
    acc = db.get(QrisAccount, qris_id)
    if acc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Akun QRIS tidak ditemukan."})
    db.query(QrisAccount).update({QrisAccount.is_default: False})
    acc.is_default = True
    db.commit()


def delete_qris_account(db: Session, qris_id: int) -> None:
    acc = db.get(QrisAccount, qris_id)
    if acc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Akun QRIS tidak ditemukan."})
    db.delete(acc)
    db.commit()


def _ensure_notif_settings(db: Session) -> QrisNotifSetting:
    row = db.get(QrisNotifSetting, 1)
    if row is None:
        row = QrisNotifSetting(
            id=1,
            sound_enabled=True,
            trigger_mode="both",
            webhook_token=secrets.token_hex(16),
            dana_auto_complete=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _serialize_notif_settings(row: QrisNotifSetting) -> dict[str, Any]:
    return {
        "id": row.id,
        "sound_enabled": 1 if row.sound_enabled else 0,
        "trigger_mode": row.trigger_mode,
        "webhook_token": row.webhook_token,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "dana_public_key": row.dana_public_key,
        "dana_partner_id": row.dana_partner_id,
        "dana_auto_complete": 1 if row.dana_auto_complete else 0,
    }


def get_notif_settings(db: Session) -> dict[str, Any]:
    return _serialize_notif_settings(_ensure_notif_settings(db))


def save_notif_settings(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    row = _ensure_notif_settings(db)
    if "sound_enabled" in payload and payload["sound_enabled"] is not None:
        row.sound_enabled = _to_bool(payload["sound_enabled"], True)
    if payload.get("trigger_mode") in {"pos", "webhook", "both"}:
        row.trigger_mode = str(payload["trigger_mode"])
    if _to_bool(payload.get("regenerate_token"), False):
        row.webhook_token = secrets.token_hex(16)
    if "dana_public_key" in payload:
        row.dana_public_key = (payload.get("dana_public_key") or "").strip() or None
    if "dana_partner_id" in payload:
        row.dana_partner_id = (payload.get("dana_partner_id") or "").strip() or None
    if "dana_auto_complete" in payload and payload["dana_auto_complete"] is not None:
        row.dana_auto_complete = _to_bool(payload["dana_auto_complete"], True)
    db.commit()
    db.refresh(row)
    return _serialize_notif_settings(row)


def process_incoming_webhook(db: Session, *, token: str | None, payload: dict[str, Any]) -> dict[str, Any]:
    settings_row = _ensure_notif_settings(db)
    if not token or not hmac.compare_digest(token.strip(), settings_row.webhook_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"success": False, "message": "Webhook token tidak valid."})

    raw_amount = payload.get("amount") if payload.get("amount") is not None else payload.get("nominal")
    amount = float(_dec(raw_amount))
    provider = str(payload.get("provider") or "QRIS").strip() or "QRIS"
    text = str(payload.get("text") or payload.get("message") or payload.get("title") or f"Pembayaran QRIS masuk Rp {int(amount):,}")

    event_payload = {
        "type": "qris_incoming",
        "source": "webhook",
        "id": f"wh-{int(time.time() * 1000)}",
        "provider": provider,
        "amount": amount,
        "isPaid": True,
        "autoComplete": bool(settings_row.dana_auto_complete),
        "text": text,
        "received_at": datetime.now(timezone.utc).isoformat(),
    }
    clients = qris_sse_hub.broadcast(event_payload)
    return {"clientsNotified": clients, "data": event_payload}


def _verify_dana_rsa_signature(raw_body: bytes, signature_b64: str | None, public_key_pem: str | None) -> bool:
    if not public_key_pem:
        # In production require public key; in dev/test allow simulated sandbox unless key is set
        return get_settings().APP_ENV.lower() != "production"
    if not signature_b64:
        return False
    try:
        pem = public_key_pem.strip()
        if "BEGIN PUBLIC KEY" not in pem:
            pem = f"-----BEGIN PUBLIC KEY-----\n{pem}\n-----END PUBLIC KEY-----"
        pub_key = serialization.load_pem_public_key(pem.encode("utf-8"))
        sig = base64.b64decode(signature_b64.strip())
        pub_key.verify(sig, raw_body, padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def process_dana_notify(db: Session, *, raw_body: bytes, payload: dict[str, Any], signature: str | None) -> None:
    notif_settings = _ensure_notif_settings(db)
    pub_key = notif_settings.dana_public_key or get_settings().DANA_PUBLIC_KEY or None
    verified = _verify_dana_rsa_signature(raw_body, signature, pub_key)
    if not verified:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"responseCode": "4015600", "responseMessage": "Unauthorized Signature"},
        )

    ref_no = (payload.get("originalReferenceNo") or "").strip() or None
    partner_ref = (payload.get("originalPartnerReferenceNo") or "").strip() or None
    tx_status = str(payload.get("latestTransactionStatus") or "00").strip()
    status_desc = str(payload.get("transactionStatusDesc") or "").strip() or None

    amt_raw = payload.get("amount")
    if isinstance(amt_raw, dict):
        amount_dec = _dec(amt_raw.get("value"))
        currency = str(amt_raw.get("currency") or "IDR")[:10]
    else:
        amount_dec = _dec(amt_raw)
        currency = "IDR"

    # Idempotency check
    existing = None
    if ref_no:
        existing = db.scalar(
            select(QrisDanaNotification).where(
                QrisDanaNotification.original_reference_no == ref_no,
                QrisDanaNotification.latest_transaction_status == tx_status,
            )
        )
    if existing is None:
        notif = QrisDanaNotification(
            original_reference_no=ref_no,
            original_partner_reference_no=partner_ref,
            latest_transaction_status=tx_status,
            transaction_status_desc=status_desc,
            amount=amount_dec,
            currency=currency,
            raw_payload=raw_body.decode("utf-8", errors="replace"),
            verified_signature=bool(pub_key and verified),
        )
        db.add(notif)

    is_paid = tx_status == "00"
    if is_paid and notif_settings.dana_auto_complete and partner_ref:
        sale = db.scalar(
            apply_row_lock(
                select(Sale).options(selectinload(Sale.details)).where(Sale.no_faktur == partner_ref),
                db,
            )
        )
        if sale is not None and sale.status_pembayaran != "Lunas":
            if sale.status_pembayaran == "Pending":
                _deduct_sale_stock(db, sale)
            sale.status_pembayaran = "Lunas"
            sale.jumlah_uang = sale.total_bayar
            sale.kembalian = Decimal("0.00")

    db.commit()

    qris_sse_hub.broadcast(
        {
            "type": "qris_incoming",
            "source": "dana_api_v2",
            "id": ref_no or partner_ref or f"dana-{int(time.time() * 1000)}",
            "provider": "DANA",
            "amount": float(amount_dec),
            "status": tx_status,
            "statusDesc": status_desc,
            "isPaid": is_paid,
            "autoComplete": bool(notif_settings.dana_auto_complete),
            "originalReferenceNo": ref_no,
            "originalPartnerReferenceNo": partner_ref,
            "text": f"DANA QRIS {tx_status}: Rp {int(amount_dec):,}",
            "received_at": datetime.now(timezone.utc).isoformat(),
        }
    )


async def sandbox_create_dana_order(payload: dict[str, Any]) -> dict[str, Any]:
    merchant_id = str(payload.get("merchantId") or "").strip()
    private_pem = str(payload.get("privateKeyPem") or "").strip()
    if not merchant_id or not private_pem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "merchantId dan privateKeyPem wajib diisi."})
    partner_ref = f"SBX-{int(time.time() * 1000)}"
    amount_val = f"{float(payload.get('amount') or 10000):.2f}"
    body_obj = {
        "partnerReferenceNo": partner_ref,
        "merchantId": merchant_id,
        "amount": {"value": amount_val, "currency": "IDR"},
        "urlParam": [
            {"url": payload.get("notifyUrl") or "https://example.com/v1.0/debit/notify", "type": "NOTIFICATION", "isDeeplink": "N"},
            {"url": payload.get("returnUrl") or "https://example.com", "type": "PAY_RETURN", "isDeeplink": "N"},
        ],
    }
    try:
        priv_key = serialization.load_pem_private_key(private_pem.encode("utf-8"), password=None)
        body_bytes = json.dumps(body_obj, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(body_bytes).hexdigest().lower()
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        string_to_sign = f"POST:/v1.0/debit/payment-host-to-host.htm:{digest}:{ts}"
        sig = base64.b64encode(priv_key.sign(string_to_sign.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())).decode("ascii")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.sandbox.dana.id/v1.0/debit/payment-host-to-host.htm",
                headers={
                    "Content-Type": "application/json",
                    "X-TIMESTAMP": ts,
                    "X-SIGNATURE": sig,
                    "X-PARTNER-ID": str(payload.get("clientId") or merchant_id),
                    "X-EXTERNAL-ID": partner_ref,
                    "CHANNEL-ID": "95221",
                },
                content=body_bytes,
            )
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"raw": resp.text}
            ok = resp.status_code < 400 and str(data.get("responseCode", "")).startswith("200")
            return {
                "success": ok,
                "message": data.get("responseMessage") or ("Order sandbox dibuat." if ok else "Gagal membuat order sandbox."),
                "partnerReferenceNo": partner_ref,
                "danaStatus": resp.status_code,
                "data": data,
            }
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"Gagal memproses order DANA Sandbox: {exc}"}) from exc


def _serialize_tarik(row: QrisTarikHistory) -> dict[str, Any]:
    return {
        "id": row.id,
        "branch_id": row.branch_id,
        "kode_transaksi": row.kode_transaksi,
        "qris_account_id": row.qris_account_id,
        "qris_nama": row.qris_nama,
        "qris_provider": row.qris_provider,
        "nominal": float(row.nominal or 0),
        "biaya_admin": float(row.biaya_admin or 0),
        "total_terima": float(row.total_terima or 0),
        "nama_pelanggan": row.nama_pelanggan,
        "no_wa": row.no_wa,
        "catatan": row.catatan,
        "kasir_nama": row.kasir_nama,
        "status": row.status,
        "wa_sent": 1 if row.wa_sent else 0,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _date_bounds(start_date: str | None, end_date: str | None) -> tuple[datetime | None, datetime | None]:
    s_dt = datetime.strptime(start_date.strip(), "%Y-%m-%d").replace(hour=0, minute=0, second=0, tzinfo=timezone.utc) if start_date else None
    e_dt = datetime.strptime(end_date.strip(), "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=timezone.utc) if end_date else None
    return s_dt, e_dt


def get_tarik_history(
    db: Session,
    *,
    branch_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
    qris_account_id: int | None = None,
    search: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    s_dt, e_dt = _date_bounds(start_date, end_date)
    clamped = max(10, min(limit, 500))
    stmt = select(QrisTarikHistory).where(QrisTarikHistory.branch_id == branch_id).order_by(desc(QrisTarikHistory.id)).limit(clamped)
    if s_dt:
        stmt = stmt.where(QrisTarikHistory.created_at >= s_dt)
    if e_dt:
        stmt = stmt.where(QrisTarikHistory.created_at <= e_dt)
    if qris_account_id:
        stmt = stmt.where(QrisTarikHistory.qris_account_id == qris_account_id)
    if search:
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            QrisTarikHistory.kode_transaksi.ilike(q)
            | QrisTarikHistory.nama_pelanggan.ilike(q)
            | QrisTarikHistory.qris_nama.ilike(q)
        )

    rows = db.scalars(stmt).all()
    today_ymd = datetime.now(timezone.utc).date()
    today_rows = [r for r in rows if r.created_at and r.created_at.date() == today_ymd]

    return {
        "data": [_serialize_tarik(r) for r in rows],
        "summary": {
            "total_transaksi": len(rows),
            "total_nominal": sum(float(r.nominal or 0) for r in rows),
            "total_biaya_admin": sum(float(r.biaya_admin or 0) for r in rows),
            "total_terima": sum(float(r.total_terima or 0) for r in rows),
            "today_count": len(today_rows),
            "today_nominal": sum(float(r.nominal or 0) for r in today_rows),
            "today_admin": sum(float(r.biaya_admin or 0) for r in today_rows),
        },
    }


def create_tarik_history(
    db: Session,
    payload: dict[str, Any],
    branch_id: int,
    actor: AuthenticatedPrincipal,
) -> dict[str, Any]:
    nominal = _dec(payload.get("nominal"))
    if nominal <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nominal tarik QRIS harus > 0."})
    biaya_admin = max(Decimal("0.00"), _dec(payload.get("biaya_admin")))
    total_terima = (nominal + biaya_admin).quantize(Decimal("0.01"))
    kode = f"TRK-{int(datetime.now(timezone.utc).timestamp() * 1000)}"

    row = QrisTarikHistory(
        branch_id=branch_id,
        kode_transaksi=kode,
        qris_account_id=int(payload["qris_account_id"]) if payload.get("qris_account_id") else None,
        qris_nama=str(payload.get("qris_nama") or "QRIS").strip() or "QRIS",
        qris_provider=str(payload.get("qris_provider") or "QRIS").strip() or "QRIS",
        nominal=nominal,
        biaya_admin=biaya_admin,
        total_terima=total_terima,
        nama_pelanggan=(payload.get("nama_pelanggan") or "").strip() or None,
        no_wa=(payload.get("no_wa") or "").strip() or None,
        catatan=(payload.get("catatan") or "").strip() or None,
        kasir_nama=(payload.get("kasir_nama") or actor.name or actor.username).strip(),
        status="SELESAI",
        wa_sent=_to_bool(payload.get("wa_sent"), False),
    )
    db.add(row)
    db.flush()
    record_audit(db, user_id=actor.id, branch_id=branch_id, action="CREATE_QRIS_TARIK", entity_type="qris_tarik_history", entity_id=row.id, new_values={"kode_transaksi": kode, "nominal": str(nominal)})
    db.commit()
    db.refresh(row)
    return _serialize_tarik(row)


def mark_tarik_wa_sent(db: Session, tarik_id: int, branch_id: int, no_wa: str | None) -> None:
    row = db.scalar(select(QrisTarikHistory).where(QrisTarikHistory.id == tarik_id, QrisTarikHistory.branch_id == branch_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Riwayat tarik QRIS tidak ditemukan."})
    row.wa_sent = True
    if no_wa:
        row.no_wa = no_wa.strip()
    db.commit()


def delete_tarik_history(db: Session, tarik_id: int, branch_id: int, actor: AuthenticatedPrincipal) -> None:
    row = db.scalar(select(QrisTarikHistory).where(QrisTarikHistory.id == tarik_id, QrisTarikHistory.branch_id == branch_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Riwayat tarik QRIS tidak ditemukan."})
    record_audit(db, user_id=actor.id, branch_id=branch_id, action="DELETE_QRIS_TARIK", entity_type="qris_tarik_history", entity_id=row.id, old_values={"kode_transaksi": row.kode_transaksi})
    db.delete(row)
    db.commit()


def get_combined_qris_transactions(
    db: Session,
    *,
    branch_id: int,
    start_date: str | None = None,
    end_date: str | None = None,
    source: str = "all",
    search: str | None = None,
    limit: int = 300,
) -> dict[str, Any]:
    s_dt, e_dt = _date_bounds(start_date, end_date)
    clamped = max(20, min(limit, 1000))
    src = (source or "all").strip().lower()
    combined: list[dict[str, Any]] = []
    by_acc: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"count": 0, "total_nominal": 0.0, "total_admin": 0.0, "total_masuk": 0.0}
    )

    if src in {"all", "tarik"}:
        tarik_stmt = select(QrisTarikHistory).where(QrisTarikHistory.branch_id == branch_id).order_by(desc(QrisTarikHistory.id))
        if s_dt:
            tarik_stmt = tarik_stmt.where(QrisTarikHistory.created_at >= s_dt)
        if e_dt:
            tarik_stmt = tarik_stmt.where(QrisTarikHistory.created_at <= e_dt)
        for r in db.scalars(tarik_stmt).all():
            item = {
                "id": r.id,
                "source": "TARIK",
                "sumber_label": "Tarik QRIS",
                "kode_transaksi": r.kode_transaksi,
                "qris_account_id": r.qris_account_id,
                "qris_nama": r.qris_nama,
                "qris_provider": r.qris_provider,
                "nominal": float(r.nominal or 0),
                "biaya_admin": float(r.biaya_admin or 0),
                "total_terima": float(r.total_terima or 0),
                "nama_pelanggan": r.nama_pelanggan or "",
                "no_wa": r.no_wa,
                "catatan": r.catatan,
                "kasir_nama": r.kasir_nama or "",
                "status": r.status,
                "wa_sent": 1 if r.wa_sent else 0,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            if search and search.lower() not in f"{item['kode_transaksi']} {item['nama_pelanggan']} {item['qris_nama']}".lower():
                continue
            combined.append(item)
            agg = by_acc[(r.qris_nama, "TARIK")]
            agg["count"] += 1
            agg["total_nominal"] += item["nominal"]
            agg["total_admin"] += item["biaya_admin"]
            agg["total_masuk"] += item["total_terima"]

    if src in {"all", "pos"}:
        pos_stmt = (
            select(Sale)
            .where(
                Sale.branch_id == branch_id,
                Sale.status_pembayaran != "Pending",
                Sale.metode_pembayaran.ilike("%qris%"),
            )
            .order_by(desc(Sale.id))
        )
        if s_dt:
            pos_stmt = pos_stmt.where(Sale.created_at >= s_dt)
        if e_dt:
            pos_stmt = pos_stmt.where(Sale.created_at <= e_dt)
        for s in db.scalars(pos_stmt).all():
            amt = float(s.total_bayar or 0)
            item = {
                "id": s.id,
                "source": "POS",
                "sumber_label": "Pembayaran POS",
                "kode_transaksi": s.no_faktur,
                "qris_account_id": None,
                "qris_nama": "POS QRIS",
                "qris_provider": s.metode_pembayaran,
                "nominal": amt,
                "biaya_admin": 0.0,
                "total_terima": amt,
                "nama_pelanggan": "",
                "no_wa": None,
                "catatan": s.keterangan,
                "kasir_nama": "",
                "status": s.status_pembayaran,
                "wa_sent": 0,
                "created_at": s.created_at.isoformat() if s.created_at else "",
            }
            if search and search.lower() not in f"{item['kode_transaksi']} {item['qris_provider']}".lower():
                continue
            combined.append(item)
            agg = by_acc[("Pembayaran POS", "POS")]
            agg["count"] += 1
            agg["total_nominal"] += amt
            agg["total_masuk"] += amt

    combined.sort(key=lambda x: x["created_at"], reverse=True)
    combined = combined[:clamped]

    tarik_items = [x for x in combined if x["source"] == "TARIK"]
    pos_items = [x for x in combined if x["source"] == "POS"]
    return {
        "data": combined,
        "rekap": {
            "total_count": len(combined),
            "total_nominal": sum(x["nominal"] for x in combined),
            "total_biaya_admin": sum(x["biaya_admin"] for x in combined),
            "total_masuk": sum(x["total_terima"] for x in combined),
            "tarik_count": len(tarik_items),
            "tarik_nominal": sum(x["nominal"] for x in tarik_items),
            "tarik_admin": sum(x["biaya_admin"] for x in tarik_items),
            "tarik_total": sum(x["total_terima"] for x in tarik_items),
            "pos_count": len(pos_items),
            "pos_total": sum(x["total_terima"] for x in pos_items),
            "by_account": [{"label": lbl, "source": src_tag, **vals} for (lbl, src_tag), vals in by_acc.items()],
        },
    }
