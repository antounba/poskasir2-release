"""Ed25519 license verification, machine ID fingerprinting, trial bootstrap, and online sync."""

import base64
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
from typing import Any
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import Depends, HTTPException, Request, status
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.models.integration_models import AppLicense

# Public key only (mirrors pos-backend/config/licensePublicKey.js)
LICENSE_PUBLIC_KEY_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MCowBQYDK2VwAyEAi0IMrGqjYBt8O1hElD7k3qdTHObsJh7+McXqEWxj1kE=\n"
    "-----END PUBLIC KEY-----\n"
)


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _get_stable_hardware_id() -> str:
    """Read a persistent OS-level machine identifier that does not change across restarts or NIC changes."""
    if os.name == "nt":
        try:
            import winreg  # type: ignore

            access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
                val, _ = winreg.QueryValueEx(key, "MachineGuid")
                cleaned = str(val or "").strip().lower()
                if cleaned:
                    return f"win-guid:{cleaned}"
        except Exception:
            pass
    else:
        for candidate in (
            Path("/etc/machine-id"),
            Path("/var/lib/dbus/machine-id"),
            Path("/sys/class/dmi/id/product_uuid"),
        ):
            try:
                if candidate.is_file():
                    cleaned = candidate.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    if cleaned:
                        return f"unix-id:{cleaned}"
            except Exception:
                pass
    return f"node:{uuid.getnode():012x}"


def get_machine_id() -> str:
    """Compute deterministic POS-XXXX-XXXX-XXXX fingerprint using a stable OS hardware ID."""
    settings = get_settings()
    raw = "|".join(
        [
            socket.gethostname(),
            platform.system(),
            platform.machine(),
            _get_stable_hardware_id(),
            settings.LICENSE_MACHINE_SEED or "",
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest().upper()
    return f"POS-{digest[:4]}-{digest[4:8]}-{digest[8:12]}"


def _resolve_effective_machine_id(row: AppLicense | None) -> str:
    """Preserve already-activated bound machine_id so existing installs never break on update."""
    stable_id = get_machine_id()
    if row is None:
        return stable_id
    stored_id = str(row.machine_id or "").strip().upper()
    if stored_id and row.license_key and row.status in {"active", "suspended"}:
        try:
            verify_offline_license_token(row.license_key, machine_id=stored_id)
            return stored_id
        except HTTPException:
            pass
    return stable_id


def verify_offline_license_token(
    license_key: str,
    *,
    machine_id: str,
    public_key_pem: str = LICENSE_PUBLIC_KEY_PEM,
) -> dict[str, Any]:
    """Verify POSLIC.<payloadB64Url>.<sigB64Url> Ed25519 signature, machine binding, and expiry."""
    parts = (license_key or "").strip().split(".")
    if len(parts) != 3 or parts[0] != "POSLIC":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Format license key tidak valid."},
        )
    _, payload_b64, sig_b64 = parts
    try:
        pub = load_pem_public_key(public_key_pem.encode("utf-8"))
        if not isinstance(pub, Ed25519PublicKey):
            raise ValueError("Invalid public key type")
        sig_bytes = _b64url_decode(sig_b64)
        pub.verify(sig_bytes, payload_b64.encode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (InvalidSignature, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Signature lisensi tidak valid atau rusak."},
        ) from exc

    lic_machine = str(payload.get("machine_id") or "*").strip().upper()
    if lic_machine not in {"*", machine_id.upper()}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": f"Lisensi terikat ke Machine ID lain ({lic_machine})."},
        )

    exp_str = payload.get("expires_at")
    exp_date: date | None = None
    if exp_str:
        try:
            exp_date = date.fromisoformat(str(exp_str)[:10])
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "Tanggal kadaluarsa lisensi tidak valid."},
            ) from exc
    return {"payload": payload, "expires_at": exp_date}


def _ensure_license_record(db: Session) -> AppLicense:
    row = db.scalar(select(AppLicense).order_by(AppLicense.id.asc()).limit(1))
    if row is not None:
        return row
    settings = get_settings()
    trial_days = max(1, int(settings.LICENSE_TRIAL_DAYS or 14))
    today = datetime.now(timezone.utc).date()
    row = AppLicense(
        machine_id=get_machine_id(),
        plan="trial",
        mode="hybrid",
        status="trial",
        trial_started_at=datetime.now(timezone.utc),
        expires_at=today + timedelta(days=trial_days),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def evaluate_license_state(db: Session) -> dict[str, Any]:
    """Compute current license state without ever failing open."""
    settings = get_settings()
    row = _ensure_license_record(db)
    machine_id = _resolve_effective_machine_id(row)
    today = datetime.now(timezone.utc).date()
    online_configured = bool(settings.LICENSE_SERVER_URL)

    if row.status == "suspended":
        return {
            "valid": False,
            "status": "suspended",
            "machine_id": machine_id,
            "store_name": row.store_name,
            "plan": row.plan,
            "mode": row.mode,
            "serial_key": row.serial_key,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "days_remaining": 0,
            "last_online_check": row.last_online_check.isoformat() if row.last_online_check else None,
            "online_server_configured": online_configured,
            "message": "Lisensi disuspensi oleh penyedia.",
        }

    days_remaining = None
    expired = False
    if row.expires_at is not None:
        delta = (row.expires_at - today).days
        days_remaining = max(0, delta)
        expired = row.expires_at < today

    if row.license_key and row.status == "active":
        if expired:
            return {
                "valid": False,
                "status": "expired",
                "machine_id": machine_id,
                "store_name": row.store_name,
                "plan": row.plan,
                "mode": row.mode,
                "serial_key": row.serial_key,
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                "days_remaining": 0,
                "last_online_check": row.last_online_check.isoformat() if row.last_online_check else None,
                "online_server_configured": online_configured,
                "message": "Masa aktif lisensi telah berakhir.",
            }
        return {
            "valid": True,
            "status": "active",
            "machine_id": machine_id,
            "store_name": row.store_name,
            "plan": row.plan,
            "mode": row.mode,
            "serial_key": row.serial_key,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "days_remaining": days_remaining,
            "last_online_check": row.last_online_check.isoformat() if row.last_online_check else None,
            "online_server_configured": online_configured,
            "message": "Lisensi aktif.",
        }

    # Trial mode
    valid_trial = not expired
    return {
        "valid": valid_trial,
        "status": "trial" if valid_trial else "expired",
        "machine_id": machine_id,
        "store_name": row.store_name,
        "plan": row.plan or "trial",
        "mode": row.mode or "hybrid",
        "serial_key": row.serial_key,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "days_remaining": days_remaining if days_remaining is not None else 0,
        "last_online_check": row.last_online_check.isoformat() if row.last_online_check else None,
        "online_server_configured": online_configured,
        "message": "Masa trial aktif." if valid_trial else "Masa trial telah berakhir. Silakan aktivasi lisensi.",
    }


async def activate_license(db: Session, license_key: str) -> dict[str, Any]:
    raw_key = (license_key or "").strip()
    if not raw_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "License key wajib diisi."})

    machine_id = get_machine_id()
    serial_key: str | None = None
    signed_key = raw_key

    if not raw_key.startswith("POSLIC."):
        server_url = get_settings().LICENSE_SERVER_URL.rstrip("/")
        if not server_url:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": "LICENSE_SERVER_URL belum dikonfigurasi untuk aktivasi serial online."},
            )
        serial_key = raw_key
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{server_url}/api/licenses/activate",
                    json={"serial_key": serial_key, "machine_id": machine_id},
                )
                data = resp.json()
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"success": False, "message": f"Gagal menghubungi server lisensi: {exc}"}) from exc
        if resp.status_code >= 400 or not data.get("success") or not data.get("license_key"):
            raise HTTPException(status_code=resp.status_code if resp.status_code >= 400 else 400, detail={"success": False, "message": data.get("message") or "Aktivasi lisensi online ditolak."})
        signed_key = data["license_key"]

    verified = verify_offline_license_token(signed_key, machine_id=machine_id)
    payload = verified["payload"]

    row = _ensure_license_record(db)
    row.license_key = signed_key
    row.serial_key = serial_key or row.serial_key
    row.machine_id = machine_id
    row.store_name = payload.get("store_name")
    row.plan = str(payload.get("plan") or "yearly")
    row.mode = str(payload.get("mode") or "hybrid")
    row.status = "active"
    row.expires_at = verified["expires_at"]
    row.last_online_check = datetime.now(timezone.utc) if serial_key else row.last_online_check
    row.payload_json = payload
    db.commit()
    return evaluate_license_state(db)


async def sync_online_license(db: Session) -> dict[str, Any]:
    row = _ensure_license_record(db)
    server_url = get_settings().LICENSE_SERVER_URL.rstrip("/")
    if not row.serial_key or not server_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Sinkronisasi online tidak dikonfigurasi pada instalasi ini."})

    effective_machine_id = _resolve_effective_machine_id(row)
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{server_url}/api/licenses/verify",
                json={"serial_key": row.serial_key, "machine_id": effective_machine_id},
            )
            data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail={"success": False, "message": f"Server lisensi tidak dapat dihubungi: {exc}"}) from exc

    row.last_online_check = datetime.now(timezone.utc)
    if resp.status_code == 403 or data.get("active") is False:
        server_msg = str(data.get("message") or "").strip()
        lower_msg = server_msg.lower()
        is_machine_mismatch = ("perangkat tidak sesuai" in lower_msg) or ("machine" in lower_msg)
        if not is_machine_mismatch:
            row.status = "suspended"
        db.commit()
        state = evaluate_license_state(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "success": False,
                "message": server_msg or "Lisensi disuspensi oleh server.",
                "data": state,
            },
        )

    if resp.status_code >= 400 or not data.get("success"):
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": data.get("message") or "Gagal sinkronisasi lisensi."})

    if row.status == "suspended":
        row.status = "active"
    db.commit()
    return evaluate_license_state(db)


def verify_license_guard(request: Request, db: Session = Depends(get_db)) -> None:
    """Fail-closed license guard when LICENSE_ENFORCE=true."""
    if not get_settings().LICENSE_ENFORCE:
        return
    path = request.url.path
    if any(path.startswith(prefix) for prefix in ("/api/auth", "/api/system/status", "/api/system/ping", "/api/system/menu-access", "/api/license")):
        return
    state = evaluate_license_state(db)
    if not state["valid"]:
        raise HTTPException(
            status_code=402,
            detail={
                "success": False,
                "code": "LICENSE_REQUIRED",
                "message": state["message"],
                "data": state,
            },
        )
