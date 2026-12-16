"""Sales report aggregation with historical COGS snapshot and branch filtering."""

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.models.product_models import ItemProduct, ItemUnit
from app.models.transaction_models import Sale


def _parse_date(raw: str | None) -> datetime:
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "startDate dan endDate wajib diisi."})
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Format tanggal harus YYYY-MM-DD."}) from exc


def build_sales_report(
    db: Session,
    *,
    start_date: str | None,
    end_date: str | None,
    period: str = "daily",
    branch_id: int = 1,
) -> dict:
    s_dt = _parse_date(start_date).replace(hour=0, minute=0, second=0, tzinfo=timezone.utc)
    e_dt = _parse_date(end_date).replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=timezone.utc)
    if s_dt > e_dt:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "startDate tidak boleh lebih besar dari endDate."})

    sales = db.scalars(
        select(Sale)
        .options(selectinload(Sale.details))
        .where(
            Sale.branch_id == branch_id,
            Sale.status_pembayaran != "Pending",
            Sale.created_at >= s_dt,
            Sale.created_at <= e_dt,
        )
        .order_by(Sale.created_at.asc())
    ).all()

    product_ids = {d.product_id for s in sales for d in s.details}
    prod_map: dict[int, ItemProduct] = {}
    default_hpp_map: dict[int, Decimal] = {}
    default_unit_name_map: dict[int, str] = {}
    if product_ids:
        for prod in db.scalars(select(ItemProduct).where(ItemProduct.id.in_(product_ids))).all():
            prod_map[prod.id] = prod
        units = db.scalars(
            select(ItemUnit)
            .where(ItemUnit.product_id.in_(product_ids))
            .order_by(desc(ItemUnit.is_default_unit), ItemUnit.id.asc())
        ).all()
        for u in units:
            if u.product_id not in default_hpp_map:
                default_hpp_map[u.product_id] = u.harga_pokok or Decimal("0.00")
            if u.product_id not in default_unit_name_map and u.nama_satuan:
                default_unit_name_map[u.product_id] = u.nama_satuan

    bucket_fmt = "%Y-%m" if period == "yearly" else "%Y-%m-%d"
    series_map: dict[str, dict] = defaultdict(
        lambda: {
            "transaction_count": 0,
            "sales_total": 0.0,
            "discount_total": 0.0,
            "estimated_cost": 0.0,
            "estimated_gross_profit": 0.0,
            "missing_cost_lines": 0,
        }
    )

    total_tx = 0
    total_sales = 0.0
    total_discount = 0.0
    total_cost = 0.0
    total_missing = 0
    product_stats: dict[int, dict] = {}

    for sale in sales:
        bucket_key = (sale.created_at or s_dt).strftime(bucket_fmt)
        sale_amount = float(sale.total_bayar or 0)
        disc_amount = float(sale.diskon or 0)

        sale_cost = 0.0
        missing_lines = 0
        seen_products_in_sale: set[int] = set()
        for det in sale.details:
            prod = prod_map.get(det.product_id)
            qty_line = max(0, int(det.qty or 0))
            conv_line = max(1, int(det.konversi or 1))
            base_qty_line = qty_line * conv_line
            line_rev = float(det.subtotal or 0)
            if line_rev <= 0 and qty_line > 0:
                line_rev = float(det.harga_satuan or 0) * qty_line

            if det.product_id not in product_stats:
                product_stats[det.product_id] = {
                    "product_id": det.product_id,
                    "kode_item": (prod.kode_item if prod else "") or f"ID-{det.product_id}",
                    "nama_item": (prod.nama_item if prod else "") or f"Produk #{det.product_id}",
                    "tipe_item": (prod.tipe_item if prod and prod.tipe_item else "Barang"),
                    "jenis": (prod.jenis if prod and prod.jenis else ""),
                    "satuan": default_unit_name_map.get(det.product_id) or (det.unit_name or "Pcs"),
                    "total_qty": 0,
                    "total_base_qty": 0,
                    "total_revenue": 0.0,
                    "transaction_count": 0,
                }
            st = product_stats[det.product_id]
            st["total_qty"] += qty_line
            st["total_base_qty"] += base_qty_line
            st["total_revenue"] = round(st["total_revenue"] + line_rev, 2)
            if det.product_id not in seen_products_in_sale:
                seen_products_in_sale.add(det.product_id)
                st["transaction_count"] += 1

            if prod is not None and (prod.tipe_item or "").strip().lower() == "jasa":
                continue
            if det.harga_pokok_snapshot is not None:
                unit_cost = float(det.harga_pokok_snapshot)
            else:
                unit_cost = float(default_hpp_map.get(det.product_id, Decimal("0.00"))) * conv_line
            if unit_cost <= 0:
                missing_lines += 1
            sale_cost += unit_cost * qty_line

        b = series_map[bucket_key]
        b["transaction_count"] += 1
        b["sales_total"] = round(b["sales_total"] + sale_amount, 2)
        b["discount_total"] = round(b["discount_total"] + disc_amount, 2)
        b["estimated_cost"] = round(b["estimated_cost"] + sale_cost, 2)
        b["estimated_gross_profit"] = round(b["sales_total"] - b["estimated_cost"], 2)
        b["missing_cost_lines"] += missing_lines

        total_tx += 1
        total_sales += sale_amount
        total_discount += disc_amount
        total_cost += sale_cost
        total_missing += missing_lines

    series = [{"period": k, **v} for k, v in sorted(series_map.items())]
    top_products = sorted(
        product_stats.values(),
        key=lambda item: (item["total_base_qty"], item["total_revenue"], item["transaction_count"]),
        reverse=True,
    )[:50]
    return {
        "summary": {
            "transaction_count": total_tx,
            "sales_total": round(total_sales, 2),
            "discount_total": round(total_discount, 2),
            "estimated_cost": round(total_cost, 2),
            "estimated_gross_profit": round(total_sales - total_cost, 2),
            "missing_cost_lines": total_missing,
        },
        "series": series,
        "top_products": top_products,
    }
