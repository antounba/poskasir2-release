"""Read-only store assistant grounded on SQLAlchemy queries with optional Gemini AI reply."""

from datetime import datetime, timezone
from typing import Any
import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.product_models import ItemProduct, ItemUnit
from app.models.transaction_models import Sale, StockCard
from app.modules.cashbon.service import get_customers_with_cashbon


def mask_token(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 8:
        return "********"
    return f"{value[:4]}****{value[-4:]}"


def get_store_snapshot(db: Session, branch_id: int = 1) -> dict[str, Any]:
    """Read-only summary of today's sales, cashbon total, and low-stock products."""
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_sales = db.scalars(
        select(Sale).where(
            Sale.branch_id == branch_id,
            Sale.status_pembayaran != "Pending",
            Sale.created_at >= today_start,
        )
    ).all()

    total_omzet = sum(float(s.total_bayar or 0) for s in today_sales)
    cashbon_list = get_customers_with_cashbon(db, branch_id)
    total_cashbon = sum(c["sisa_cashbon"] for c in cashbon_list)

    subq = (
        select(StockCard.product_id, func.max(StockCard.id).label("max_id"))
        .where(StockCard.branch_id == branch_id)
        .group_by(StockCard.product_id)
        .subquery()
    )
    stock_rows = dict(
        db.execute(select(StockCard.product_id, StockCard.saldo_stok).join(subq, StockCard.id == subq.c.max_id)).all()
    )
    low_stock = []
    for p in db.scalars(select(ItemProduct).where(ItemProduct.tipe_item == "Barang").order_by(ItemProduct.nama_item.asc())).all():
        saldo = int(stock_rows.get(p.id, 0) or 0)
        if saldo <= int(p.stok_minimal or 5):
            low_stock.append({"nama": p.nama_item, "stok": saldo, "minimal": p.stok_minimal})

    return {
        "today_tx_count": len(today_sales),
        "today_omzet": int(round(total_omzet)),
        "cashbon_customers": len(cashbon_list),
        "total_cashbon": total_cashbon,
        "low_stock_count": len(low_stock),
        "low_stock_sample": low_stock[:10],
    }


async def answer_bot_query(
    db: Session,
    *,
    prompt: str,
    gemini_api_key: str | None = None,
    branch_id: int = 1,
) -> str:
    """Answer owner query using live read-only DB snapshot + optional Gemini formulation."""
    text = (prompt or "").strip()
    snapshot = get_store_snapshot(db, branch_id=branch_id)

    lower = text.lower()
    if any(k in lower for k in ("omzet", "penjualan", "laporan", "ringkasan", "/start", "menu")):
        base_reply = (
            f"Ringkasan Toko Hari Ini:\n"
            f"- Transaksi: {snapshot['today_tx_count']}\n"
            f"- Omzet: Rp {snapshot['today_omzet']:,}\n"
            f"- Total Piutang Cashbon: Rp {snapshot['total_cashbon']:,} ({snapshot['cashbon_customers']} pelanggan)\n"
            f"- Stok Kritis: {snapshot['low_stock_count']} barang"
        )
    elif "stok" in lower:
        items_str = "\n".join(f"- {x['nama']}: {x['stok']} (min {x['minimal']})" for x in snapshot["low_stock_sample"])
        base_reply = f"Barang Stok Kritis ({snapshot['low_stock_count']}):\n{items_str or 'Semua stok aman.'}"
    elif "cashbon" in lower or "piutang" in lower:
        base_reply = f"Total Piutang Cashbon Aktif: Rp {snapshot['total_cashbon']:,} dari {snapshot['cashbon_customers']} pelanggan."
    else:
        rows = db.scalars(
            select(ItemProduct).where(ItemProduct.nama_item.ilike(f"%{text}%")).order_by(desc(ItemProduct.id)).limit(5)
        ).all()
        if rows:
            lines = []
            for p in rows:
                u = db.scalar(select(ItemUnit).where(ItemUnit.product_id == p.id).order_by(desc(ItemUnit.is_default_unit)).limit(1))
                lines.append(f"- {p.nama_item} ({p.kode_item}) HPP Rp {int(float(u.harga_pokok if u else 0)):,}")
            base_reply = "Hasil pencarian produk:\n" + "\n".join(lines)
        else:
            base_reply = (
                f"Omzet hari ini: Rp {snapshot['today_omzet']:,} ({snapshot['today_tx_count']} trx). "
                f"Ketik 'omzet', 'stok', 'cashbon', atau nama barang."
            )

    if gemini_api_key:
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                    params={"key": gemini_api_key},
                    json={
                        "contents": [
                            {
                                "parts": [
                                    {
                                        "text": (
                                            f"Anda asisten pemilik toko POSKasir. Jawab singkat berdasarkan data valid berikut:\n"
                                            f"{snapshot}\n\nPertanyaan: {text}"
                                        )
                                    }
                                ]
                            }
                        ]
                    },
                )
                if resp.status_code == 200:
                    candidates = resp.json().get("candidates") or []
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts") or []
                        if parts and parts[0].get("text"):
                            return str(parts[0]["text"]).strip()
        except Exception:
            pass

    return base_reply
