"""Read-only POSKasir Bot & Gemini AI Assistant (V1 parity for Telegram & WhatsApp)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import re
from typing import Any

import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, selectinload

from app.models.core_models import Customer
from app.models.integration_models import QrisTarikHistory
from app.models.product_models import ItemPrice, ItemProduct, ItemUnit
from app.models.transaction_models import CashbonPayment, Sale, SaleDetail, StockCard

WIB = timezone(timedelta(hours=7))

ALLOWED_ACTIONS: set[str] = {
    "sales_today",
    "sales_month",
    "qris_today",
    "low_stock",
    "cashbon_list",
    "search_product",
    "find_faktur",
    "custom_text",
    "help",
}

DEFAULT_BOT_MENUS: list[dict[str, Any]] = [
    {
        "id": "default_omzet",
        "label": "📊 Omzet Hari Ini",
        "command": "omzet",
        "description": "Ringkasan penjualan hari ini",
        "keywords": "omzet, penjualan, pemasukan, rekap",
        "action": "sales_today",
        "param": "",
        "prompt_text": "",
        "enabled": True,
    },
    {
        "id": "default_menipis",
        "label": "⚠️ Stok Menipis",
        "command": "menipis",
        "description": "Daftar barang stok menipis atau habis",
        "keywords": "menipis, habis, kosong, stok minimal",
        "action": "low_stock",
        "param": "",
        "prompt_text": "",
        "enabled": True,
    },
    {
        "id": "default_cashbon",
        "label": "💳 Daftar Cashbon",
        "command": "cashbon",
        "description": "Rekap cashbon per pelanggan + total",
        "keywords": "cashbon, kasbon, piutang, hutang, bon",
        "action": "cashbon_list",
        "param": "",
        "prompt_text": "Mode Cashbon aktif — ketik nama pelanggan untuk lihat rincian nota-nya.",
        "enabled": True,
    },
    {
        "id": "default_stok",
        "label": "🔍 Cari Barang",
        "command": "stok",
        "description": "Cari stok & harga barang",
        "keywords": "cari barang, stok, harga",
        "action": "search_product",
        "param": "",
        "prompt_text": "Silakan ketik langsung nama barang, merek, kode, atau barcode (contoh: kertas a4).",
        "enabled": True,
    },
    {
        "id": "default_faktur",
        "label": "🧾 Cari Faktur",
        "command": "faktur",
        "description": "Cari detail transaksi berdasarkan nomor faktur",
        "keywords": "cari faktur, faktur, nota, invoice",
        "action": "find_faktur",
        "param": "",
        "prompt_text": "Silakan ketik nomor faktur yang ingin dicari (contoh: KSR-2611).",
        "enabled": True,
    },
    {
        "id": "default_menu",
        "label": "📋 Menu",
        "command": "menu",
        "description": "Tampilkan daftar menu bantuan",
        "keywords": "menu, help, bantuan",
        "action": "help",
        "param": "",
        "prompt_text": "",
        "enabled": True,
    },
]

_STOP_WORDS = {
    "cek", "cari", "carikan", "berapa", "berapaan", "lihat", "info", "tolong", "dong",
    "stok", "stock", "harga", "jual", "beli", "barang", "produk", "ada", "gak", "nggak", "tidak", "ya",
}

_ai_history_map: dict[str, list[dict[str, str]]] = {}
_cached_working_gemini_model: str = "gemini-2.5-flash"
_last_gemini_error: str = ""


def mask_token(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if len(raw) <= 10:
        return "********"
    return f"{raw[:6]}...{raw[-4:]}"


def format_rp(num: float | int | Any) -> str:
    try:
        val = int(round(float(num or 0)))
    except (TypeError, ValueError):
        val = 0
    return f"Rp {val:,}".replace(",", ".")


def format_int_id(num: float | int | Any) -> str:
    try:
        val = int(round(float(num or 0)))
    except (TypeError, ValueError):
        val = 0
    return f"{val:,}".replace(",", ".")


def escape_html(text: Any) -> str:
    return (
        str(text if text is not None else "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def fmt(style: str, text: Any, kind: str = "b") -> str:
    raw = str(text if text is not None else "")
    if style == "wa":
        if kind == "b":
            return f"*{raw}*"
        if kind == "i":
            return f"_{raw}_"
        if kind == "code":
            return f"`{raw}`"
        return raw
    esc = escape_html(raw)
    if kind == "b":
        return f"<b>{esc}</b>"
    if kind == "i":
        return f"<i>{esc}</i>"
    if kind == "code":
        return f"<code>{esc}</code>"
    return esc


def get_local_ymd(offset_days: int = 0) -> str:
    d = datetime.now(WIB) + timedelta(days=offset_days)
    return d.strftime("%Y-%m-%d")


def normalize_ymd(raw: Any, fallback: str) -> str:
    s = str(raw or "").strip()
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else fallback


def _wib_date_bounds_utc(start_ymd: str, end_ymd: str) -> tuple[datetime, datetime]:
    y1, m1, d1 = map(int, start_ymd.split("-"))
    y2, m2, d2 = map(int, end_ymd.split("-"))
    start_wib = datetime(y1, m1, d1, 0, 0, 0, tzinfo=WIB)
    end_wib = datetime(y2, m2, d2, 23, 59, 59, 999999, tzinfo=WIB)
    return start_wib.astimezone(timezone.utc), end_wib.astimezone(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_menus(raw_menus: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_menus, list) or len(raw_menus) == 0:
        return [dict(m) for m in DEFAULT_BOT_MENUS]

    cleaned: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_menus):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        raw_cmd = str(item.get("command") or "").strip().lower().lstrip("/")
        raw_cmd = re.sub(r"[^a-z0-9_]", "", raw_cmd)[:32]
        action = item.get("action") if item.get("action") in ALLOWED_ACTIONS else "custom_text"
        cleaned.append(
            {
                "id": str(item.get("id") or f"menu_{idx + 1}")[:64],
                "label": label[:60],
                "command": raw_cmd,
                "description": str(item.get("description") or label).strip()[:200],
                "keywords": str(item.get("keywords") or "").strip()[:300],
                "action": action,
                "param": str(item.get("param") or "").strip()[:2000],
                "prompt_text": str(item.get("prompt_text") or "").strip()[:500],
                "enabled": item.get("enabled") is not False,
            }
        )
    return cleaned if cleaned else [dict(m) for m in DEFAULT_BOT_MENUS]


def parse_menus(menus_raw: Any) -> list[dict[str, Any]]:
    if not menus_raw:
        return [dict(m) for m in DEFAULT_BOT_MENUS]
    if isinstance(menus_raw, list):
        return normalize_menus(menus_raw)
    if isinstance(menus_raw, str):
        try:
            return normalize_menus(json.loads(menus_raw))
        except Exception:
            return [dict(m) for m in DEFAULT_BOT_MENUS]
    return [dict(m) for m in DEFAULT_BOT_MENUS]


def clean_product_keyword(raw: str) -> list[str]:
    cleaned = re.sub(r"[?!.,]", " ", str(raw or "")).strip()
    tokens = [t for t in cleaned.split() if t and t.lower() not in _STOP_WORDS]
    return tokens if tokens else [t for t in str(raw or "").strip().split() if t]


# ==========================================
# DATA FETCHERS (STRICTLY READ-ONLY)
# ==========================================

def _latest_stock_map(db: Session, branch_id: int | None = None) -> dict[int, int]:
    stmt = select(StockCard.product_id, func.max(StockCard.id).label("max_id"))
    if branch_id is not None:
        stmt = stmt.where(StockCard.branch_id == branch_id)
    subq = stmt.group_by(StockCard.product_id).subquery()
    rows = db.execute(select(StockCard.product_id, StockCard.saldo_stok).join(subq, StockCard.id == subq.c.max_id)).all()
    return {int(pid): int(saldo or 0) for pid, saldo in rows}


def _active_prices_for_product(prod: ItemProduct) -> list[dict[str, Any]]:
    all_prices = sorted(prod.prices, key=lambda pr: (int(pr.min_qty or 1), pr.id))
    mode = (prod.tipe_harga or "").strip()

    def _fmt_price_row(pr: ItemPrice) -> dict[str, Any]:
        raw_type = (pr.tipe_harga or "Berdasarkan Satuan").strip()
        min_qty = int(pr.min_qty or 1)
        label_extra = ""
        if raw_type == "Level Harga" or raw_type.startswith("Level Harga"):
            label_extra = f"L{min_qty}"
        elif raw_type == "Berdasarkan Jumlah" and min_qty > 1:
            label_extra = f">={min_qty}"
        return {
            "unit": pr.unit_name or "Pcs",
            "harga_jual": int(round(float(pr.harga_jual or 0))),
            "min_qty": min_qty,
            "tipe_harga": raw_type,
            "label_extra": label_extra,
        }

    if mode == "Berdasarkan Jumlah":
        filtered = [pr for pr in all_prices if (pr.tipe_harga or "") == "Berdasarkan Jumlah"]
    elif mode == "Level Harga":
        filtered = [pr for pr in all_prices if (pr.tipe_harga or "").startswith("Level Harga")]
    elif mode == "Berdasarkan Satuan":
        filtered = [
            pr for pr in all_prices
            if (pr.tipe_harga or "") != "Berdasarkan Jumlah" and not (pr.tipe_harga or "").startswith("Level Harga")
        ]
    else:
        filtered = all_prices

    chosen = filtered if filtered else all_prices
    return [_fmt_price_row(pr) for pr in chosen]


def fetch_products_data(db: Session, keyword: str, branch_id: int = 1) -> dict[str, Any]:
    tokens = clean_product_keyword(keyword)
    display_kw = " ".join(tokens) or str(keyword or "").strip()
    if not tokens:
        return {"displayKw": display_kw, "fallbackUsed": False, "items": []}

    products = db.scalars(
        select(ItemProduct)
        .options(selectinload(ItemProduct.units), selectinload(ItemProduct.prices))
        .order_by(ItemProduct.nama_item.asc())
    ).all()

    def _haystack(p: ItemProduct) -> str:
        barcodes = " ".join((u.barcode or "") for u in p.units if u.barcode)
        return " ".join(
            [
                p.nama_item or "",
                p.kode_item or "",
                p.jenis or "",
                p.merek or "",
                p.rak or "",
                p.keterangan or "",
                barcodes,
            ]
        ).lower()

    lower_tokens = [t.lower() for t in tokens]
    matched = [p for p in products if all(tok in _haystack(p) for tok in lower_tokens)]
    fallback_used = False

    if not matched and len(lower_tokens) > 1:
        long_tokens = [t for t in lower_tokens if len(t) >= 2]
        if long_tokens:
            matched = [p for p in products if any(tok in _haystack(p) for tok in long_tokens)]
            if matched:
                fallback_used = True

    matched = matched[:12]
    if not matched:
        return {"displayKw": display_kw, "fallbackUsed": fallback_used, "items": []}

    stock_map = _latest_stock_map(db, branch_id=branch_id)
    items = []
    for p in matched:
        is_jasa = (p.tipe_item or "").strip().lower() == "jasa"
        items.append(
            {
                "kode_item": p.kode_item or "",
                "nama_item": p.nama_item or "",
                "tipe_item": p.tipe_item or "Barang",
                "jenis": p.jenis or "",
                "merek": p.merek or "",
                "rak": p.rak or "",
                "stok": 0 if is_jasa else stock_map.get(p.id, 0),
                "stok_minimal": int(p.stok_minimal or 0),
                "prices": _active_prices_for_product(p),
            }
        )
    return {"displayKw": display_kw, "fallbackUsed": fallback_used, "items": items}


def fetch_low_stock_data(db: Session, limit: int = 15, branch_id: int = 1) -> list[dict[str, Any]]:
    safe_limit = min(30, max(1, int(limit or 15)))
    stock_map = _latest_stock_map(db, branch_id=branch_id)
    products = db.scalars(
        select(ItemProduct)
        .where(func.lower(func.coalesce(ItemProduct.tipe_item, "barang")) != "jasa")
        .order_by(ItemProduct.nama_item.asc())
    ).all()

    low: list[dict[str, Any]] = []
    for p in products:
        if (p.status_jual or "Masih dijual").strip().lower() != "masih dijual":
            continue
        saldo = stock_map.get(p.id, 0)
        stok_min = int(p.stok_minimal if p.stok_minimal is not None else 5)
        if saldo <= stok_min:
            low.append(
                {
                    "kode_item": p.kode_item or "",
                    "nama_item": p.nama_item or "",
                    "stok": saldo,
                    "stok_minimal": stok_min,
                }
            )
    low.sort(key=lambda x: (x["stok"], x["nama_item"].lower()))
    return low[:safe_limit]


def _sales_in_range(db: Session, start_ymd: str, end_ymd: str, branch_id: int | None = None) -> list[Sale]:
    start_utc, end_utc = _wib_date_bounds_utc(start_ymd, end_ymd)
    stmt = select(Sale).where(Sale.status_pembayaran != "Pending")
    if branch_id is not None:
        stmt = stmt.where(Sale.branch_id == branch_id)
    rows = db.scalars(stmt).all()
    out: list[Sale] = []
    for s in rows:
        dt = _as_utc(s.created_at)
        if dt is not None and start_utc <= dt <= end_utc:
            out.append(s)
    return out


def fetch_sales_analytics(db: Session, start_date: str | None, end_date: str | None, branch_id: int = 1) -> dict[str, Any]:
    today = get_local_ymd()
    start = normalize_ymd(start_date, today)
    end = normalize_ymd(end_date, start)
    sales = _sales_in_range(db, start, end, branch_id=branch_id)

    total_omzet = 0.0
    total_diskon = 0.0
    total_cashbon = 0.0
    total_lunas = 0.0
    total_qris = 0.0
    total_tunai = 0.0

    for s in sales:
        amt = float(s.total_bayar or 0)
        total_omzet += amt
        total_diskon += float(s.diskon or 0)
        if (s.status_pembayaran or "").strip().lower() == "cashbon":
            total_cashbon += amt
        else:
            total_lunas += amt
        metode = (s.metode_pembayaran or "").lower()
        if "qris" in metode:
            total_qris += amt
        if "tunai" in metode:
            total_tunai += amt

    return {
        "startDate": start,
        "endDate": end,
        "total_tx": len(sales),
        "total_omzet": int(round(total_omzet)),
        "total_lunas": int(round(total_lunas)),
        "total_cashbon": int(round(total_cashbon)),
        "total_diskon": int(round(total_diskon)),
        "total_qris": int(round(total_qris)),
        "total_tunai": int(round(total_tunai)),
    }


def fetch_top_selling_products(
    db: Session,
    start_date: str | None,
    end_date: str | None,
    limit: int = 10,
    branch_id: int = 1,
) -> dict[str, Any]:
    today = get_local_ymd()
    start = normalize_ymd(start_date, today)
    end = normalize_ymd(end_date, start)
    safe_limit = min(20, max(1, int(limit or 10)))

    sales = _sales_in_range(db, start, end, branch_id=branch_id)
    sale_ids = [s.id for s in sales]
    if not sale_ids:
        return {"startDate": start, "endDate": end, "items": []}

    details = db.scalars(select(SaleDetail).where(SaleDetail.sale_id.in_(sale_ids))).all()
    prod_ids = {d.product_id for d in details}
    prods = {
        p.id: p
        for p in db.scalars(select(ItemProduct).where(ItemProduct.id.in_(prod_ids))).all()
    } if prod_ids else {}

    agg: dict[int, dict[str, Any]] = {}
    for d in details:
        p = prods.get(d.product_id)
        entry = agg.setdefault(
            d.product_id,
            {
                "nama_item": p.nama_item if p else f"Produk #{d.product_id}",
                "kode_item": (p.kode_item or "") if p else "",
                "total_qty": 0,
                "total_omzet": 0.0,
            },
        )
        entry["total_qty"] += int(d.qty or 0)
        entry["total_omzet"] += float(d.subtotal or 0)

    ranked = sorted(agg.values(), key=lambda x: (-x["total_qty"], -x["total_omzet"]))[:safe_limit]
    for item in ranked:
        item["total_omzet"] = int(round(item["total_omzet"]))
    return {"startDate": start, "endDate": end, "items": ranked}


def fetch_top_customers(
    db: Session,
    start_date: str | None,
    end_date: str | None,
    limit: int = 10,
    branch_id: int = 1,
) -> dict[str, Any]:
    today = get_local_ymd()
    start = normalize_ymd(start_date, today)
    end = normalize_ymd(end_date, start)
    safe_limit = min(20, max(1, int(limit or 10)))

    sales = _sales_in_range(db, start, end, branch_id=branch_id)
    if not sales:
        return {"startDate": start, "endDate": end, "customers": []}

    cust_ids = {s.customer_id for s in sales if s.customer_id}
    cust_map = {
        c.id: (c.nama or "").strip() or "Cash / Umum"
        for c in db.scalars(select(Customer).where(Customer.id.in_(cust_ids))).all()
    } if cust_ids else {}

    agg: dict[str, dict[str, Any]] = {}
    for s in sales:
        cname = cust_map.get(s.customer_id, "Cash / Umum") if s.customer_id else "Cash / Umum"
        entry = agg.setdefault(cname, {"nama_pelanggan": cname, "total_nota": 0, "total_belanja": 0.0})
        entry["total_nota"] += 1
        entry["total_belanja"] += float(s.total_bayar or 0)

    ranked = sorted(agg.values(), key=lambda x: -x["total_belanja"])[:safe_limit]
    for c in ranked:
        c["total_belanja"] = int(round(c["total_belanja"]))
    return {"startDate": start, "endDate": end, "customers": ranked}


def fetch_inventory_overview(db: Session, branch_id: int = 1) -> dict[str, Any]:
    stock_map = _latest_stock_map(db, branch_id=branch_id)
    products = db.scalars(
        select(ItemProduct).options(selectinload(ItemProduct.units))
    ).all()

    total_sku = len(products)
    total_jasa = 0
    total_stok_unit = 0
    low_stock_count = 0
    estimasi_nilai_modal = 0.0

    for p in products:
        if (p.tipe_item or "barang").strip().lower() == "jasa":
            total_jasa += 1
            continue
        saldo = max(0, stock_map.get(p.id, 0))
        total_stok_unit += saldo
        if stock_map.get(p.id, 0) <= int(p.stok_minimal if p.stok_minimal is not None else 5):
            low_stock_count += 1
        units_sorted = sorted(p.units, key=lambda u: (-int(u.is_default_unit or 0), u.id))
        hpp = float(units_sorted[0].harga_pokok or 0) if units_sorted else 0.0
        estimasi_nilai_modal += saldo * hpp

    return {
        "total_sku": total_sku,
        "total_jasa": total_jasa,
        "total_stok_unit": total_stok_unit,
        "low_stock_count": low_stock_count,
        "estimasi_nilai_modal": int(round(estimasi_nilai_modal)),
    }


def fetch_cashbon_data(db: Session, customer_keyword: str = "", branch_id: int = 1) -> dict[str, Any]:
    clean_kw = str(customer_keyword or "").strip()
    sales = db.scalars(
        select(Sale)
        .options(selectinload(Sale.cashbon_payments))
        .where(
            Sale.branch_id == branch_id,
            Sale.status_pembayaran != "Lunas",
            Sale.status_pembayaran != "Pending",
        )
        .order_by(desc(Sale.created_at))
    ).all()

    cust_ids = {s.customer_id for s in sales if s.customer_id}
    cust_map = {
        c.id: (c.nama or "").strip() or "Pelanggan Umum"
        for c in db.scalars(select(Customer).where(Customer.id.in_(cust_ids))).all()
    } if cust_ids else {}

    unpaid_rows = []
    for s in sales:
        paid_installments = sum(float(cp.jumlah_bayar or 0) for cp in s.cashbon_payments)
        terbayar = float(s.jumlah_uang or 0) + paid_installments
        sisa = float(s.total_bayar or 0) - terbayar
        if sisa <= 0.5:
            continue
        nama_pel = cust_map.get(s.customer_id, "Pelanggan Umum") if s.customer_id else "Pelanggan Umum"
        unpaid_rows.append(
            {
                "customer_id": s.customer_id or 0,
                "nama_pelanggan": nama_pel,
                "no_faktur": s.no_faktur or "-",
                "sisa": int(round(sisa)),
                "keterangan": s.keterangan or "",
                "created_at": s.created_at,
            }
        )

    if clean_kw:
        kw_low = clean_kw.lower()
        filtered = [
            r for r in unpaid_rows
            if kw_low in r["nama_pelanggan"].lower()
            or kw_low in r["keterangan"].lower()
            or kw_low in r["no_faktur"].lower()
        ][:30]

        grouped: dict[str, dict[str, Any]] = {}
        grand_total = 0
        for r in filtered:
            key = r["nama_pelanggan"]
            entry = grouped.setdefault(key, {"nama": key, "total_sisa": 0, "notas": []})
            entry["total_sisa"] += r["sisa"]
            grand_total += r["sisa"]
            dt_wib = _as_utc(r["created_at"]).astimezone(WIB) if r["created_at"] else None
            entry["notas"].append(
                {
                    "no_faktur": r["no_faktur"],
                    "sisa": r["sisa"],
                    "tanggal": dt_wib.strftime("%d/%m/%Y") if dt_wib else "-",
                }
            )
        return {
            "mode": "detail",
            "keyword": clean_kw,
            "customers": sorted(grouped.values(), key=lambda x: x["nama"].lower()),
            "grand_total": grand_total,
        }

    by_cust: dict[tuple[int, str], dict[str, Any]] = {}
    grand_total = 0
    for r in unpaid_rows:
        ckey = (r["customer_id"], r["nama_pelanggan"])
        entry = by_cust.setdefault(
            ckey,
            {"nama_pelanggan": r["nama_pelanggan"], "total_nota": 0, "total_sisa": 0},
        )
        entry["total_nota"] += 1
        entry["total_sisa"] += r["sisa"]
        grand_total += r["sisa"]

    customers = sorted(by_cust.values(), key=lambda x: (-x["total_sisa"], x["nama_pelanggan"].lower()))
    return {"mode": "grouped", "customers": customers, "grand_total": grand_total}


def fetch_qris_analytics(db: Session, start_date: str | None, end_date: str | None, branch_id: int = 1) -> dict[str, Any]:
    today = get_local_ymd()
    start = normalize_ymd(start_date, today)
    end = normalize_ymd(end_date, start)

    sales = _sales_in_range(db, start, end, branch_id=branch_id)
    qris_sales = [s for s in sales if "qris" in (s.metode_pembayaran or "").lower()]

    start_utc, end_utc = _wib_date_bounds_utc(start, end)
    tarik_all = db.scalars(select(QrisTarikHistory).where(QrisTarikHistory.branch_id == branch_id)).all()
    tarik_rows = [
        t for t in tarik_all
        if _as_utc(t.created_at) is not None and start_utc <= _as_utc(t.created_at) <= end_utc
    ]

    return {
        "startDate": start,
        "endDate": end,
        "pos_qris_count": len(qris_sales),
        "pos_qris_total": int(round(sum(float(s.total_bayar or 0) for s in qris_sales))),
        "tarik_qris_count": len(tarik_rows),
        "tarik_qris_nominal": int(round(sum(float(t.nominal or 0) for t in tarik_rows))),
        "tarik_qris_admin": int(round(sum(float(t.biaya_admin or 0) for t in tarik_rows))),
        "tarik_qris_total": int(round(sum(float(t.total_terima or 0) for t in tarik_rows))),
    }


def fetch_faktur_data(db: Session, faktur_query: str, branch_id: int = 1) -> list[dict[str, Any]]:
    clean = str(faktur_query or "").strip()
    if not clean:
        return []
    rows = db.scalars(
        select(Sale)
        .options(selectinload(Sale.details))
        .where(Sale.branch_id == branch_id, Sale.no_faktur.ilike(f"%{clean}%"))
        .order_by(desc(Sale.id))
        .limit(5)
    ).all()
    if not rows:
        return []

    cust_ids = {r.customer_id for r in rows if r.customer_id}
    cust_map = {
        c.id: (c.nama or "").strip() or "Cash / Umum"
        for c in db.scalars(select(Customer).where(Customer.id.in_(cust_ids))).all()
    } if cust_ids else {}

    prod_ids = {d.product_id for r in rows for d in r.details}
    prod_map = {
        p.id: p.nama_item
        for p in db.scalars(select(ItemProduct).where(ItemProduct.id.in_(prod_ids))).all()
    } if prod_ids else {}

    result = []
    for r in rows:
        result.append(
            {
                "no_faktur": r.no_faktur,
                "pelanggan": cust_map.get(r.customer_id, "Cash / Umum") if r.customer_id else "Cash / Umum",
                "total_bayar": int(round(float(r.total_bayar or 0))),
                "metode_pembayaran": r.metode_pembayaran or "Tunai",
                "status_pembayaran": r.status_pembayaran or "Lunas",
                "keterangan": r.keterangan or "",
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "items": [
                    {
                        "nama_item": prod_map.get(d.product_id, f"Produk #{d.product_id}"),
                        "qty": int(d.qty or 0),
                        "harga_satuan": int(round(float(d.harga_satuan or 0))),
                        "subtotal": int(round(float(d.subtotal or 0))),
                    }
                    for d in r.details
                ],
            }
        )
    return result


# ==========================================
# FORMATTED DETERMINISTIC REPLIES (V1 PARITY)
# ==========================================

def query_products(db: Session, keyword: str, style: str = "html", branch_id: int = 1) -> str:
    data = fetch_products_data(db, keyword, branch_id=branch_id)
    display_kw = data["displayKw"]
    fallback_used = data["fallbackUsed"]
    items = data["items"]

    if not display_kw:
        return f"Ketik nama, merek, rak, kode, atau barcode barang yang ingin dicari (contoh: {fmt(style, 'kertas a4', 'code')})."
    if not items:
        return "\n".join(
            [
                f'Barang dengan kata kunci "{fmt(style, display_kw, "b")}" tidak ditemukan.',
                "",
                fmt(style, "Tips Pencarian:", "b"),
                f"• Cukup ketik 1–2 kata kunci (misal: {fmt(style, 'kertas', 'code')}, {fmt(style, 'epson', 'code')})",
                "• Bisa cari berdasarkan nama, merek, rak, kode item, atau barcode.",
            ]
        )

    lines = []
    for i, r in enumerate(items[:10], 1):
        is_jasa = str(r["tipe_item"] or "").lower() == "jasa"
        stok_str = "Jasa" if is_jasa else format_int_id(r["stok"])
        if r["prices"]:
            price_parts = []
            for pr in r["prices"][:3]:
                u = str(pr["unit"]) if style == "wa" else escape_html(pr["unit"])
                extra = f" ({pr['label_extra']})" if pr.get("label_extra") else ""
                price_parts.append(f"{u}{extra}: {fmt(style, format_rp(pr['harga_jual']), 'b')}")
            price_str = " | ".join(price_parts)
        else:
            price_str = "Harga belum diset"
        meta_parts = [r["kode_item"], r["merek"], f"Rak {r['rak']}" if r["rak"] else ""]
        meta_raw = " · ".join(x for x in meta_parts if x)
        meta_fmt = f" {fmt(style, f'({meta_raw})', 'i')}" if meta_raw else ""
        lines.append(
            f"{i}. {fmt(style, r['nama_item'], 'b')}{meta_fmt}\n"
            f"   Stok: {fmt(style, stok_str, 'b')} | {price_str}"
        )

    header = (
        fmt(style, f'Barang Mirip ("{display_kw}")', "b")
        if fallback_used
        else fmt(style, f'Hasil Pencarian Barang ("{display_kw}")', "b")
    )
    return f"{header}\n\n" + "\n".join(lines)


def query_low_stock(db: Session, style: str = "html", branch_id: int = 1) -> str:
    rows = fetch_low_stock_data(db, limit=15, branch_id=branch_id)
    if not rows:
        return "Semua stok barang dalam kondisi aman (tidak ada yang di bawah stok minimal)."
    lines = [
        f"{i}. {fmt(style, r['nama_item'], 'b')} — Sisa: {fmt(style, format_int_id(r['stok']), 'b')} (Min: {int(r['stok_minimal'])})"
        for i, r in enumerate(rows, 1)
    ]
    return f"{fmt(style, 'Daftar Barang Stok Menipis / Habis', 'b')}\n\n" + "\n".join(lines)


def query_today_sales(db: Session, style: str = "html", branch_id: int = 1) -> str:
    today = get_local_ymd()
    s = fetch_sales_analytics(db, today, today, branch_id=branch_id)
    return "\n".join(
        [
            fmt(style, "Ringkasan Penjualan Hari Ini", "b"),
            f"• Jumlah Transaksi: {fmt(style, format_int_id(s['total_tx']), 'b')} nota",
            f"• Total Omzet: {fmt(style, format_rp(s['total_omzet']), 'b')}",
            f"• Total Lunas: {fmt(style, format_rp(s['total_lunas']), 'b')}",
            f"• Total Cashbon: {fmt(style, format_rp(s['total_cashbon']), 'b')}",
            f"• Total Diskon: {format_rp(s['total_diskon'])}",
        ]
    )


def query_monthly_sales(db: Session, style: str = "html", branch_id: int = 1) -> str:
    today = get_local_ymd()
    start_month = f"{today[:7]}-01"
    s = fetch_sales_analytics(db, start_month, today, branch_id=branch_id)
    return "\n".join(
        [
            fmt(style, "Ringkasan Penjualan Bulan Ini", "b"),
            f"• Jumlah Transaksi: {fmt(style, format_int_id(s['total_tx']), 'b')} nota",
            f"• Total Omzet: {fmt(style, format_rp(s['total_omzet']), 'b')}",
            f"• Total Lunas: {fmt(style, format_rp(s['total_lunas']), 'b')}",
            f"• Total Cashbon: {fmt(style, format_rp(s['total_cashbon']), 'b')}",
            f"• Total Diskon: {format_rp(s['total_diskon'])}",
        ]
    )


def query_qris_today(db: Session, style: str = "html", branch_id: int = 1) -> str:
    today = get_local_ymd()
    q = fetch_qris_analytics(db, today, today, branch_id=branch_id)
    pos_cnt = f"{q['pos_qris_count']}x"
    tarik_cnt = f"{q['tarik_qris_count']}x"
    return "\n".join(
        [
            fmt(style, "Rekap QRIS Hari Ini", "b"),
            f"• Pembayaran Kasir QRIS: {fmt(style, pos_cnt, 'b')} — {fmt(style, format_rp(q['pos_qris_total']), 'b')}",
            (
                f"• Tarik QRIS: {fmt(style, tarik_cnt, 'b')} — "
                f"Nominal {fmt(style, format_rp(q['tarik_qris_nominal']), 'b')} "
                f"(Admin: {format_rp(q['tarik_qris_admin'])}, Total Masuk: {fmt(style, format_rp(q['tarik_qris_total']), 'b')})"
            ),
        ]
    )


def query_cashbon_list(db: Session, customer_keyword: str = "", style: str = "html", branch_id: int = 1) -> str:
    res = fetch_cashbon_data(db, customer_keyword, branch_id=branch_id)
    if res["mode"] == "detail":
        if not res["customers"]:
            return f'Cashbon untuk "{fmt(style, customer_keyword, "b")}" tidak ditemukan.'
        blocks = []
        for g in res["customers"]:
            nota_lines = "\n".join(
                f"   • {fmt(style, n['no_faktur'], 'code')} ({n['tanggal']}): {fmt(style, format_rp(n['sisa']), 'b')}"
                for n in g["notas"]
            )
            blocks.append(
                f"👤 {fmt(style, g['nama'], 'b')} ({len(g['notas'])} nota) — Total: {fmt(style, format_rp(g['total_sisa']), 'b')}\n{nota_lines}"
            )
        return "\n".join(
            [
                fmt(style, f'Detail Cashbon ("{customer_keyword}")', "b"),
                "",
                "\n\n".join(blocks),
                "",
                fmt(style, f"Total Sisa: {format_rp(res['grand_total'])}", "b"),
                fmt(style, "Mode Cashbon aktif — ketik nama pelanggan lain untuk cek rinciannya.", "i"),
            ]
        )

    if not res["customers"]:
        return "Tidak ada transaksi Cashbon yang belum lunas saat ini."
    shown = res["customers"][:25]
    lines = [
        f"{i}. {fmt(style, r['nama_pelanggan'], 'b')} ({r['total_nota']} nota)\n   Total Sisa: {fmt(style, format_rp(r['total_sisa']), 'b')}"
        for i, r in enumerate(shown, 1)
    ]
    extra_count = len(res["customers"]) - 25
    extra_note = (
        f"\n{fmt(style, f'...dan {extra_count} pelanggan lainnya', 'i')}"
        if extra_count > 0
        else ""
    )
    grand_total_label = f"Total Keseluruhan Cashbon: {format_rp(res['grand_total'])}"
    return "\n".join(
        [
            fmt(style, f"Rekap Cashbon Per Pelanggan ({len(res['customers'])} pelanggan)", "b"),
            "",
            "\n".join(lines) + extra_note,
            "",
            f"💰 {fmt(style, grand_total_label, 'b')}",
            fmt(style, "Mode Cashbon aktif — ketik nama pelanggan untuk lihat rincian nota-nya.", "i"),
        ]
    )


def query_faktur(db: Session, faktur_query: str, style: str = "html", branch_id: int = 1) -> str:
    rows = fetch_faktur_data(db, faktur_query, branch_id=branch_id)
    if not rows:
        return f'Faktur dengan kata kunci "{fmt(style, faktur_query, "b")}" tidak ditemukan.'
    blocks = []
    for r in rows:
        block_lines = [
            f"• {fmt(style, r['no_faktur'], 'code')} ({r['status_pembayaran']})",
            f"  Pelanggan: {fmt(style, r['pelanggan'], 'b')}",
            f"  Total: {fmt(style, format_rp(r['total_bayar']), 'b')} ({r['metode_pembayaran']})",
        ]
        if r["keterangan"]:
            ket = r["keterangan"] if style == "wa" else escape_html(r["keterangan"])
            block_lines.append(f"  Ket: {ket}")
        blocks.append("\n".join(block_lines))
    return f"{fmt(style, 'Hasil Pencarian Faktur', 'b')}\n\n" + "\n\n".join(blocks)


# ==========================================
# GEMINI FREEFORM AI ASSISTANT (READ-ONLY)
# ==========================================

async def _call_gemini_single_model(
    gemini_api_key: str,
    model_name: str,
    prompt: str,
    max_output_tokens: int = 1500,
    temperature: float = 0.2,
    extra_gen_config: dict[str, Any] | None = None,
) -> str:
    clean_model = re.sub(r"^models/", "", str(model_name or ""))
    gen_config: dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": max(1024, int(max_output_tokens or 1024)),
        **(extra_gen_config or {}),
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            params={"key": gemini_api_key},
            json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen_config},
        )
        data = resp.json() if resp.content else {}
        if (resp.status_code >= 400 or data.get("error")) and extra_gen_config:
            err_msg = str((data.get("error") or {}).get("message") or "").lower()
            if resp.status_code == 400 or any(k in err_msg for k in ("thinking", "responsemimetype", "unknown name", "invalid argument")):
                resp = await client.post(
                    url,
                    params={"key": gemini_api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": temperature,
                            "maxOutputTokens": max(2048, int(max_output_tokens or 2048)),
                        },
                    },
                )
                data = resp.json() if resp.content else {}

    if resp.status_code >= 400 or data.get("error"):
        err = RuntimeError((data.get("error") or {}).get("message") or f"Gemini HTTP {resp.status_code}")
        setattr(err, "status_code", resp.status_code)
        raise err

    candidates = data.get("candidates") or []
    parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
    text_parts = [p["text"] for p in parts if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str)]
    if text_parts:
        return "".join(text_parts)
    if parts and isinstance(parts[0], dict) and parts[0].get("text"):
        return str(parts[0]["text"])
    return ""


_NON_TEXT_GEMINI_RE = re.compile(
    r"(tts|image|audio|live|embed|vision|robotics|computer-use|omni|aqa|bison|gecko|imagen|veo|lyria)",
    re.I,
)


async def _discover_gemini_flash_models(gemini_api_key: str) -> list[str]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": gemini_api_key},
        )
        data = resp.json() if resp.content else {}
    models = data.get("models") if isinstance(data.get("models"), list) else []
    names: list[str] = []
    for m in models:
        if not isinstance(m, dict):
            continue
        if "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        clean = re.sub(r"^models/", "", str(m.get("name") or "")).strip()
        if not clean or "flash" not in clean.lower():
            continue
        if _NON_TEXT_GEMINI_RE.search(clean):
            continue
        names.append(clean)

    def _rank(name: str) -> tuple[int, str]:
        low = name.lower()
        if low == "gemini-flash-lite-latest":
            return (0, low)
        if low == "gemini-flash-latest":
            return (1, low)
        if "3.5-flash-lite" in low:
            return (2, low)
        if "3.5-flash" in low:
            return (3, low)
        if "3.1-flash" in low or "3-flash" in low:
            return (4, low)
        if "2.5-flash" in low:
            return (5, low)
        if "latest" in low:
            return (6, low)
        return (7, low)

    return sorted(dict.fromkeys(names), key=_rank)


def _is_retryable_gemini_model_error(err: Exception) -> bool:
    code = getattr(err, "status_code", None)
    msg = str(err).lower()
    if code in (404, 429, 503):
        return True
    if code == 400 and ("modalit" in msg or "not supported" in msg):
        return True
    return any(
        k in msg
        for k in (
            "no longer available",
            "not found",
            "high demand",
            "overloaded",
            "response modalities",
        )
    )


async def call_gemini_text(
    gemini_api_key: str,
    prompt: str,
    max_output_tokens: int = 1500,
    temperature: float = 0.2,
    extra_gen_config: dict[str, Any] | None = None,
) -> str:
    global _cached_working_gemini_model, _last_gemini_error
    candidates: list[str] = []
    for m in (
        _cached_working_gemini_model,
        "gemini-flash-lite-latest",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-flash-latest",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
    ):
        if m and m not in candidates:
            candidates.append(m)

    last_err: Exception | None = None
    for model in candidates:
        try:
            text = await _call_gemini_single_model(
                gemini_api_key, model, prompt, max_output_tokens, temperature, extra_gen_config
            )
            _cached_working_gemini_model = model
            _last_gemini_error = ""
            return text
        except Exception as err:
            last_err = err
            if _is_retryable_gemini_model_error(err):
                continue
            _last_gemini_error = str(err)
            raise

    try:
        discovered_list = await _discover_gemini_flash_models(gemini_api_key)
    except Exception:
        discovered_list = []

    for discovered in discovered_list:
        if discovered in candidates:
            continue
        try:
            text = await _call_gemini_single_model(
                gemini_api_key, discovered, prompt, max_output_tokens, temperature, extra_gen_config
            )
            _cached_working_gemini_model = discovered
            _last_gemini_error = ""
            return text
        except Exception as err:
            last_err = err
            if _is_retryable_gemini_model_error(err):
                continue
            _last_gemini_error = str(err)
            raise

    _last_gemini_error = str(last_err) if last_err else "Model Gemini tidak tersedia."
    raise last_err or RuntimeError("Model Gemini tidak tersedia.")


def _execute_ai_tool(
    db: Session,
    name: str,
    args: dict[str, Any] | None,
    menus: list[dict[str, Any]],
    branch_id: int = 1,
) -> Any:
    a = args or {}
    today = get_local_ymd()
    yesterday = get_local_ymd(-1)
    week_ago = get_local_ymd(-6)
    month_start = f"{today[:7]}-01"

    if name == "sales_analytics":
        return fetch_sales_analytics(db, a.get("startDate") or today, a.get("endDate") or a.get("startDate") or today, branch_id=branch_id)
    if name == "top_products":
        return fetch_top_selling_products(db, a.get("startDate") or week_ago, a.get("endDate") or today, a.get("limit") or 10, branch_id=branch_id)
    if name == "top_customers":
        return fetch_top_customers(db, a.get("startDate") or month_start, a.get("endDate") or today, a.get("limit") or 10, branch_id=branch_id)
    if name == "inventory_overview":
        return fetch_inventory_overview(db, branch_id=branch_id)
    if name == "search_products":
        return fetch_products_data(db, str(a.get("keyword") or ""), branch_id=branch_id)
    if name == "low_stock":
        return fetch_low_stock_data(db, int(a.get("limit") or 15), branch_id=branch_id)
    if name == "cashbon_summary":
        return fetch_cashbon_data(db, str(a.get("customerKeyword") or ""), branch_id=branch_id)
    if name == "qris_summary":
        return fetch_qris_analytics(db, a.get("startDate") or today, a.get("endDate") or a.get("startDate") or today, branch_id=branch_id)
    if name == "find_faktur":
        return fetch_faktur_data(db, str(a.get("query") or ""), branch_id=branch_id)
    if name == "custom_menus":
        return [
            {"label": m["label"], "command": m["command"], "content": m["param"]}
            for m in normalize_menus(menus)
            if m["enabled"] and m["action"] == "custom_text"
        ]
    return {"note": f"Referensi tanggal: hari ini={today}, kemarin={yesterday}, awal_bulan={month_start}"}


async def run_gemini_assistant(
    db: Session,
    *,
    gemini_api_key: str | None,
    user_text: str,
    sender_key: str,
    menus: list[dict[str, Any]],
    style: str = "html",
    branch_id: int = 1,
) -> str | None:
    global _last_gemini_error
    if not gemini_api_key:
        return None

    today = get_local_ymd()
    yesterday = get_local_ymd(-1)
    week_ago = get_local_ymd(-6)
    month_start = f"{today[:7]}-01"

    history = _ai_history_map.get(sender_key) or []
    history_text = "\n".join(f"{h['role']}: {h['text']}" for h in history[-6:])

    planner_prompt = (
        f"Kamu adalah perencana tool AI untuk sistem POS Kasir Indonesia (READ-ONLY).\n"
        f"Tanggal hari ini (WIB): {today} | Kemarin: {yesterday} | 7 hari terakhir: {week_ago} s/d {today} | Awal bulan ini: {month_start}.\n\n"
        f"Riwayat chat terakhir:\n{history_text or '(kosong)'}\n\n"
        f'Pesan pemilik toko saat ini: "{user_text}"\n\n'
        f"Pilih 1 s/d 3 tool yang paling tepat untuk menjawab pertanyaan di atas, dan balas HANYA JSON valid tanpa markdown:\n"
        f'{{"tools":[{{"name":"...","args":{{...}}}}]}}\n\n'
        f"Daftar tool tersedia:\n"
        f'- "sales_analytics": {{"startDate":"YYYY-MM-DD","endDate":"YYYY-MM-DD"}} -> omzet, jumlah nota, lunas, cashbon, diskon, tunai, qris pada rentang tanggal.\n'
        f'- "top_products": {{"startDate":"YYYY-MM-DD","endDate":"YYYY-MM-DD","limit":10}} -> barang paling laku / terlaris.\n'
        f'- "top_customers": {{"startDate":"YYYY-MM-DD","endDate":"YYYY-MM-DD","limit":10}} -> pelanggan dengan belanja terbanyak.\n'
        f'- "inventory_overview": {{}} -> ringkasan total SKU barang, total stok fisik, jumlah stok menipis, estimasi nilai modal stok.\n'
        f'- "search_products": {{"keyword":"kata kunci singkat"}} -> cek stok, harga jual per satuan, merek, rak, kode item.\n'
        f'- "low_stock": {{"limit":15}} -> daftar barang stok menipis / habis.\n'
        f'- "cashbon_summary": {{"customerKeyword":""}} -> rekap piutang cashbon per pelanggan (atau filter nama pelanggan jika ditanyakan).\n'
        f'- "qris_summary": {{"startDate":"YYYY-MM-DD","endDate":"YYYY-MM-DD"}} -> rekap pembayaran QRIS & Tarik QRIS.\n'
        f'- "find_faktur": {{"query":"KSR-..."}} -> detail nota/faktur & daftar itemnya.\n'
        f'- "custom_menus": {{}} -> info/SOP/promo kustom yang dibuat owner di pengaturan bot.\n'
        f'- "direct_chat": {{}} -> jika sapaan/pertanyaan umum tanpa butuh data DB.'
    )

    try:
        plan_raw = await call_gemini_text(
            gemini_api_key,
            planner_prompt,
            max_output_tokens=1024,
            temperature=0.0,
            extra_gen_config={"thinkingConfig": {"thinkingBudget": 0}, "responseMimeType": "application/json"},
        )
        cleaned_raw = re.sub(r"```json|```", "", plan_raw, flags=re.I).strip()
        match = re.search(r"\{[\s\S]*\}", cleaned_raw)
        if not match:
            _last_gemini_error = f"Planner JSON tidak terbaca: {plan_raw[:100]}"
            return None
        plan = json.loads(match.group(0))
        tools = plan.get("tools")[:3] if isinstance(plan.get("tools"), list) else []

        gathered: dict[str, Any] = {}
        for idx, t in enumerate(tools, 1):
            if not isinstance(t, dict):
                continue
            tname = t.get("name")
            if not tname or tname == "direct_chat":
                continue
            gathered[f"{tname}_{idx}"] = _execute_ai_tool(db, str(tname), t.get("args"), menus, branch_id=branch_id)

        format_rule = (
            "Gunakan format WhatsApp yang rapi (*tebal*, _miring_, `kode`, poin bullet •). JANGAN pakai tag HTML <b> atau <code>."
            if style == "wa"
            else "Gunakan format Telegram HTML yang valid SAJA (<b>tebal</b>, <i>miring</i>, <code>kode</code>). Jangan gunakan markdown ** atau #."
        )

        answer_prompt = (
            f"Kamu adalah Asisten AI Pribadi untuk pemilik toko POS Kasir.\n"
            f"Jawab pertanyaan user dengan ramah, jelas, ringkas, dan profesional dalam Bahasa Indonesia.\n"
            f"ATURAN KETAT:\n"
            f"1. Gunakan HANYA angka dan fakta dari DATA REAL DATABASE di bawah. Dilarang mengarang angka atau barang.\n"
            f"2. Jika data kosong atau tidak ditemukan, katakan apa adanya dengan sopan.\n"
            f"3. Format angka Rupiah rapi (contoh: Rp 125.000).\n"
            f"4. {format_rule}\n\n"
            f"Riwayat chat:\n{history_text or '(kosong)'}\n\n"
            f'Pertanyaan user: "{user_text}"\n\n'
            f"DATA REAL DATABASE (JSON):\n{json.dumps(gathered, ensure_ascii=False, default=str)}"
        )

        final_reply = (
            await call_gemini_text(
                gemini_api_key,
                answer_prompt,
                max_output_tokens=1500,
                temperature=0.25,
                extra_gen_config={"thinkingConfig": {"thinkingBudget": 0}},
            )
        ).strip()
        if not final_reply:
            return None

        next_history = (
            history
            + [
                {"role": "User", "text": user_text[:200]},
                {"role": "AI", "text": re.sub(r"<[^>]+>", "", final_reply)[:260]},
            ]
        )[-6:]
        _ai_history_map[sender_key] = next_history
        return final_reply
    except Exception as err:
        _last_gemini_error = str(err)
        return None


def looks_like_analytical_question(text: str) -> bool:
    s = str(text or "").strip()
    if "?" in s:
        return True
    if len(s.split()) >= 4:
        return True
    return bool(
        re.search(
            r"\b(berapa|siapa|apa saja|terlaris|paling laku|banding|kemarin|minggu|bulan|tahun|modal|aset|analisa|analisis|total semua|rekap|omzet|penjualan|qris)\b",
            s,
            re.I,
        )
    )


# ==========================================
# FALLBACK & DYNAMIC MENU ROUTER (V1 PARITY)
# ==========================================

def classify_intent_fallback(text: str) -> dict[str, str]:
    clean = str(text or "").strip()
    lower = clean.lower()

    if (
        lower.startswith("/start")
        or lower.startswith("/help")
        or lower.startswith("/menu")
        or lower in {"help", "menu"}
        or clean == "📋 Menu"
    ):
        return {"intent": "help", "query": ""}
    if lower.startswith("/stok "):
        return {"intent": "search_product", "query": clean[6:].strip()}
    if lower.startswith("/harga "):
        return {"intent": "search_product", "query": clean[7:].strip()}
    if lower.startswith("/cari "):
        return {"intent": "search_product", "query": clean[6:].strip()}
    if lower.startswith("/faktur "):
        return {"intent": "find_faktur", "query": clean[8:].strip()}
    if lower.startswith("/cashbon "):
        return {"intent": "cashbon_list", "query": clean[9:].strip()}
    if re.search(r"\bqris\b", lower):
        return {"intent": "qris_today", "query": ""}
    if re.search(r"\bbulan\b", lower) and re.search(r"\b(omzet|penjualan|rekap)\b", lower):
        return {"intent": "sales_month", "query": ""}
    if lower.startswith("/omzet") or re.search(r"\b(omzet|penjualan|pemasukan|rekap)\b", lower):
        return {"intent": "sales_today", "query": ""}
    if lower.startswith("/cashbon") or re.search(r"\b(cashbon|kasbon|piutang|hutang|bon)\b", lower):
        return {"intent": "cashbon_list", "query": ""}
    if lower.startswith("/menipis") or re.search(r"\b(menipis|habis|kosong|stok minimal)\b", lower):
        return {"intent": "low_stock", "query": ""}
    stripped = re.sub(r"^(cek|cari|berapa|lihat|info|stok|harga)\s+", "", clean, flags=re.I).strip()
    if len(stripped) >= 2:
        return {"intent": "search_product", "query": stripped}
    return {"intent": "help", "query": ""}


def match_dynamic_menu(
    text: str,
    menus: list[dict[str, Any]],
    allow_numeric_pick: bool = False,
) -> dict[str, Any] | None:
    clean = str(text or "").strip()
    lower = clean.lower()
    active = [m for m in normalize_menus(menus) if m["enabled"]]

    if allow_numeric_pick and re.fullmatch(r"\d{1,2}", clean):
        idx = int(clean) - 1
        if 0 <= idx < len(active):
            return {"menu": active[idx], "arg": "", "fromButton": True}

    by_label = next((m for m in active if m["label"].lower() == lower), None)
    if by_label:
        return {"menu": by_label, "arg": "", "fromButton": True}

    if clean.startswith("/"):
        space_idx = clean.find(" ")
        cmd_raw = clean[1:] if space_idx == -1 else clean[1:space_idx]
        cmd = cmd_raw.split("@")[0].lower()
        arg = "" if space_idx == -1 else clean[space_idx + 1:].strip()
        by_cmd = next((m for m in active if m["command"] and m["command"] == cmd), None)
        if by_cmd:
            return {"menu": by_cmd, "arg": arg, "fromButton": False}

    without_menu_prefix = re.sub(r"^menu\s+", "", lower).strip()
    for m in active:
        kws = [k.strip().lower() for k in str(m.get("keywords") or "").split(",") if k.strip()]
        if any(without_menu_prefix == k or lower == k for k in kws):
            return {"menu": m, "arg": "", "fromButton": True}

    return None


def build_menu_help_text(
    *,
    id_label: str,
    id_value: str,
    menus: list[dict[str, Any]],
    style: str = "html",
    numbered: bool = False,
    has_gemini: bool = False,
) -> str:
    active = [m for m in normalize_menus(menus) if m["enabled"]]
    lines = []
    for idx, m in enumerate(active, 1):
        cmd_hint = f" ({fmt(style, '/' + m['command'], 'code')})" if m["command"] else ""
        prefix = f"{fmt(style, f'{idx}.', 'b')} " if numbered else "• "
        raw_desc = m["description"] if m["description"] and m["description"] != m["label"] else ""
        safe_desc = escape_html(raw_desc) if style == "html" else raw_desc
        desc_text = f" — {safe_desc}" if safe_desc else ""
        lines.append(f"{prefix}{fmt(style, m['label'], 'b')}{cmd_hint}{desc_text}")

    ai_tip = (
        f"\n✨ {fmt(style, 'AI Gemini Aktif:', 'b')} Anda bebas tanya apa saja "
        f"(misal: {fmt(style, 'barang paling laku minggu ini', 'i')}, "
        f"{fmt(style, 'berapa total modal stok', 'i')}, atau "
        f"{fmt(style, 'bandingkan omzet hari ini dan kemarin', 'i')})."
        if has_gemini
        else ""
    )

    parts = [fmt(style, "Asisten POS Kasir (Read-Only)", "b")]
    if id_value:
        parts.append(f"{id_label}: {fmt(style, id_value, 'code')}")
    parts.extend(
        [
            "",
            fmt(style, "Daftar Menu & Perintah:", "b"),
            *lines,
            ai_tip,
            "",
            "Balas dengan angka menu (misal `1` atau `3`) atau ketik pertanyaan langsung."
            if numbered
            else "Pilih tombol menu di bawah atau ketik perintah/pertanyaan bebas langsung.",
        ]
    )
    return "\n".join(parts)


async def resolve_bot_reply(
    db: Session,
    *,
    text: str,
    sender_key: str,
    menus: list[dict[str, Any]],
    gemini_api_key: str | None = None,
    chat_mode_map: dict[str, str] | None = None,
    style: str = "html",
    allow_numeric_pick: bool = False,
    id_label: str = "Chat ID",
    id_value: str = "",
    branch_id: int = 1,
) -> str:
    mode_map = chat_mode_map if chat_mode_map is not None else {}
    clean_text = str(text or "").strip()

    if clean_text.lower() == "/cekai":
        if not gemini_api_key:
            return "Gemini API Key belum diisi di pengaturan. Mode dasar tetap berjalan."
        try:
            ping = await call_gemini_text(
                gemini_api_key,
                "Jawab singkat dalam 5 kata: Koneksi Gemini AI POS aktif.",
                max_output_tokens=256,
                temperature=0.0,
                extra_gen_config={"thinkingConfig": {"thinkingBudget": 0}},
            )
            extra = f"\nCatatan sebelumnya: {_last_gemini_error}" if _last_gemini_error else ""
            return f"{fmt(style, f'Status Gemini AI ({_cached_working_gemini_model}): AKTIF ✅', 'b')}\nRespon: {ping.strip()}{extra}"
        except Exception as err:
            return f"{fmt(style, 'Status Gemini AI: GAGAL ❌', 'b')}\nDetail: {err}"

    # 1. Cek tombol menu / slash command / kata kunci persis dari menu dinamis
    matched_menu = match_dynamic_menu(clean_text, menus, allow_numeric_pick=allow_numeric_pick)
    parsed: dict[str, Any]

    if matched_menu:
        menu = matched_menu["menu"]
        arg = matched_menu["arg"]
        effective_query = arg or menu.get("param") or ""
        action = menu["action"]
        if action == "search_product" and not effective_query:
            mode_map[sender_key] = "product"
            parsed = {"intent": "prompt_product", "query": "", "menu": menu}
        elif action == "find_faktur" and not effective_query:
            mode_map[sender_key] = "faktur"
            parsed = {"intent": "prompt_faktur", "query": "", "menu": menu}
        elif action == "cashbon_list":
            mode_map[sender_key] = "cashbon"
            parsed = {"intent": "cashbon_list", "query": effective_query, "menu": menu}
        elif action == "search_product":
            mode_map[sender_key] = "product"
            parsed = {"intent": "search_product", "query": effective_query, "menu": menu}
        elif action == "find_faktur":
            mode_map[sender_key] = "faktur"
            parsed = {"intent": "find_faktur", "query": effective_query, "menu": menu}
        else:
            mode_map.pop(sender_key, None)
            parsed = {"intent": action, "query": effective_query, "menu": menu}
    elif clean_text.startswith("/"):
        parsed = classify_intent_fallback(clean_text)
        if parsed["intent"] in {"search_product", "prompt_product"}:
            mode_map[sender_key] = "product"
        elif parsed["intent"] == "cashbon_list":
            mode_map[sender_key] = "cashbon"
        elif parsed["intent"] in {"find_faktur", "prompt_faktur"}:
            mode_map[sender_key] = "faktur"
        else:
            mode_map.pop(sender_key, None)
    else:
        # 2. Jika Gemini AI aktif & pertanyaan bersifat natural/analitis (atau tidak sedang terkunci di mode singkat)
        has_mode = sender_key in mode_map
        should_use_gemini = bool(gemini_api_key) and (not has_mode or looks_like_analytical_question(clean_text))
        if should_use_gemini:
            ai_reply = await run_gemini_assistant(
                db,
                gemini_api_key=gemini_api_key,
                user_text=clean_text,
                sender_key=sender_key,
                menus=menus,
                style=style,
                branch_id=branch_id,
            )
            if ai_reply:
                return ai_reply

        if has_mode:
            fallback_parsed = classify_intent_fallback(clean_text)
            active_mode = mode_map.get(sender_key)
            if looks_like_analytical_question(clean_text) or fallback_parsed["intent"] != "search_product":
                if fallback_parsed["intent"] != "search_product":
                    mode_map.pop(sender_key, None)
                parsed = fallback_parsed
            elif active_mode == "cashbon":
                parsed = {"intent": "cashbon_list", "query": clean_text}
            elif active_mode == "faktur":
                parsed = {"intent": "find_faktur", "query": clean_text}
            else:
                parsed = {"intent": "search_product", "query": clean_text}
        else:
            parsed = classify_intent_fallback(clean_text)

    intent = parsed.get("intent")
    menu_obj = parsed.get("menu") or {}
    q = parsed.get("query") or ""

    if intent == "prompt_product":
        mode_map[sender_key] = "product"
        if menu_obj.get("prompt_text"):
            return f"{fmt(style, menu_obj['label'], 'b')}\n{menu_obj['prompt_text']}"
        return "\n".join(
            [
                fmt(style, "Mode Cari Barang Aktif", "b"),
                f"Silakan ketik langsung nama barang atau barcode (contoh: {fmt(style, 'kertas a4', 'code')}).",
            ]
        )
    if intent == "prompt_faktur":
        mode_map[sender_key] = "faktur"
        if menu_obj.get("prompt_text"):
            return f"{fmt(style, menu_obj['label'], 'b')}\n{menu_obj['prompt_text']}"
        return "\n".join(
            [
                fmt(style, "Mode Cari Faktur Aktif", "b"),
                f"Silakan ketik nomor faktur (contoh: {fmt(style, 'KSR-2611', 'code')}).",
            ]
        )
    if intent == "search_product":
        if q:
            return (
                f"{query_products(db, q, style=style, branch_id=branch_id)}\n\n"
                f"{fmt(style, 'Mode Cari Barang aktif — ketik nama barang lain atau ketik \"menu\" untuk kembali.', 'i')}"
            )
        return build_menu_help_text(
            id_label=id_label, id_value=id_value, menus=menus, style=style, numbered=allow_numeric_pick, has_gemini=bool(gemini_api_key)
        )
    if intent == "low_stock":
        return query_low_stock(db, style=style, branch_id=branch_id)
    if intent == "sales_today":
        return query_today_sales(db, style=style, branch_id=branch_id)
    if intent == "sales_month":
        return query_monthly_sales(db, style=style, branch_id=branch_id)
    if intent == "qris_today":
        return query_qris_today(db, style=style, branch_id=branch_id)
    if intent == "cashbon_list":
        return query_cashbon_list(db, q, style=style, branch_id=branch_id)
    if intent == "find_faktur":
        if q:
            return query_faktur(db, q, style=style, branch_id=branch_id)
        return build_menu_help_text(
            id_label=id_label, id_value=id_value, menus=menus, style=style, numbered=allow_numeric_pick, has_gemini=bool(gemini_api_key)
        )
    if intent == "custom_text":
        if menu_obj.get("param"):
            return f"{fmt(style, menu_obj.get('label', 'Info'), 'b')}\n\n{menu_obj['param']}"
        return f"{fmt(style, menu_obj.get('label', 'Info'), 'b')}\nBelum ada isi pesan pada menu ini."

    return build_menu_help_text(
        id_label=id_label,
        id_value=id_value,
        menus=menus,
        style=style,
        numbered=allow_numeric_pick,
        has_gemini=bool(gemini_api_key),
    )


async def answer_bot_query(
    db: Session,
    *,
    prompt: str,
    gemini_api_key: str | None = None,
    branch_id: int = 1,
) -> str:
    """Backward-compatible wrapper around resolve_bot_reply."""
    return await resolve_bot_reply(
        db,
        text=prompt,
        sender_key="default",
        menus=DEFAULT_BOT_MENUS,
        gemini_api_key=gemini_api_key,
        style="html",
        branch_id=branch_id,
    )
