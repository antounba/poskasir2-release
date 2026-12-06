"""Sales business logic: checkout, idempotency, branch isolation, edit/void, and history."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import apply_row_lock
from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Customer, User
from app.models.product_models import ItemProduct, ItemUnit
from app.models.transaction_models import Sale, SaleDetail, StockCard
from app.modules.audit_logs.service import record_audit
from app.modules.customers.service import ensure_default_customer
from app.modules.stock_movements.service import append_stock_movement, resolve_unit_conversion


def _dec(val, default: str = "0.00") -> Decimal:
    try:
        return Decimal(str(val if val is not None and str(val).strip() != "" else default)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal(default)


_WIB_TZ = timezone(timedelta(hours=7))


def _parse_datetime(raw: str | None, *, fallback_existing: datetime | None = None) -> datetime:
    if not raw or not str(raw).strip():
        return fallback_existing or datetime.now(timezone.utc)
    text = str(raw).strip()

    # Date-only ("YYYY-MM-DD") dari <input type="date">:
    # Jangan jadikan 00:00:00 UTC (tampil 07.00 WIB). Pertahankan jam lama saat edit tanggal yang sama,
    # atau gabungkan dengan jam WIB aktual saat transaksi baru / tanggal diubah.
    try:
        parsed_date = datetime.strptime(text, "%Y-%m-%d").date()
        if fallback_existing is not None:
            existing_utc = fallback_existing if fallback_existing.tzinfo else fallback_existing.replace(tzinfo=timezone.utc)
            if existing_utc.astimezone(_WIB_TZ).date() == parsed_date:
                return existing_utc
        now_wib = datetime.now(_WIB_TZ)
        combined_wib = datetime(
            parsed_date.year,
            parsed_date.month,
            parsed_date.day,
            now_wib.hour,
            now_wib.minute,
            now_wib.second,
            tzinfo=_WIB_TZ,
        )
        return combined_wib.astimezone(timezone.utc)
    except ValueError:
        pass

    # Naive datetime ("YYYY-MM-DD HH:MM:SS" / "YYYY-MM-DDTHH:MM:SS") dianggap waktu lokal WIB (+07:00)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=_WIB_TZ).astimezone(timezone.utc)
        except ValueError:
            continue

    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=_WIB_TZ).astimezone(timezone.utc)
    except ValueError:
        return fallback_existing or datetime.now(timezone.utc)


def generate_next_invoice(db: Session, branch_id: int) -> str:
    now = datetime.now(timezone.utc)
    prefix = f"KSR-{now.strftime('%y%m')}"
    invoices = db.scalars(
        select(Sale.no_faktur).where(Sale.branch_id == branch_id, Sale.no_faktur.like(f"{prefix}%"))
    ).all()
    max_seq = 0
    for inv in invoices:
        tail = (inv or "")[len(prefix):]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    candidate_seq = max_seq + 1
    while True:
        candidate = f"{prefix}{candidate_seq:04d}"
        exists = db.scalar(select(Sale.id).where(Sale.branch_id == branch_id, Sale.no_faktur == candidate))
        if exists is None:
            return candidate
        candidate_seq += 1


def create_sale(
    db: Session,
    payload: dict,
    branch_id: int,
    actor: AuthenticatedPrincipal,
    *,
    commit: bool = True,
) -> dict:
    client_tx_id = (payload.get("client_transaction_id") or "").strip() or None
    if client_tx_id:
        existing_sale = db.scalar(select(Sale).where(Sale.client_transaction_id == client_tx_id))
        if existing_sale is not None:
            return {
                "saleId": existing_sale.id,
                "no_faktur": existing_sale.no_faktur,
                "data": {"id": existing_sale.id, "no_faktur": existing_sale.no_faktur},
                "idempotent_replay": True,
            }

    status_bayar = (payload.get("status_pembayaran") or "Lunas").strip() or "Lunas"
    metode = (payload.get("metode_pembayaran") or "Tunai").strip() or "Tunai"
    print_mode = (payload.get("print_mode") or "thermal").strip() or "thermal"
    items = payload.get("items") or []

    customer_id = payload.get("customer_id")
    if customer_id is not None:
        if db.get(Customer, int(customer_id)) is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Pelanggan tidak ditemukan."})
    else:
        customer_id = ensure_default_customer(db, commit=commit).id

    no_faktur = (payload.get("no_faktur") or "").strip()
    if not no_faktur:
        no_faktur = generate_next_invoice(db, branch_id)
    else:
        collision = db.scalar(select(Sale.id).where(Sale.branch_id == branch_id, Sale.no_faktur == no_faktur))
        if collision is not None:
            no_faktur = generate_next_invoice(db, branch_id)

    computed_subtotal = Decimal("0.00")
    prepared_items: list[dict] = []
    for raw_item in items:
        pid = raw_item.get("product_id")
        if not pid:
            continue
        pid_int = int(pid)
        prod = db.get(ItemProduct, pid_int)
        if prod is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": f"Produk #{pid_int} tidak ditemukan."})

        qty = int(raw_item.get("qty") or 1)
        if qty <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Qty item penjualan harus > 0."})

        unit_name, konversi, matched_unit = resolve_unit_conversion(db, product_id=pid_int, unit_name=raw_item.get("satuan"))
        harga_satuan = _dec(raw_item.get("harga_satuan"))
        line_sub = _dec(raw_item.get("subtotal")) if raw_item.get("subtotal") is not None else (harga_satuan * qty).quantize(Decimal("0.01"))
        computed_subtotal += line_sub

        hpp_snapshot = Decimal("0.00")
        if (prod.tipe_item or "").strip().lower() != "jasa" and matched_unit is not None:
            hpp_snapshot = (matched_unit.harga_pokok or Decimal("0.00")).quantize(Decimal("0.01"))

        prepared_items.append(
            {
                "product_id": pid_int,
                "unit_name": unit_name,
                "konversi": konversi,
                "harga_pokok_snapshot": hpp_snapshot,
                "harga_satuan": harga_satuan,
                "qty": qty,
                "subtotal": line_sub,
            }
        )

    if not prepared_items and payload.get("subtotal") is not None:
        computed_subtotal = _dec(payload.get("subtotal"))

    diskon = max(Decimal("0.00"), _dec(payload.get("diskon")))
    total_bayar = _dec(payload.get("total_bayar")) if payload.get("total_bayar") not in (None, "") else max(Decimal("0.00"), computed_subtotal - diskon)
    jumlah_uang = max(Decimal("0.00"), _dec(payload.get("jumlah_uang")))
    kembalian = _dec(payload.get("kembalian")) if payload.get("kembalian") not in (None, "") else max(Decimal("0.00"), jumlah_uang - total_bayar)

    sale = Sale(
        branch_id=branch_id,
        client_transaction_id=client_tx_id,
        no_faktur=no_faktur,
        user_id=actor.id,
        customer_id=int(customer_id),
        subtotal=computed_subtotal.quantize(Decimal("0.01")),
        diskon=diskon,
        total_bayar=total_bayar,
        jumlah_uang=jumlah_uang,
        kembalian=kembalian,
        metode_pembayaran=metode,
        print_mode=print_mode,
        status_pembayaran=status_bayar,
        keterangan_antrian=payload.get("keterangan_antrian"),
        keterangan=payload.get("keterangan"),
        created_at=_parse_datetime(payload.get("tanggal")),
    )
    db.add(sale)
    db.flush()

    for line in prepared_items:
        db.add(
            SaleDetail(
                sale_id=sale.id,
                product_id=line["product_id"],
                unit_name=line["unit_name"],
                konversi=line["konversi"],
                harga_pokok_snapshot=line["harga_pokok_snapshot"],
                harga_satuan=line["harga_satuan"],
                qty=line["qty"],
                subtotal=line["subtotal"],
            )
        )
        if status_bayar != "Pending":
            append_stock_movement(
                db,
                branch_id=branch_id,
                product_id=line["product_id"],
                tipe_transaksi="PENJUALAN",
                qty_keluar=line["qty"] * line["konversi"],
                unit_name=line["unit_name"],
                no_ref=no_faktur,
                referensi_no=no_faktur,
                tipe="PENJUALAN",
                keterangan=f"Penjualan {no_faktur}",
            )

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="CREATE_SALE",
        entity_type="sales",
        entity_id=sale.id,
        new_values={"no_faktur": no_faktur, "total_bayar": str(total_bayar), "status": status_bayar},
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return {
        "saleId": sale.id,
        "no_faktur": no_faktur,
        "data": {"id": sale.id, "no_faktur": no_faktur},
    }


def _deduct_sale_stock(db: Session, sale: Sale, ref_suffix: str = "") -> None:
    for detail in sale.details:
        unit_name = detail.unit_name or "Pcs"
        konv = max(1, int(detail.konversi or 1))
        if not detail.unit_name:
            unit_name, konv, _ = resolve_unit_conversion(db, product_id=detail.product_id)
        append_stock_movement(
            db,
            branch_id=sale.branch_id,
            product_id=detail.product_id,
            tipe_transaksi="PENJUALAN",
            qty_keluar=int(detail.qty) * konv,
            unit_name=unit_name,
            no_ref=sale.no_faktur,
            referensi_no=sale.no_faktur,
            tipe=f"PENJUALAN{ref_suffix}",
            keterangan=f"Penjualan {sale.no_faktur}",
        )


def _restore_sale_stock(db: Session, sale: Sale, tipe_label: str, ket: str) -> None:
    for detail in sale.details:
        unit_name = detail.unit_name or "Pcs"
        konv = max(1, int(detail.konversi or 1))
        if not detail.unit_name:
            unit_name, konv, _ = resolve_unit_conversion(db, product_id=detail.product_id)
        append_stock_movement(
            db,
            branch_id=sale.branch_id,
            product_id=detail.product_id,
            tipe_transaksi="ADJUSTMENT_MASUK",
            qty_masuk=int(detail.qty) * konv,
            unit_name=unit_name,
            no_ref=sale.no_faktur,
            referensi_no=sale.no_faktur,
            tipe=tipe_label,
            keterangan=ket,
        )


def update_sale(db: Session, sale_id: int, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> None:
    sale = db.scalar(
        apply_row_lock(
            select(Sale).options(selectinload(Sale.details)).where(Sale.id == sale_id, Sale.branch_id == branch_id),
            db,
        )
    )
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Transaksi penjualan tidak ditemukan."})

    items = payload.get("items") or []
    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Daftar item penjualan wajib diisi."})

    old_status = sale.status_pembayaran
    new_status = (payload.get("status_pembayaran") or old_status or "Lunas").strip()
    if new_status == "Pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Tidak dapat mengubah faktur selesai menjadi Pending."})

    if old_status != "Pending":
        _restore_sale_stock(db, sale, "PENJUALAN_VOID", f"Koreksi transaksi {sale.no_faktur}")

    db.query(SaleDetail).filter(SaleDetail.sale_id == sale.id).delete()
    db.flush()

    computed_subtotal = Decimal("0.00")
    new_details: list[SaleDetail] = []
    for raw_item in items:
        pid = raw_item.get("product_id")
        if not pid:
            continue
        pid_int = int(pid)
        prod = db.get(ItemProduct, pid_int)
        if prod is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": f"Produk #{pid_int} tidak ditemukan."})
        qty = int(raw_item.get("qty") or 0)
        if qty <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Qty item harus > 0."})

        unit_name, konv, matched_unit = resolve_unit_conversion(db, product_id=pid_int, unit_name=raw_item.get("satuan"))
        harga_satuan = _dec(raw_item.get("harga_satuan"))
        line_sub = (harga_satuan * qty).quantize(Decimal("0.01"))
        computed_subtotal += line_sub

        hpp_snapshot = Decimal("0.00")
        if (prod.tipe_item or "").strip().lower() != "jasa" and matched_unit is not None:
            hpp_snapshot = (matched_unit.harga_pokok or Decimal("0.00")).quantize(Decimal("0.01"))

        detail = SaleDetail(
            sale_id=sale.id,
            product_id=pid_int,
            unit_name=unit_name,
            konversi=konv,
            harga_pokok_snapshot=hpp_snapshot,
            harga_satuan=harga_satuan,
            qty=qty,
            subtotal=line_sub,
        )
        db.add(detail)
        new_details.append(detail)

        append_stock_movement(
            db,
            branch_id=sale.branch_id,
            product_id=pid_int,
            tipe_transaksi="PENJUALAN",
            qty_keluar=qty * konv,
            unit_name=unit_name,
            no_ref=sale.no_faktur,
            referensi_no=sale.no_faktur,
            tipe="PENJUALAN",
            keterangan=f"Koreksi penjualan {sale.no_faktur}",
        )

    diskon = max(Decimal("0.00"), _dec(payload.get("diskon") if payload.get("diskon") is not None else sale.diskon))
    total_bayar = max(Decimal("0.00"), computed_subtotal - diskon)
    jumlah_uang = _dec(payload.get("jumlah_uang")) if payload.get("jumlah_uang") is not None else sale.jumlah_uang
    if jumlah_uang < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "jumlah_uang tidak boleh negatif."})

    if payload.get("customer_id") is not None:
        cust = db.get(Customer, int(payload["customer_id"]))
        if cust is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Pelanggan tidak ditemukan."})
        sale.customer_id = cust.id

    sale.subtotal = computed_subtotal.quantize(Decimal("0.01"))
    sale.diskon = diskon
    sale.total_bayar = total_bayar
    sale.jumlah_uang = jumlah_uang
    sale.kembalian = max(Decimal("0.00"), jumlah_uang - total_bayar)
    if payload.get("metode_pembayaran"):
        sale.metode_pembayaran = str(payload["metode_pembayaran"]).strip()
    sale.status_pembayaran = new_status
    if payload.get("keterangan") is not None:
        sale.keterangan = payload.get("keterangan")
    if payload.get("tanggal"):
        sale.created_at = _parse_datetime(payload.get("tanggal"), fallback_existing=sale.created_at)

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="UPDATE_SALE",
        entity_type="sales",
        entity_id=sale.id,
        new_values={"no_faktur": sale.no_faktur, "total_bayar": str(total_bayar)},
    )
    db.commit()


def update_payment_status(db: Session, sale_id: int, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> dict:
    sale = db.scalar(
        apply_row_lock(
            select(Sale).options(selectinload(Sale.details)).where(Sale.id == sale_id, Sale.branch_id == branch_id),
            db,
        )
    )
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Transaksi tidak ditemukan."})

    old_status = sale.status_pembayaran
    new_status = (payload.get("status_pembayaran") or old_status).strip()
    if new_status not in {"Lunas", "Cashbon", "Pending"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "status_pembayaran tidak valid."})

    # Fix existing bug: deduct stock when transitioning out of Pending!
    if old_status == "Pending" and new_status != "Pending":
        _deduct_sale_stock(db, sale)
    elif old_status != "Pending" and new_status == "Pending":
        _restore_sale_stock(db, sale, "PENJUALAN_VOID", f"Kembalikan ke Pending {sale.no_faktur}")

    if payload.get("metode_pembayaran"):
        sale.metode_pembayaran = str(payload["metode_pembayaran"]).strip()
    if payload.get("customer_id") is not None:
        cust = db.get(Customer, int(payload["customer_id"]))
        if cust is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Pelanggan tidak ditemukan."})
        sale.customer_id = cust.id
    if payload.get("jumlah_uang") is not None:
        sale.jumlah_uang = max(Decimal("0.00"), _dec(payload["jumlah_uang"]))
    if payload.get("keterangan") is not None:
        sale.keterangan = payload.get("keterangan")

    sale.status_pembayaran = new_status
    sale.kembalian = max(Decimal("0.00"), sale.jumlah_uang - sale.total_bayar)

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="UPDATE_SALE_PAYMENT_STATUS",
        entity_type="sales",
        entity_id=sale.id,
        old_values={"status_pembayaran": old_status},
        new_values={"status_pembayaran": new_status},
    )
    db.commit()
    return {
        "id": sale.id,
        "status_pembayaran": sale.status_pembayaran,
        "metode_pembayaran": sale.metode_pembayaran,
        "customer_id": sale.customer_id,
        "jumlah_uang": f"{sale.jumlah_uang:.2f}",
        "kembalian": f"{sale.kembalian:.2f}",
        "keterangan": sale.keterangan,
    }


def delete_sale(db: Session, sale_id: int, branch_id: int, actor: AuthenticatedPrincipal) -> None:
    sale = db.scalar(
        apply_row_lock(
            select(Sale).options(selectinload(Sale.details)).where(Sale.id == sale_id, Sale.branch_id == branch_id),
            db,
        )
    )
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Transaksi tidak ditemukan."})

    if sale.status_pembayaran != "Pending":
        _restore_sale_stock(db, sale, "PENJUALAN_VOID", f"Pembatalan/Hapus {sale.no_faktur}")

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="DELETE_SALE",
        entity_type="sales",
        entity_id=sale.id,
        old_values={"no_faktur": sale.no_faktur, "total_bayar": str(sale.total_bayar)},
    )
    db.delete(sale)
    db.commit()


def _parse_ymd(raw: str) -> date:
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Format tanggal harus YYYY-MM-DD."}) from exc


def get_sales_history(
    db: Session,
    *,
    branch_id: int,
    date_filter: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    user_id: int | None = None,
    status_filter: str | None = None,
) -> list[dict]:
    if (start_date and not end_date) or (end_date and not start_date):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "startDate dan endDate harus diisi berpasangan."})

    stmt = (
        select(Sale, User.name.label("nama_kasir"), Customer)
        .outerjoin(User, Sale.user_id == User.id)
        .outerjoin(Customer, Sale.customer_id == Customer.id)
        .where(Sale.branch_id == branch_id)
        .order_by(desc(Sale.created_at), desc(Sale.id))
    )

    if start_date and end_date:
        s_date = _parse_ymd(start_date)
        e_date = _parse_ymd(end_date)
        if s_date > e_date:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "startDate tidak boleh lebih besar dari endDate."})
        start_dt = datetime.combine(s_date, datetime.min.time(), tzinfo=timezone.utc)
        end_dt = datetime.combine(e_date, datetime.max.time(), tzinfo=timezone.utc)
        stmt = stmt.where(Sale.created_at >= start_dt, Sale.created_at <= end_dt)
    elif date_filter:
        d = _parse_ymd(date_filter)
        start_dt = datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc)
        end_dt = datetime.combine(d, datetime.max.time(), tzinfo=timezone.utc)
        stmt = stmt.where(Sale.created_at >= start_dt, Sale.created_at <= end_dt)

    if user_id is not None:
        stmt = stmt.where(Sale.user_id == user_id)
    if status_filter:
        stmt = stmt.where(Sale.status_pembayaran == status_filter)

    rows = db.execute(stmt).all()
    return [
        {
            "id": sale.id,
            "branch_id": sale.branch_id,
            "no_faktur": sale.no_faktur,
            "user_id": sale.user_id,
            "customer_id": sale.customer_id,
            "subtotal": f"{sale.subtotal:.2f}",
            "diskon": f"{sale.diskon:.2f}",
            "total_bayar": f"{sale.total_bayar:.2f}",
            "jumlah_uang": f"{sale.jumlah_uang:.2f}",
            "kembalian": f"{sale.kembalian:.2f}",
            "metode_pembayaran": sale.metode_pembayaran,
            "print_mode": sale.print_mode,
            "status_pembayaran": sale.status_pembayaran,
            "keterangan_antrian": sale.keterangan_antrian,
            "keterangan": sale.keterangan,
            "created_at": sale.created_at.isoformat() if sale.created_at else None,
            "nama_kasir": nama_kasir or "Admin",
            "nama_pelanggan": cust.nama if cust else "Umum",
            "alamat_pelanggan": (cust.alamat or "") if cust else "",
            "telepon_pelanggan": (cust.telepon or "") if cust else "",
        }
        for sale, nama_kasir, cust in rows
    ]


def get_pending_sales(db: Session, branch_id: int) -> list[dict]:
    rows = db.execute(
        select(Sale, Customer.nama)
        .outerjoin(Customer, Sale.customer_id == Customer.id)
        .where(Sale.branch_id == branch_id, Sale.status_pembayaran == "Pending")
        .order_by(desc(Sale.created_at), desc(Sale.id))
    ).all()
    return [
        {
            "id": s.id,
            "no_faktur": s.no_faktur,
            "subtotal": f"{s.subtotal:.2f}",
            "diskon": f"{s.diskon:.2f}",
            "total_bayar": f"{s.total_bayar:.2f}",
            "keterangan_antrian": s.keterangan_antrian,
            "keterangan": s.keterangan,
            "customer_id": s.customer_id,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "nama_pelanggan": cust_nama or "Umum",
        }
        for s, cust_nama in rows
    ]


def get_sale_details(db: Session, sale_id: int, branch_id: int) -> list[dict]:
    sale = db.scalar(select(Sale).where(Sale.id == sale_id, Sale.branch_id == branch_id))
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Transaksi tidak ditemukan."})

    rows = db.execute(
        select(SaleDetail, ItemProduct)
        .outerjoin(ItemProduct, SaleDetail.product_id == ItemProduct.id)
        .where(SaleDetail.sale_id == sale.id)
        .order_by(SaleDetail.id.asc())
    ).all()

    results: list[dict] = []
    for det, prod in rows:
        satuan = det.unit_name
        if not satuan:
            sc_unit = db.scalar(
                select(StockCard.unit_name)
                .where(StockCard.referensi_no == sale.no_faktur, StockCard.product_id == det.product_id)
                .limit(1)
            )
            satuan = sc_unit or "Pcs"
        results.append(
            {
                "id": det.id,
                "sale_id": det.sale_id,
                "product_id": det.product_id,
                "harga_satuan": f"{det.harga_satuan:.2f}",
                "qty": det.qty,
                "subtotal": f"{det.subtotal:.2f}",
                "nama_barang": prod.nama_item if prod else "Barang/Jasa",
                "kode_item": prod.kode_item if prod else "",
                "tipe_item": prod.tipe_item if prod else "Barang",
                "satuan": satuan,
            }
        )
    return results


def get_single_sale(db: Session, sale_id: int, branch_id: int) -> dict:
    row = db.execute(
        select(Sale, User.name.label("nama_kasir"), Customer)
        .outerjoin(User, Sale.user_id == User.id)
        .outerjoin(Customer, Sale.customer_id == Customer.id)
        .where(Sale.id == sale_id, Sale.branch_id == branch_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Transaksi tidak ditemukan."})
    sale, nama_kasir, cust = row
    return {
        "id": sale.id,
        "branch_id": sale.branch_id,
        "no_faktur": sale.no_faktur,
        "user_id": sale.user_id,
        "customer_id": sale.customer_id,
        "subtotal": f"{sale.subtotal:.2f}",
        "diskon": f"{sale.diskon:.2f}",
        "total_bayar": f"{sale.total_bayar:.2f}",
        "jumlah_uang": f"{sale.jumlah_uang:.2f}",
        "kembalian": f"{sale.kembalian:.2f}",
        "metode_pembayaran": sale.metode_pembayaran,
        "print_mode": sale.print_mode,
        "status_pembayaran": sale.status_pembayaran,
        "keterangan_antrian": sale.keterangan_antrian,
        "keterangan": sale.keterangan,
        "created_at": sale.created_at.isoformat() if sale.created_at else None,
        "nama_kasir": nama_kasir or "Admin",
        "nama_pelanggan": cust.nama if cust else "Umum",
        "items": get_sale_details(db, sale.id, branch_id),
    }
