"""Cashbon receivables summary, installment payment, FIFO pay-all, and receipt generation."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.database import apply_row_lock
from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Customer, User
from app.models.product_models import ItemProduct
from app.models.transaction_models import CashbonPayment, Sale
from app.modules.audit_logs.service import record_audit


def _dec(val, default: str = "0.00") -> Decimal:
    try:
        return Decimal(str(val if val is not None and str(val).strip() != "" else default)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _is_cashbon_sale(sale: Sale) -> bool:
    if (sale.status_pembayaran or "") == "Pending":
        return False
    return (sale.status_pembayaran or "") in {"Cashbon", "Belum Lunas"} or "cashbon" in (sale.metode_pembayaran or "").lower()


def _sale_paid_totals(sale: Sale) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    dp_awal = Decimal(sale.jumlah_uang or 0)
    total_cicilan = sum((Decimal(p.jumlah_bayar or 0) for p in sale.cashbon_payments), Decimal("0.00"))
    total_dibayar = dp_awal + total_cicilan
    sisa = max(Decimal("0.00"), Decimal(sale.total_bayar or 0) - total_dibayar)
    return dp_awal, total_cicilan, total_dibayar, sisa


def get_customers_with_cashbon(db: Session, branch_id: int) -> list[dict]:
    sales = db.scalars(
        select(Sale)
        .options(selectinload(Sale.cashbon_payments))
        .where(Sale.branch_id == branch_id, Sale.status_pembayaran != "Pending")
        .order_by(Sale.created_at.asc())
    ).all()

    grouped: dict[int, list[Sale]] = defaultdict(list)
    for sale in sales:
        if not _is_cashbon_sale(sale):
            continue
        _, _, _, sisa = _sale_paid_totals(sale)
        if sisa <= 0 and (sale.status_pembayaran or "") == "Lunas":
            continue
        grouped[sale.customer_id or 0].append(sale)

    cust_ids = [cid for cid in grouped if cid > 0]
    cust_map = {c.id: c for c in db.scalars(select(Customer).where(Customer.id.in_(cust_ids))).all()} if cust_ids else {}

    summaries: list[dict] = []
    for cid, cust_sales in grouped.items():
        cust = cust_map.get(cid)
        total_penjualan = Decimal("0.00")
        total_terbayar = Decimal("0.00")
        sisa_total = Decimal("0.00")
        unpaid_count = 0
        dates = []
        for s in cust_sales:
            _, _, dibayar, sisa = _sale_paid_totals(s)
            total_penjualan += Decimal(s.total_bayar or 0)
            total_terbayar += dibayar
            sisa_total += sisa
            if sisa > 0:
                unpaid_count += 1
            if s.created_at:
                dates.append(s.created_at)

        if sisa_total <= 0:
            continue

        summaries.append(
            {
                "customer_id": cid,
                "kode_pelanggan": cust.kode_pelanggan if cust else "UMUM",
                "nama_pelanggan": cust.nama if cust else "Pelanggan Umum",
                "telepon": (cust.telepon or "-") if cust else "-",
                "alamat": (cust.alamat or "-") if cust else "-",
                "limit_cashbon": int(round(float(cust.limit_cashbon or 0))) if cust else 0,
                "total_nota": unpaid_count,
                "total_penjualan": int(round(float(total_penjualan))),
                "total_terbayar": int(round(float(total_terbayar))),
                "sisa_cashbon": int(round(float(sisa_total))),
                "cashbon_tertua": min(dates).isoformat() if dates else None,
                "cashbon_terbaru": max(dates).isoformat() if dates else None,
            }
        )
    summaries.sort(key=lambda x: x["sisa_cashbon"], reverse=True)
    return summaries


def _serialize_cashbon_sale(db: Session, sale: Sale, cust: Customer | None, kasir_name: str) -> dict:
    dp_awal, total_cicilan, total_dibayar, sisa = _sale_paid_totals(sale)
    prod_ids = [d.product_id for d in sale.details]
    prod_map = {p.id: p for p in db.scalars(select(ItemProduct).where(ItemProduct.id.in_(prod_ids))).all()} if prod_ids else {}

    items = []
    for d in sale.details:
        p = prod_map.get(d.product_id)
        nama_barang = p.nama_item if p else "Barang/Jasa"
        items.append(
            {
                "id": d.id,
                "sale_id": d.sale_id,
                "product_id": d.product_id,
                "kode_barang": p.kode_item if p else "",
                "nama_barang": nama_barang,
                "nama": nama_barang,
                "satuan": d.unit_name or "Pcs",
                "qty": d.qty,
                "harga_satuan": int(round(float(d.harga_satuan or 0))),
                "subtotal": int(round(float(d.subtotal or 0))),
            }
        )

    payments = [
        {
            "id": pay.id,
            "sale_id": pay.sale_id,
            "customer_id": pay.customer_id,
            "jumlah_bayar": int(round(float(pay.jumlah_bayar or 0))),
            "tanggal_bayar": pay.tanggal_bayar.isoformat() if pay.tanggal_bayar else None,
            "keterangan": pay.keterangan or "",
        }
        for pay in sale.cashbon_payments
    ]

    return {
        "id": sale.id,
        "no_faktur": sale.no_faktur,
        "user_id": sale.user_id,
        "nama_kasir": kasir_name,
        "customer_id": sale.customer_id,
        "nama_pelanggan": cust.nama if cust else "Pelanggan Umum",
        "kode_pelanggan": cust.kode_pelanggan if cust else "UMUM",
        "telepon_pelanggan": (cust.telepon or "") if cust else "",
        "alamat_pelanggan": (cust.alamat or "") if cust else "",
        "subtotal": int(round(float(sale.subtotal or 0))),
        "diskon": int(round(float(sale.diskon or 0))),
        "total_bayar": int(round(float(sale.total_bayar or 0))),
        "dp_awal": int(round(float(dp_awal))),
        "total_cicilan": int(round(float(total_cicilan))),
        "total_dibayar": int(round(float(total_dibayar))),
        "sisa_cashbon": int(round(float(sisa))),
        "metode_pembayaran": sale.metode_pembayaran,
        "status_pembayaran": sale.status_pembayaran,
        "keterangan": sale.keterangan or "",
        "created_at": sale.created_at.isoformat() if sale.created_at else None,
        "items": items,
        "payments": payments,
    }


def get_customer_cashbon_sales(db: Session, customer_id: int, branch_id: int) -> list[dict]:
    if customer_id < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "customerId tidak valid."})

    stmt = (
        select(Sale)
        .options(selectinload(Sale.details), selectinload(Sale.cashbon_payments))
        .where(Sale.branch_id == branch_id, Sale.status_pembayaran != "Pending")
        .order_by(Sale.created_at.asc(), Sale.id.asc())
    )
    if customer_id == 0:
        stmt = stmt.where(Sale.customer_id.is_(None))
    else:
        stmt = stmt.where(Sale.customer_id == customer_id)

    sales = [s for s in db.scalars(stmt).all() if _is_cashbon_sale(s)]
    cust = db.get(Customer, customer_id) if customer_id > 0 else None
    user_ids = {s.user_id for s in sales}
    user_map = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}

    return [_serialize_cashbon_sale(db, s, cust, user_map.get(s.user_id, "Admin")) for s in sales]


def get_cashbon_sale_detail(db: Session, sale_id: int, branch_id: int) -> dict:
    sale = db.scalar(
        select(Sale)
        .options(selectinload(Sale.details), selectinload(Sale.cashbon_payments))
        .where(Sale.id == sale_id, Sale.branch_id == branch_id)
    )
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Transaksi cashbon tidak ditemukan."})
    cust = db.get(Customer, sale.customer_id) if sale.customer_id else None
    kasir = db.get(User, sale.user_id)
    return _serialize_cashbon_sale(db, sale, cust, kasir.name if kasir else "Admin")


def pay_cashbon(db: Session, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> dict:
    sale_id = int(payload["sale_id"])
    amount = _dec(payload.get("jumlah_bayar"))
    if amount <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Jumlah pembayaran harus > 0."})

    sale = db.scalar(
        apply_row_lock(
            select(Sale).options(selectinload(Sale.cashbon_payments)).where(Sale.id == sale_id, Sale.branch_id == branch_id),
            db,
        )
    )
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Faktur penjualan tidak ditemukan."})
    if sale.status_pembayaran == "Pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Order Pending tidak dapat dibayar sebagai cashbon."})

    _, _, _, sisa = _sale_paid_totals(sale)
    if sisa <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Faktur ini sudah lunas."})

    paid = min(amount, sisa)
    cust_id = payload.get("customer_id") or sale.customer_id
    if cust_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "customer_id diperlukan untuk pembayaran cashbon."})

    payment = CashbonPayment(
        branch_id=branch_id,
        sale_id=sale.id,
        customer_id=int(cust_id),
        jumlah_bayar=paid,
        keterangan=(payload.get("keterangan") or "").strip(),
    )
    db.add(payment)
    db.flush()

    new_sisa = max(Decimal("0.00"), sisa - paid)
    is_lunas = new_sisa <= 0
    if is_lunas:
        sale.status_pembayaran = "Lunas"

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="PAY_CASHBON",
        entity_type="cashbon_payments",
        entity_id=payment.id,
        new_values={"sale_id": sale.id, "jumlah_bayar": str(paid), "is_lunas": is_lunas},
    )
    db.commit()
    return {
        "payment_id": payment.id,
        "sale_id": sale.id,
        "no_faktur": sale.no_faktur,
        "jumlah_bayar": int(round(float(paid))),
        "sisa_cashbon": int(round(float(new_sisa))),
        "is_lunas": is_lunas,
    }


def pay_all_customer_cashbon(db: Session, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> dict:
    customer_id = int(payload["customer_id"])
    cust = db.scalar(apply_row_lock(select(Customer).where(Customer.id == customer_id), db))
    if cust is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Pelanggan tidak ditemukan."})

    # Fix existing bug: explicitly exclude Pending orders!
    sales = db.scalars(
        apply_row_lock(
            select(Sale)
            .options(selectinload(Sale.cashbon_payments))
            .where(
                Sale.branch_id == branch_id,
                Sale.customer_id == customer_id,
                Sale.status_pembayaran != "Pending",
                Sale.status_pembayaran != "Lunas",
            )
            .order_by(Sale.created_at.asc(), Sale.id.asc()),
            db,
        )
    ).all()

    unpaid_sales: list[tuple[Sale, Decimal]] = []
    total_sebelumnya = Decimal("0.00")
    for s in sales:
        if not _is_cashbon_sale(s):
            continue
        _, _, _, sisa = _sale_paid_totals(s)
        if sisa > 0:
            unpaid_sales.append((s, sisa))
            total_sebelumnya += sisa

    if not unpaid_sales:
        return {"already_paid": True}

    requested = payload.get("jumlah_bayar")
    budget = _dec(requested) if requested not in (None, "") else total_sebelumnya
    if budget <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Jumlah pembayaran harus > 0."})

    remaining_budget = budget
    settled_sales: list[dict] = []
    payment_ids: list[int] = []
    last_payment_dt = None
    ket = (payload.get("keterangan") or "Pelunasan cashbon FIFO").strip()

    for s, sisa in unpaid_sales:
        if remaining_budget <= 0:
            break
        alloc = min(remaining_budget, sisa)
        payment = CashbonPayment(
            branch_id=branch_id,
            sale_id=s.id,
            customer_id=customer_id,
            jumlah_bayar=alloc,
            keterangan=ket,
        )
        db.add(payment)
        db.flush()
        payment_ids.append(payment.id)
        last_payment_dt = payment.tanggal_bayar

        sisa_akhir = max(Decimal("0.00"), sisa - alloc)
        is_lunas = sisa_akhir <= 0
        if is_lunas:
            s.status_pembayaran = "Lunas"

        settled_sales.append(
            {
                "sale_id": s.id,
                "no_faktur": s.no_faktur,
                "jumlah_bayar": int(round(float(alloc))),
                "sisa_sebelumnya": int(round(float(sisa))),
                "sisa_akhir": int(round(float(sisa_akhir))),
                "is_lunas": is_lunas,
            }
        )
        remaining_budget -= alloc

    total_paid = budget - remaining_budget
    sisa_piutang = max(Decimal("0.00"), total_sebelumnya - total_paid)
    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="PAY_ALL_CASHBON",
        entity_type="customers",
        entity_id=customer_id,
        new_values={"total_bayar": str(total_paid), "settled_count": len(settled_sales)},
    )
    db.commit()
    return {
        "already_paid": False,
        "data": {
            "customer_id": customer_id,
            "kode_pelanggan": cust.kode_pelanggan,
            "nama_pelanggan": cust.nama,
            "telepon": cust.telepon or "",
            "alamat": cust.alamat or "",
            "total_bayar": int(round(float(total_paid))),
            "total_sebelumnya": int(round(float(total_sebelumnya))),
            "sisa_piutang_pelanggan": int(round(float(sisa_piutang))),
            "settled_sales": settled_sales,
            "payment_ids": payment_ids,
            "tanggal_bayar": last_payment_dt.isoformat() if last_payment_dt else None,
            "keterangan": ket,
        },
    }


def get_payment_receipt(db: Session, payment_id: int, branch_id: int) -> dict:
    pay = db.scalar(select(CashbonPayment).where(CashbonPayment.id == payment_id, CashbonPayment.branch_id == branch_id))
    if pay is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Bukti pembayaran cashbon tidak ditemukan."})

    sale = db.scalar(select(Sale).options(selectinload(Sale.cashbon_payments)).where(Sale.id == pay.sale_id))
    cust = db.get(Customer, pay.customer_id)
    kasir = db.get(User, sale.user_id) if sale else None
    _, _, total_dibayar, sisa_saat_ini = _sale_paid_totals(sale)

    return {
        "payment_id": pay.id,
        "sale_id": sale.id,
        "jumlah_bayar": int(round(float(pay.jumlah_bayar or 0))),
        "tanggal_bayar": pay.tanggal_bayar.isoformat() if pay.tanggal_bayar else None,
        "catatan_bayar": pay.keterangan or "",
        "no_faktur": sale.no_faktur,
        "total_bayar": int(round(float(sale.total_bayar or 0))),
        "dp_awal": int(round(float(sale.jumlah_uang or 0))),
        "status_pembayaran": sale.status_pembayaran,
        "tanggal_transaksi": sale.created_at.isoformat() if sale.created_at else None,
        "customer_id": cust.id if cust else pay.customer_id,
        "nama_pelanggan": cust.nama if cust else "Pelanggan",
        "kode_pelanggan": cust.kode_pelanggan if cust else "",
        "telepon": (cust.telepon or "") if cust else "",
        "alamat": (cust.alamat or "") if cust else "",
        "nama_kasir": kasir.name if kasir else "Admin",
        "all_payments": [
            {
                "id": p.id,
                "jumlah_bayar": int(round(float(p.jumlah_bayar or 0))),
                "tanggal_bayar": p.tanggal_bayar.isoformat() if p.tanggal_bayar else None,
            }
            for p in sale.cashbon_payments
        ],
        "total_dibayar": int(round(float(total_dibayar))),
        "sisa_saat_ini": int(round(float(sisa_saat_ini))),
    }
