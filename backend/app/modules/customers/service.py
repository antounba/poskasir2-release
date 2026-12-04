"""Customer CRUD and default walk-in customer (`cust-001`) protection."""

from decimal import Decimal, InvalidOperation
import re
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.core_models import Customer

ALLOWED_LEVELS = {"level_1", "level_2", "level_3"}


def is_default_customer_code(code: str | None) -> bool:
    normalized = re.sub(r"[\s-]+", "", (code or "").strip()).upper()
    return normalized == "CUST001"


def normalize_customer_level(level: str | None) -> str:
    clean = (level or "level_1").strip().lower()
    return "level_2" if clean in {"level_2", "level_3"} else "level_1"


def _parse_limit(value) -> Decimal:
    try:
        dec = Decimal(str(value or 0))
        return max(Decimal("0.00"), dec).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def ensure_default_customer(db: Session, commit: bool = True) -> Customer:
    """Guarantee default 'cust-001' ('Cash / Umum') exists and stays normalized."""
    customers = db.scalars(select(Customer).order_by(Customer.id.asc())).all()
    for cust in customers:
        if is_default_customer_code(cust.kode_pelanggan):
            dirty = False
            if cust.kode_pelanggan != "cust-001":
                cust.kode_pelanggan = "cust-001"
                dirty = True
            if cust.nama != "Cash / Umum":
                cust.nama = "Cash / Umum"
                dirty = True
            if cust.level_harga != "level_1":
                cust.level_harga = "level_1"
                dirty = True
            if dirty:
                if commit:
                    db.commit()
                    db.refresh(cust)
                else:
                    db.flush()
            return cust

    default_cust = Customer(
        kode_pelanggan="cust-001",
        nama="Cash / Umum",
        telepon="",
        alamat="",
        level_harga="level_1",
        limit_cashbon=Decimal("0.00"),
    )
    db.add(default_cust)
    if commit:
        db.commit()
        db.refresh(default_cust)
    else:
        db.flush()
    return default_cust


def serialize_customer(row: Customer) -> dict:
    return {
        "id": row.id,
        "kode_pelanggan": row.kode_pelanggan,
        "nama": row.nama,
        "telepon": row.telepon or "",
        "alamat": row.alamat or "",
        "level_harga": normalize_customer_level(row.level_harga),
        "limit_cashbon": f"{row.limit_cashbon:.2f}" if row.limit_cashbon is not None else "0.00",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_customers(db: Session) -> list[dict]:
    ensure_default_customer(db)
    rows = db.scalars(select(Customer).order_by(Customer.id.asc())).all()
    rows.sort(key=lambda r: (0 if is_default_customer_code(r.kode_pelanggan) else 1, r.id))
    return [serialize_customer(r) for r in rows]


def create_customer(db: Session, payload: dict) -> int:
    nama = (payload.get("nama") or "").strip()
    if not nama:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama pelanggan wajib diisi!"})

    raw_level = (payload.get("level_harga") or "level_1").strip().lower()
    if raw_level not in ALLOWED_LEVELS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Level harga tidak valid!"})

    code = (payload.get("kode_pelanggan") or "").strip()
    if is_default_customer_code(code):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kode cust-001 dicadangkan untuk Cash / Umum."})

    if not code:
        last = db.scalar(select(Customer.id).order_by(Customer.id.desc()).limit(1)) or 0
        code = f"CUST-{last + 1:03d}"

    if db.scalar(select(Customer).where(Customer.kode_pelanggan == code)) is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kode pelanggan sudah digunakan!"})

    cust = Customer(
        kode_pelanggan=code,
        nama=nama,
        telepon=(payload.get("telepon") or "").strip(),
        alamat=(payload.get("alamat") or "").strip(),
        level_harga=normalize_customer_level(raw_level),
        limit_cashbon=_parse_limit(payload.get("limit_cashbon")),
    )
    db.add(cust)
    db.commit()
    db.refresh(cust)
    return cust.id


def update_customer(db: Session, customer_id: int, payload: dict) -> None:
    cust = db.get(Customer, customer_id)
    if cust is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Pelanggan tidak ditemukan!"})

    raw_level = (payload.get("level_harga") or cust.level_harga or "level_1").strip().lower()
    if raw_level not in ALLOWED_LEVELS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Level harga tidak valid!"})

    if is_default_customer_code(cust.kode_pelanggan):
        cust.kode_pelanggan = "cust-001"
        cust.nama = "Cash / Umum"
        cust.level_harga = "level_1"
    else:
        nama = (payload.get("nama") or "").strip()
        if not nama:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama pelanggan wajib diisi!"})
        code = (payload.get("kode_pelanggan") or cust.kode_pelanggan).strip()
        if is_default_customer_code(code):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kode cust-001 dicadangkan untuk Cash / Umum."})
        dup = db.scalar(select(Customer).where(Customer.kode_pelanggan == code, Customer.id != customer_id))
        if dup is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Kode pelanggan sudah digunakan!"})
        cust.kode_pelanggan = code
        cust.nama = nama
        cust.level_harga = normalize_customer_level(raw_level)

    if "telepon" in payload:
        cust.telepon = (payload.get("telepon") or "").strip()
    if "alamat" in payload:
        cust.alamat = (payload.get("alamat") or "").strip()
    if "limit_cashbon" in payload:
        cust.limit_cashbon = _parse_limit(payload.get("limit_cashbon"))
    db.commit()


def delete_customer(db: Session, customer_id: int) -> None:
    cust = db.get(Customer, customer_id)
    if cust is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Pelanggan tidak ditemukan!"})
    if is_default_customer_code(cust.kode_pelanggan):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "cust-001 tidak dapat dihapus."})
    db.delete(cust)
    db.commit()
