"""Customer deposit ledger CRUD."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Customer
from app.models.transaction_models import Deposit
from app.modules.audit_logs.service import record_audit

ALLOWED_DEPOSIT_TYPES = {"TOPUP", "POTONG_CASHBON", "PENARIKAN"}


def _dec(val) -> Decimal:
    try:
        return Decimal(str(val or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def _parse_dt(raw: str | None) -> datetime:
    if not raw or not str(raw).strip():
        return datetime.now(timezone.utc)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(raw).strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def serialize_deposit(row: Deposit) -> dict:
    return {
        "id": row.id,
        "branch_id": row.branch_id,
        "no_referensi": row.no_referensi,
        "customer_id": row.customer_id,
        "kode_pelanggan": row.kode_pelanggan,
        "nama_pelanggan": row.nama_pelanggan,
        "tipe": row.tipe,
        "nominal": int(round(float(row.nominal or 0))),
        "metode": row.metode,
        "tanggal": row.tanggal.isoformat() if row.tanggal else None,
        "keterangan": row.keterangan,
        "no_faktur_terkait": row.no_faktur_terkait,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_deposits(db: Session, branch_id: int) -> list[dict]:
    rows = db.scalars(
        select(Deposit).where(Deposit.branch_id == branch_id).order_by(desc(Deposit.tanggal), desc(Deposit.id))
    ).all()
    return [serialize_deposit(r) for r in rows]


def create_deposit(db: Session, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> dict:
    nominal = _dec(payload.get("nominal"))
    if nominal <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nominal deposit harus > 0."})

    tipe = (payload.get("tipe") or "TOPUP").strip().upper()
    if tipe not in ALLOWED_DEPOSIT_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Tipe deposit tidak valid."})

    customer_id = payload.get("customer_id")
    nama_pelanggan = (payload.get("nama_pelanggan") or "").strip()
    kode_pelanggan = (payload.get("kode_pelanggan") or "").strip() or None
    if customer_id:
        cust = db.get(Customer, int(customer_id))
        if cust is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Pelanggan tidak ditemukan."})
        nama_pelanggan = nama_pelanggan or cust.nama
        kode_pelanggan = kode_pelanggan or cust.kode_pelanggan
    elif not nama_pelanggan:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "customer_id atau nama_pelanggan wajib diisi."})

    no_ref = (payload.get("no_referensi") or "").strip() or f"DEP-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    dep = Deposit(
        branch_id=branch_id,
        no_referensi=no_ref,
        customer_id=int(customer_id) if customer_id else 1,
        kode_pelanggan=kode_pelanggan,
        nama_pelanggan=nama_pelanggan,
        tipe=tipe,
        nominal=nominal,
        metode=(payload.get("metode") or "Tunai").strip(),
        tanggal=_parse_dt(payload.get("tanggal")),
        keterangan=payload.get("keterangan"),
        no_faktur_terkait=payload.get("no_faktur_terkait"),
    )
    db.add(dep)
    db.flush()
    record_audit(db, user_id=actor.id, branch_id=branch_id, action="CREATE_DEPOSIT", entity_type="deposit", entity_id=dep.id, new_values={"no_referensi": no_ref, "tipe": tipe, "nominal": str(nominal)})
    db.commit()
    db.refresh(dep)
    return serialize_deposit(dep)


def update_deposit(db: Session, deposit_id: int, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> dict:
    dep = db.scalar(select(Deposit).where(Deposit.id == deposit_id, Deposit.branch_id == branch_id))
    if dep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Data deposit tidak ditemukan."})

    nominal = _dec(payload.get("nominal"))
    if nominal <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nominal deposit harus > 0."})

    tipe = (payload.get("tipe") or dep.tipe).strip().upper()
    if tipe not in ALLOWED_DEPOSIT_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Tipe deposit tidak valid."})

    if payload.get("no_referensi"):
        dep.no_referensi = str(payload["no_referensi"]).strip()
    if payload.get("customer_id"):
        dep.customer_id = int(payload["customer_id"])
    if payload.get("kode_pelanggan") is not None:
        dep.kode_pelanggan = payload.get("kode_pelanggan")
    if payload.get("nama_pelanggan"):
        dep.nama_pelanggan = str(payload["nama_pelanggan"]).strip()
    dep.tipe = tipe
    dep.nominal = nominal
    if payload.get("metode"):
        dep.metode = str(payload["metode"]).strip()
    if payload.get("tanggal"):
        dep.tanggal = _parse_dt(payload.get("tanggal"))
    if payload.get("keterangan") is not None:
        dep.keterangan = payload.get("keterangan")

    record_audit(db, user_id=actor.id, branch_id=branch_id, action="UPDATE_DEPOSIT", entity_type="deposit", entity_id=dep.id, new_values={"tipe": tipe, "nominal": str(nominal)})
    db.commit()
    db.refresh(dep)
    return serialize_deposit(dep)


def delete_deposit(db: Session, deposit_id: int, branch_id: int, actor: AuthenticatedPrincipal) -> None:
    dep = db.scalar(select(Deposit).where(Deposit.id == deposit_id, Deposit.branch_id == branch_id))
    if dep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Data deposit tidak ditemukan."})
    record_audit(db, user_id=actor.id, branch_id=branch_id, action="DELETE_DEPOSIT", entity_type="deposit", entity_id=dep.id, old_values={"no_referensi": dep.no_referensi})
    db.delete(dep)
    db.commit()
