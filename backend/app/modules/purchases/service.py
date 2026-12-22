"""Purchase CRUD with immutable ledger reversal and master COGS propagation."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import apply_row_lock
from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Supplier
from app.models.product_models import ItemProduct, ItemUnit
from app.models.transaction_models import Purchase, PurchaseDetail
from app.modules.audit_logs.service import record_audit
from app.modules.stock_movements.service import append_stock_movement, resolve_unit_conversion


def _dec(val, default: str = "0.00") -> Decimal:
    try:
        return Decimal(str(val if val is not None and str(val).strip() != "" else default)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _parse_tx_dt(raw: str | None) -> datetime:
    now_local = datetime.now().astimezone()
    if not raw or not str(raw).strip():
        return now_local.astimezone(timezone.utc)
    text = str(raw).strip()
    # 1. ISO 8601 lengkap (termasuk Z atau offset +07:00)
    try:
        iso_candidate = text.replace("Z", "+00:00")
        if "T" in iso_candidate or "+" in iso_candidate[10:] or "-" in iso_candidate[10:]:
            parsed = datetime.fromisoformat(iso_candidate)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=now_local.tzinfo)
            return parsed.astimezone(timezone.utc)
    except ValueError:
        pass
    # 2. Format tanggal + jam lokal ("YYYY-MM-DD HH:MM:SS")
    try:
        parsed_dt = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        return parsed_dt.replace(tzinfo=now_local.tzinfo).astimezone(timezone.utc)
    except ValueError:
        pass
    # 3. Format tanggal saja ("YYYY-MM-DD") -> gabungkan dengan jam lokal saat ini agar jam tidak selalu 07:00
    try:
        parsed_date = datetime.strptime(text, "%Y-%m-%d")
        combined = parsed_date.replace(
            hour=now_local.hour,
            minute=now_local.minute,
            second=now_local.second,
            tzinfo=now_local.tzinfo,
        )
        return combined.astimezone(timezone.utc)
    except ValueError:
        pass
    return now_local.astimezone(timezone.utc)


def _format_dt_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def list_purchases(db: Session, branch_id: int, start_date: str | None = None, end_date: str | None = None) -> list[dict]:
    stmt = (
        select(Purchase, Supplier.nama)
        .outerjoin(Supplier, Purchase.supplier_id == Supplier.id)
        .where(Purchase.branch_id == branch_id)
        .order_by(desc(Purchase.created_at), desc(Purchase.id))
    )
    if start_date and end_date:
        local_tz = datetime.now().astimezone().tzinfo
        s_dt = datetime.strptime(start_date.strip(), "%Y-%m-%d").replace(hour=0, minute=0, second=0, tzinfo=local_tz).astimezone(timezone.utc)
        e_dt = datetime.strptime(end_date.strip(), "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=local_tz).astimezone(timezone.utc)
        stmt = stmt.where(Purchase.created_at >= s_dt, Purchase.created_at <= e_dt)

    rows = db.execute(stmt).all()
    return [
        {
            "id": p.id,
            "branch_id": p.branch_id,
            "invoice_no": p.invoice_no,
            "supplier_id": p.supplier_id,
            "supplier_name": sup_name or "Non Supplier / Umum",
            "total_amount": f"{p.total_amount:.2f}",
            "notes": p.notes,
            "created_at": _format_dt_iso(p.created_at),
        }
        for p, sup_name in rows
    ]


def get_purchase_by_id(db: Session, purchase_id: int, branch_id: int) -> dict:
    p = db.scalar(
        select(Purchase).options(selectinload(Purchase.details)).where(Purchase.id == purchase_id, Purchase.branch_id == branch_id)
    )
    if p is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Data pembelian tidak ditemukan."})

    items = []
    for d in p.details:
        prod = db.get(ItemProduct, d.product_id)
        items.append(
            {
                "id": d.id,
                "purchase_id": d.purchase_id,
                "product_id": d.product_id,
                "unit": d.unit,
                "qty": d.qty,
                "cost_price": f"{d.cost_price:.2f}",
                "subtotal": f"{d.subtotal:.2f}",
                "code": prod.kode_item if prod else "",
                "name": prod.nama_item if prod else "",
            }
        )
    return {
        "id": p.id,
        "branch_id": p.branch_id,
        "invoice_no": p.invoice_no,
        "supplier_id": p.supplier_id,
        "total_amount": f"{p.total_amount:.2f}",
        "notes": p.notes,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "items": items,
    }


def _apply_purchase_items(
    db: Session,
    *,
    purchase: Purchase,
    items: list[dict],
    update_master_prices: bool,
    ref_label: str,
) -> Decimal:
    total = Decimal("0.00")
    for raw in items:
        pid = int(raw["product_id"])
        prod = db.get(ItemProduct, pid)
        if prod is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": f"Produk #{pid} tidak ditemukan."})

        qty = int(raw.get("qty") or 1)
        if qty <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Qty pembelian harus > 0."})

        unit_name, konv, _ = resolve_unit_conversion(db, product_id=pid, unit_name=raw.get("unit") or "Pcs")
        cost_price = _dec(raw.get("cost_price"))
        subtotal = _dec(raw.get("subtotal")) if raw.get("subtotal") not in (None, "") else (cost_price * qty).quantize(Decimal("0.01"))
        total += subtotal

        db.add(
            PurchaseDetail(
                purchase_id=purchase.id,
                product_id=pid,
                unit=unit_name,
                qty=qty,
                cost_price=cost_price,
                subtotal=subtotal,
            )
        )
        append_stock_movement(
            db,
            branch_id=purchase.branch_id,
            product_id=pid,
            tipe_transaksi="PEMBELIAN",
            qty_masuk=qty * konv,
            unit_name=unit_name,
            no_ref=purchase.invoice_no,
            referensi_no=purchase.invoice_no,
            tipe="PEMBELIAN",
            keterangan=f"{ref_label} {purchase.invoice_no}",
        )

        if update_master_prices and cost_price > 0:
            all_units = db.scalars(select(ItemUnit).where(ItemUnit.product_id == pid)).all()
            for u in all_units:
                u_konv = max(1, int(u.konversi or 1))
                u.harga_pokok = (cost_price * Decimal(u_konv) / Decimal(konv)).quantize(Decimal("0.01"))

    return total.quantize(Decimal("0.01"))


def _revert_purchase_stock(db: Session, purchase: Purchase, keterangan: str) -> None:
    """Append immutable reversal stock_cards entries instead of deleting historical rows."""
    for det in purchase.details:
        unit_name, konv, _ = resolve_unit_conversion(db, product_id=det.product_id, unit_name=det.unit)
        append_stock_movement(
            db,
            branch_id=purchase.branch_id,
            product_id=det.product_id,
            tipe_transaksi="ADJUSTMENT_KELUAR",
            qty_keluar=int(det.qty) * konv,
            unit_name=unit_name,
            no_ref=purchase.invoice_no,
            referensi_no=purchase.invoice_no,
            tipe="PEMBELIAN_REVERT",
            keterangan=keterangan,
        )


def create_purchase(db: Session, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> str:
    items = payload.get("items") or []
    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Daftar item pembelian wajib diisi."})

    invoice_no = (payload.get("invoice_no") or "").strip() or f"PB-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    purchase = Purchase(
        branch_id=branch_id,
        user_id=actor.id,
        invoice_no=invoice_no,
        supplier_id=int(payload["supplier_id"]) if payload.get("supplier_id") else None,
        total_amount=_dec(payload.get("total_amount")),
        notes=payload.get("notes"),
        created_at=_parse_tx_dt(payload.get("transaction_date")),
    )
    db.add(purchase)
    db.flush()

    computed_total = _apply_purchase_items(
        db,
        purchase=purchase,
        items=items,
        update_master_prices=bool(payload.get("updateMasterPrices")),
        ref_label="Pembelian",
    )
    if _dec(payload.get("total_amount")) == 0 and computed_total > 0:
        purchase.total_amount = computed_total

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="CREATE_PURCHASE",
        entity_type="purchases",
        entity_id=purchase.id,
        new_values={"invoice_no": invoice_no, "total_amount": str(purchase.total_amount)},
    )
    db.commit()
    return invoice_no


def update_purchase(db: Session, purchase_id: int, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> str:
    purchase = db.scalar(
        apply_row_lock(
            select(Purchase).options(selectinload(Purchase.details)).where(Purchase.id == purchase_id, Purchase.branch_id == branch_id),
            db,
        )
    )
    if purchase is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Data pembelian tidak ditemukan."})

    items = payload.get("items") or []
    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Daftar item pembelian wajib diisi."})

    _revert_purchase_stock(db, purchase, f"Revisi pembelian {purchase.invoice_no}")
    db.query(PurchaseDetail).filter(PurchaseDetail.purchase_id == purchase.id).delete()
    db.flush()

    purchase.supplier_id = int(payload["supplier_id"]) if payload.get("supplier_id") else None
    purchase.notes = payload.get("notes")
    if payload.get("transaction_date"):
        purchase.created_at = _parse_tx_dt(payload.get("transaction_date"))
    computed_total = _apply_purchase_items(
        db,
        purchase=purchase,
        items=items,
        update_master_prices=bool(payload.get("updateMasterPrices")),
        ref_label="Revisi Pembelian",
    )
    purchase.total_amount = _dec(payload.get("total_amount")) if payload.get("total_amount") not in (None, "") else computed_total

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="UPDATE_PURCHASE",
        entity_type="purchases",
        entity_id=purchase.id,
        new_values={"invoice_no": purchase.invoice_no, "total_amount": str(purchase.total_amount)},
    )
    db.commit()
    return purchase.invoice_no


def delete_purchase(db: Session, purchase_id: int, branch_id: int, actor: AuthenticatedPrincipal) -> None:
    purchase = db.scalar(
        apply_row_lock(
            select(Purchase).options(selectinload(Purchase.details)).where(Purchase.id == purchase_id, Purchase.branch_id == branch_id),
            db,
        )
    )
    if purchase is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Data pembelian tidak ditemukan."})

    _revert_purchase_stock(db, purchase, f"Hapus pembelian {purchase.invoice_no}")
    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="DELETE_PURCHASE",
        entity_type="purchases",
        entity_id=purchase.id,
        old_values={"invoice_no": purchase.invoice_no, "total_amount": str(purchase.total_amount)},
    )
    db.delete(purchase)
    db.commit()
