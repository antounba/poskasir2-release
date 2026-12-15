"""Product service handling multi-unit items, pricing tiers, datasheet edits, and imports."""

from decimal import Decimal, InvalidOperation
import re
import uuid
from fastapi import HTTPException, UploadFile, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import Setting, Unit
from app.models.product_models import ItemPrice, ItemProduct, ItemUnit
from app.models.transaction_models import StockCard
from app.modules.audit_logs.service import record_audit
from app.modules.settings.service import save_validated_upload
from app.modules.stock_movements.service import append_stock_movement, get_latest_stock

MAX_PRODUCT_IMAGE_BYTES = 3 * 1024 * 1024
LEVEL_SUFFIX_RE = re.compile(r"(\d+)$")
LEVEL_PRICE_RE = re.compile(r"^Level Harga \((.+)\)$", re.IGNORECASE)


def _to_decimal(val, default: str = "0.00") -> Decimal:
    try:
        dec = Decimal(str(val if val is not None and str(val).strip() != "" else default))
        return max(Decimal("0.00"), dec).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _to_int(val, default: int = 0) -> int:
    try:
        return int(float(str(val)))
    except (TypeError, ValueError):
        return default


def _apply_item_name_case(db: Session, nama_item: str, tipe_item: str) -> str:
    """Enforce configured uppercase rule for Jasa and/or Barang item names."""
    clean = (nama_item or "").strip()
    if not clean:
        return clean
    row = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    is_jasa = (tipe_item or "").strip().lower() == "jasa"
    if is_jasa:
        force_upper = True if row is None else bool(row.uppercase_nama_jasa)
    else:
        force_upper = False if row is None else bool(row.uppercase_nama_barang)
    return clean.upper() if force_upper else clean


def get_next_item_code(db: Session, tipe_item: str | None = None, reserved: set[str] | None = None) -> str:
    prefix = "JS" if (tipe_item or "").strip() == "Jasa" else "BRG"
    existing = db.scalars(
        select(ItemProduct.kode_item).where(ItemProduct.kode_item.ilike(f"{prefix}%"))
    ).all()
    max_num = 0
    for code in existing:
        suffix = (code or "")[len(prefix):]
        if suffix.isdigit():
            max_num = max(max_num, int(suffix))
    if reserved:
        for code in reserved:
            if code.upper().startswith(prefix):
                suffix = code[len(prefix):]
                if suffix.isdigit():
                    max_num = max(max_num, int(suffix))
    return f"{prefix}{max_num + 1:06d}"


def _validate_identifiers(
    db: Session,
    *,
    kode_item: str,
    barcodes: list[str | None],
    exclude_product_id: int | None = None,
) -> None:
    clean_code = kode_item.strip().upper()
    seen_barcodes: set[str] = set()
    clean_barcodes: list[str] = []
    for b in barcodes:
        bc = (b or "").strip().upper()
        if not bc:
            continue
        if bc in seen_barcodes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": f"Barcode '{bc}' duplikat dalam satu produk."},
            )
        seen_barcodes.add(bc)
        clean_barcodes.append(bc)

    # Check kode_item uniqueness
    code_stmt = select(ItemProduct.id).where(func.upper(ItemProduct.kode_item) == clean_code)
    if exclude_product_id is not None:
        code_stmt = code_stmt.where(ItemProduct.id != exclude_product_id)
    if db.scalar(code_stmt) is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": f"Kode item '{clean_code}' sudah digunakan!"},
        )

    # Check barcode uniqueness against item_units and item_products.kode_item
    for bc in clean_barcodes:
        unit_stmt = select(ItemUnit.id).where(func.upper(ItemUnit.barcode) == bc)
        if exclude_product_id is not None:
            unit_stmt = unit_stmt.where(ItemUnit.product_id != exclude_product_id)
        if db.scalar(unit_stmt) is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": f"Barcode '{bc}' sudah digunakan produk lain!"},
            )


VALID_PRICING_MODES = {"Berdasarkan Satuan", "Berdasarkan Jumlah", "Level Harga"}


def _normalize_pricing_mode(raw: str | None, *, is_jasa: bool = False) -> str:
    cleaned = (raw or "").strip()
    if is_jasa:
        return "Berdasarkan Jumlah" if cleaned == "Berdasarkan Jumlah" else "Berdasarkan Satuan"
    if cleaned in VALID_PRICING_MODES:
        return cleaned
    return "Berdasarkan Satuan"


def _format_price_type_for_read(raw_type: str, min_qty: int) -> str:
    raw = (raw_type or "Satu Harga").strip()
    m = LEVEL_PRICE_RE.match(raw)
    if m or raw == "Level Harga":
        level_tag = m.group(1) if m else f"level_{max(1, int(min_qty or 1))}"
        return f"Level Harga ({level_tag})"
    return raw


def get_all_products(db: Session, branch_id: int) -> list[dict]:
    products = db.scalars(
        select(ItemProduct)
        .options(selectinload(ItemProduct.units), selectinload(ItemProduct.prices))
        .order_by(desc(ItemProduct.id))
    ).all()

    # Latest stock per product for active branch
    subq = (
        select(StockCard.product_id, func.max(StockCard.id).label("max_id"))
        .where(StockCard.branch_id == branch_id)
        .group_by(StockCard.product_id)
        .subquery()
    )
    stock_rows = db.execute(
        select(StockCard.product_id, StockCard.saldo_stok).join(subq, StockCard.id == subq.c.max_id)
    ).all()
    stock_map = {int(pid): int(saldo or 0) for pid, saldo in stock_rows}

    result: list[dict] = []
    for prod in products:
        units_sorted = sorted(prod.units, key=lambda u: (-int(u.is_default_unit or 0), u.id))
        prices_sorted = sorted(prod.prices, key=lambda p: (p.unit_name or "", int(p.min_qty or 1), p.id))
        unit_barcode_map = {u.nama_satuan: u.barcode for u in units_sorted}

        item_units = [
            {
                "id": u.id,
                "nama_satuan": u.nama_satuan,
                "unit_name": u.nama_satuan,
                "konversi": int(u.konversi or 1),
                "barcode": u.barcode,
                "harga_pokok": f"{u.harga_pokok:.2f}",
                "is_default_unit": int(u.is_default_unit or 0),
            }
            for u in units_sorted
        ]

        item_prices = []
        for p in prices_sorted:
            min_qty = int(p.min_qty or 1)
            formatted_type = _format_price_type_for_read(p.tipe_harga, min_qty)
            item_prices.append(
                {
                    "id": p.id,
                    "unit_name": p.unit_name,
                    "harga_jual": f"{p.harga_jual:.2f}",
                    "min_qty": min_qty,
                    "tipe_harga": formatted_type,
                    "barcode": unit_barcode_map.get(p.unit_name),
                }
            )

        raw_prod_mode = (prod.tipe_harga or "").strip()
        if (prod.tipe_item or "").strip().lower() == "jasa":
            if raw_prod_mode == "Berdasarkan Jumlah":
                product_price_type = "Berdasarkan Jumlah"
            elif raw_prod_mode == "Berdasarkan Satuan":
                product_price_type = "Berdasarkan Satuan"
            elif any(p["tipe_harga"] == "Berdasarkan Jumlah" for p in item_prices):
                product_price_type = "Berdasarkan Jumlah"
            else:
                product_price_type = "Berdasarkan Satuan"
        elif raw_prod_mode in VALID_PRICING_MODES:
            product_price_type = raw_prod_mode
        elif any(p["tipe_harga"] == "Berdasarkan Jumlah" for p in item_prices):
            product_price_type = "Berdasarkan Jumlah"
        elif any(p["tipe_harga"].startswith("Level Harga (") for p in item_prices):
            product_price_type = "Level Harga"
        else:
            product_price_type = "Berdasarkan Satuan"

        default_unit = next((u for u in item_units if u["is_default_unit"] == 1), item_units[0] if item_units else None)
        default_unit_name = (default_unit["nama_satuan"] or "").strip().lower() if default_unit else ""
        default_price = None
        if default_unit_name:
            unit_prices = [p for p in item_prices if (p["unit_name"] or "").strip().lower() == default_unit_name]
            if product_price_type == "Berdasarkan Jumlah":
                qty_rows = sorted(
                    [p for p in unit_prices if p["tipe_harga"] == "Berdasarkan Jumlah"],
                    key=lambda p: int(p["min_qty"] or 1),
                )
                if qty_rows:
                    default_price = qty_rows[0]["harga_jual"]
            elif product_price_type == "Level Harga":
                default_price = next(
                    (p["harga_jual"] for p in unit_prices if p["tipe_harga"] == "Level Harga (level_1)"),
                    None,
                ) or next(
                    (p["harga_jual"] for p in unit_prices if p["tipe_harga"].startswith("Level Harga (")),
                    None,
                )
            else:
                default_price = next(
                    (p["harga_jual"] for p in unit_prices if p["tipe_harga"] == "Berdasarkan Satuan"),
                    None,
                )
            if default_price is None and unit_prices:
                default_price = unit_prices[0]["harga_jual"]
        if default_price is None:
            default_price = item_prices[0]["harga_jual"] if item_prices else "0.00"

        is_jasa = (prod.tipe_item or "").strip().lower() == "jasa"
        stok_val = 0 if is_jasa else stock_map.get(prod.id, 0)

        result.append(
            {
                "id": prod.id,
                "kode_item": prod.kode_item,
                "code": prod.kode_item,
                "nama_item": prod.nama_item,
                "nama_barang": prod.nama_item,
                "name": prod.nama_item,
                "jenis": prod.jenis,
                "merek": prod.merek,
                "rak": prod.rak,
                "tipe_item": prod.tipe_item,
                "hpp_system": prod.hpp_system,
                "status_jual": prod.status_jual,
                "stok_minimal": int(prod.stok_minimal or 5),
                "keterangan": prod.keterangan,
                "gambar": prod.gambar,
                "image": prod.gambar,
                "stok": stok_val,
                "stock": stok_val,
                "tipe_harga": product_price_type,
                "barcode": (default_unit["barcode"] if default_unit and default_unit["barcode"] else ""),
                "harga_jual": default_price,
                "item_units": item_units,
                "item_prices": item_prices,
            }
        )
    return result


async def upload_product_image(upload: UploadFile) -> dict:
    url = await save_validated_upload(upload, subdir="products", max_bytes=MAX_PRODUCT_IMAGE_BYTES)
    filename = url.replace("/uploads/", "", 1)
    return {
        "success": True,
        "message": "Gambar berhasil diunggah!",
        "filename": filename,
        "url": url,
    }


def _save_item_prices(db: Session, product_id: int, skema_harga: dict) -> None:
    """Persist all configured pricing schemes so non-active schemes remain safely stored."""
    seen_satuan: set[str] = set()
    for row in skema_harga.get("hargaJualList") or []:
        unit_name = (row.get("unit_name") or "").strip()
        harga = _to_decimal(row.get("harga_jual"))
        if not unit_name or harga <= 0:
            continue
        ukey = unit_name.lower()
        if ukey in seen_satuan:
            continue
        seen_satuan.add(ukey)
        db.add(
            ItemPrice(
                product_id=product_id,
                tipe_harga="Berdasarkan Satuan",
                unit_name=unit_name,
                harga_jual=harga,
                margin_persen=Decimal("0.00"),
                min_qty=1,
            )
        )

    seen_qty: set[tuple[str, int]] = set()
    for row in skema_harga.get("qtyTierList") or []:
        harga = _to_decimal(row.get("harga_jual"))
        if harga <= 0:
            continue
        unit_name = (row.get("unit_name") or "Pcs").strip() or "Pcs"
        min_qty = max(1, _to_int(row.get("min_qty"), 1))
        qkey = (unit_name.lower(), min_qty)
        if qkey in seen_qty:
            continue
        seen_qty.add(qkey)
        db.add(
            ItemPrice(
                product_id=product_id,
                tipe_harga="Berdasarkan Jumlah",
                unit_name=unit_name,
                harga_jual=harga,
                margin_persen=Decimal("0.00"),
                min_qty=min_qty,
            )
        )

    seen_level: set[tuple[str, int]] = set()
    level_map = skema_harga.get("levelHargaList") or {}
    for unit_name, levels in level_map.items():
        clean_unit = (unit_name or "").strip()
        if not clean_unit or not isinstance(levels, dict):
            continue
        for level_key, raw_price in levels.items():
            harga = _to_decimal(raw_price)
            if harga <= 0:
                continue
            m = LEVEL_SUFFIX_RE.search(str(level_key))
            if not m:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"success": False, "message": f"Level harga '{level_key}' tidak valid."},
                )
            lvl_num = int(m.group(1))
            lkey = (clean_unit.lower(), lvl_num)
            if lkey in seen_level:
                continue
            seen_level.add(lkey)
            db.add(
                ItemPrice(
                    product_id=product_id,
                    tipe_harga="Level Harga",
                    unit_name=clean_unit,
                    harga_jual=harga,
                    margin_persen=Decimal("0.00"),
                    min_qty=lvl_num,
                )
            )


def _save_item_units(db: Session, product_id: int, satuan_list: list[dict]) -> None:
    units_to_save = satuan_list or [{"nama_satuan": "Pcs", "konversi": 1, "is_default_unit": 1}]
    for idx, u in enumerate(units_to_save):
        nama_satuan = (u.get("nama_satuan") or "Pcs").strip() or "Pcs"
        konversi = max(1, _to_int(u.get("konversi"), 1))
        barcode = (u.get("barcode") or "").strip().upper() or None
        harga_pokok = _to_decimal(u.get("harga_pokok"))
        is_default = 1 if (u.get("is_default_unit") or (idx == 0 and not any(x.get("is_default_unit") for x in units_to_save))) else 0
        db.add(
            ItemUnit(
                product_id=product_id,
                nama_satuan=nama_satuan,
                konversi=konversi,
                barcode=barcode,
                harga_pokok=harga_pokok,
                is_default_unit=is_default,
            )
        )


def create_item_mahir(db: Session, payload: dict, actor: AuthenticatedPrincipal) -> str:
    data_umum = payload.get("dataUmum") or {}
    tipe_item = "Jasa" if (data_umum.get("tipe_item") or "") == "Jasa" else "Barang"
    nama_item = _apply_item_name_case(db, data_umum.get("nama_item") or "", tipe_item)
    if not nama_item:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama item wajib diisi!"})

    kode_item = (data_umum.get("kode_item") or "").strip().upper() or get_next_item_code(db, tipe_item)
    satuan_list = payload.get("satuanList") or []
    barcodes = [u.get("barcode") for u in satuan_list]
    _validate_identifiers(db, kode_item=kode_item, barcodes=barcodes)

    skema_harga = payload.get("skemaHarga") or {}
    active_tipe_harga = _normalize_pricing_mode(skema_harga.get("tipeHarga"), is_jasa=(tipe_item == "Jasa"))

    prod = ItemProduct(
        tipe_item=tipe_item,
        kode_item=kode_item,
        nama_item=nama_item,
        jenis=(data_umum.get("jenis") or "").strip(),
        merek=(data_umum.get("merek") or "").strip(),
        rak=(data_umum.get("rak") or "").strip(),
        hpp_system=(data_umum.get("hpp_system") or "FIFO").strip() or "FIFO",
        pajak_include=0,
        keterangan=(data_umum.get("keterangan") or "").strip(),
        gambar=data_umum.get("gambar") or None,
        status_jual="Masih dijual",
        tipe_harga=active_tipe_harga,
        stok_minimal=max(0, _to_int(data_umum.get("stok_minimal"), 5)),
        is_serial=False,
    )
    db.add(prod)
    db.flush()

    _save_item_units(db, prod.id, satuan_list)
    _save_item_prices(db, prod.id, skema_harga)
    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="CREATE_PRODUCT",
        entity_type="item_products",
        entity_id=prod.id,
        new_values={"kode_item": kode_item, "nama_item": nama_item},
    )
    db.commit()
    return kode_item


def update_item_mahir(db: Session, product_id: int, payload: dict, actor: AuthenticatedPrincipal) -> str:
    prod = db.get(ItemProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})

    data_umum = payload.get("dataUmum") or {}
    tipe_item = "Jasa" if (data_umum.get("tipe_item") or "") == "Jasa" else "Barang"
    nama_item = _apply_item_name_case(db, data_umum.get("nama_item") or "", tipe_item)
    if not nama_item:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama item wajib diisi!"})

    kode_item = (data_umum.get("kode_item") or prod.kode_item or "").strip().upper() or get_next_item_code(db, tipe_item)
    satuan_list = payload.get("satuanList") or []
    barcodes = [u.get("barcode") for u in satuan_list]
    _validate_identifiers(db, kode_item=kode_item, barcodes=barcodes, exclude_product_id=product_id)

    prod.tipe_item = tipe_item
    prod.kode_item = kode_item
    prod.nama_item = nama_item
    prod.jenis = (data_umum.get("jenis") or "").strip()
    prod.merek = (data_umum.get("merek") or "").strip()
    prod.rak = (data_umum.get("rak") or "").strip()
    prod.hpp_system = (data_umum.get("hpp_system") or "FIFO").strip() or "FIFO"
    prod.keterangan = (data_umum.get("keterangan") or "").strip()
    if "gambar" in data_umum:
        prod.gambar = data_umum.get("gambar") or None
    if "stok_minimal" in data_umum and data_umum.get("stok_minimal") is not None:
        prod.stok_minimal = max(0, _to_int(data_umum.get("stok_minimal"), prod.stok_minimal))

    skema_harga = payload.get("skemaHarga") or {}
    prod.tipe_harga = _normalize_pricing_mode(skema_harga.get("tipeHarga"), is_jasa=(tipe_item == "Jasa"))

    db.query(ItemUnit).filter(ItemUnit.product_id == product_id).delete()
    db.query(ItemPrice).filter(ItemPrice.product_id == product_id).delete()
    db.flush()

    _save_item_units(db, product_id, satuan_list)
    _save_item_prices(db, product_id, skema_harga)
    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="UPDATE_PRODUCT",
        entity_type="item_products",
        entity_id=product_id,
        new_values={"kode_item": kode_item, "nama_item": nama_item},
    )
    db.commit()
    return kode_item


def datasheet_row_update(
    db: Session,
    product_id: int,
    payload: dict,
    branch_id: int,
    actor: AuthenticatedPrincipal,
) -> str:
    if product_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "ID produk tidak valid."})

    prod = db.get(ItemProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})

    tipe_item = "Jasa" if (payload.get("tipe_item") or "").strip().lower() == "jasa" else "Barang"
    nama_item = _apply_item_name_case(db, payload.get("nama_item") or "", tipe_item)
    if not nama_item:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama item wajib diisi!"})

    clean_barcode = (payload.get("barcode") or "").strip().upper() or None
    kode_item = (payload.get("kode_item") or "").strip().upper() or clean_barcode or f"BRG-{product_id:05d}"
    _validate_identifiers(db, kode_item=kode_item, barcodes=[clean_barcode], exclude_product_id=product_id)

    satuan = (payload.get("satuan") or "Pcs").strip() or "Pcs"
    harga_pokok = _to_decimal(payload.get("harga_pokok"))
    stok_minimal = max(0, _to_int(payload.get("stok_minimal"), 5))

    prod.nama_item = nama_item
    prod.kode_item = kode_item
    prod.jenis = (payload.get("jenis") or "").strip()
    prod.merek = (payload.get("merek") or "").strip()
    if payload.get("keterangan") is not None:
        prod.keterangan = (payload.get("keterangan") or "").strip()
    prod.tipe_item = tipe_item
    prod.stok_minimal = stok_minimal
    if payload.get("tipe_harga") is not None:
        prod.tipe_harga = _normalize_pricing_mode(payload.get("tipe_harga"), is_jasa=(tipe_item == "Jasa"))
    elif tipe_item == "Jasa" and prod.tipe_harga == "Level Harga":
        prod.tipe_harga = "Berdasarkan Satuan"

    unit_id = payload.get("unit_id")
    unit_row = db.get(ItemUnit, int(unit_id)) if unit_id else None
    if unit_row is None or unit_row.product_id != product_id:
        unit_row = db.scalar(
            select(ItemUnit).where(ItemUnit.product_id == product_id, func.lower(ItemUnit.nama_satuan) == satuan.lower())
        )
    old_unit_name = unit_row.nama_satuan if unit_row is not None else None
    if unit_row is not None:
        unit_row.nama_satuan = satuan
        unit_row.barcode = clean_barcode
        unit_row.harga_pokok = harga_pokok
        if old_unit_name and old_unit_name.lower() != satuan.lower():
            for existing_pr in db.scalars(
                select(ItemPrice).where(
                    ItemPrice.product_id == product_id,
                    func.lower(ItemPrice.unit_name) == old_unit_name.lower(),
                )
            ).all():
                existing_pr.unit_name = satuan
    else:
        has_units = db.scalar(select(ItemUnit.id).where(ItemUnit.product_id == product_id).limit(1)) is not None
        db.add(
            ItemUnit(
                product_id=product_id,
                nama_satuan=satuan,
                konversi=1,
                barcode=clean_barcode,
                harga_pokok=harga_pokok,
                is_default_unit=0 if has_units else 1,
            )
        )

    # 1. Harga Berdasarkan Satuan (juga menerima payload legacy harga_jual)
    has_explicit_satuan = payload.get("harga_satuan") is not None
    raw_satuan_price = payload.get("harga_satuan") if has_explicit_satuan else payload.get("harga_jual")
    harga_jual = _to_decimal(raw_satuan_price) if raw_satuan_price not in (None, "") else Decimal("0.00")

    if raw_satuan_price is not None:
        satuan_rows = db.scalars(
            select(ItemPrice).where(
                ItemPrice.product_id == product_id,
                func.lower(ItemPrice.unit_name) == satuan.lower(),
                ~ItemPrice.tipe_harga.ilike("Level Harga%"),
                ItemPrice.tipe_harga != "Berdasarkan Jumlah",
            )
        ).all()
        if str(raw_satuan_price).strip() == "" or harga_jual <= 0:
            if has_explicit_satuan:
                for row in satuan_rows:
                    db.delete(row)
        else:
            if satuan_rows:
                satuan_rows[0].tipe_harga = "Berdasarkan Satuan"
                satuan_rows[0].harga_jual = harga_jual
                for extra in satuan_rows[1:]:
                    db.delete(extra)
            else:
                db.add(
                    ItemPrice(
                        product_id=product_id,
                        tipe_harga="Berdasarkan Satuan",
                        unit_name=satuan,
                        harga_jual=harga_jual,
                        margin_persen=Decimal("0.00"),
                        min_qty=1,
                    )
                )

    # 2. Level Harga (Level 1 & Level 2 — seragam dengan format Form Mahir)
    def _upsert_level_price(level_num: int, raw_val) -> None:
        if raw_val is None:
            return
        existing_lvls = [
            row
            for row in db.scalars(
                select(ItemPrice).where(
                    ItemPrice.product_id == product_id,
                    func.lower(ItemPrice.unit_name) == satuan.lower(),
                    ItemPrice.tipe_harga.ilike("Level Harga%"),
                )
            ).all()
            if (row.tipe_harga == "Level Harga" and int(row.min_qty or 1) == level_num)
            or f"level_{level_num}" in (row.tipe_harga or "").lower()
        ]
        if str(raw_val).strip() == "":
            for row in existing_lvls:
                db.delete(row)
            return
        lvl_price = _to_decimal(raw_val)
        if lvl_price <= 0:
            for row in existing_lvls:
                db.delete(row)
            return
        if existing_lvls:
            existing_lvls[0].tipe_harga = "Level Harga"
            existing_lvls[0].min_qty = level_num
            existing_lvls[0].harga_jual = lvl_price
            for extra in existing_lvls[1:]:
                db.delete(extra)
        else:
            db.add(
                ItemPrice(
                    product_id=product_id,
                    tipe_harga="Level Harga",
                    unit_name=satuan,
                    harga_jual=lvl_price,
                    margin_persen=Decimal("0.00"),
                    min_qty=level_num,
                )
            )

    _upsert_level_price(1, payload.get("harga_level_1"))
    lvl2_raw = payload.get("harga_level_2") if payload.get("harga_level_2") is not None else payload.get("harga_jual_level_2")
    _upsert_level_price(2, lvl2_raw)

    # 3. Harga Berdasarkan Jumlah (Qty Tier untuk satuan ini saja)
    qty_tiers_raw = payload.get("qty_tiers")
    if qty_tiers_raw is not None:
        old_qty_rows = db.scalars(
            select(ItemPrice).where(
                ItemPrice.product_id == product_id,
                func.lower(ItemPrice.unit_name) == satuan.lower(),
                ItemPrice.tipe_harga == "Berdasarkan Jumlah",
            )
        ).all()
        for row in old_qty_rows:
            db.delete(row)
        seen_min_qty: set[int] = set()
        for tier in qty_tiers_raw:
            if not isinstance(tier, dict):
                continue
            tier_price = _to_decimal(tier.get("harga_jual"))
            if tier_price <= 0:
                continue
            min_qty = max(1, _to_int(tier.get("min_qty"), 1))
            if min_qty in seen_min_qty:
                continue
            seen_min_qty.add(min_qty)
            db.add(
                ItemPrice(
                    product_id=product_id,
                    tipe_harga="Berdasarkan Jumlah",
                    unit_name=satuan,
                    harga_jual=tier_price,
                    margin_persen=Decimal("0.00"),
                    min_qty=min_qty,
                )
            )

    # Fix existing datasheet bug: reflect stock edits in branch stock_cards ledger
    if tipe_item != "Jasa" and payload.get("stok") is not None:
        target_stok = max(0, _to_int(payload.get("stok"), 0))
        current_stok = get_latest_stock(db, product_id=product_id, branch_id=branch_id, for_update=True)
        delta = target_stok - current_stok
        if delta != 0:
            append_stock_movement(
                db,
                branch_id=branch_id,
                product_id=product_id,
                tipe_transaksi="ADJUSTMENT_MASUK" if delta > 0 else "ADJUSTMENT_KELUAR",
                qty_masuk=delta if delta > 0 else 0,
                qty_keluar=abs(delta) if delta < 0 else 0,
                unit_name=satuan,
                no_ref=f"DS-{product_id}",
                referensi_no=f"DS-{product_id}",
                tipe="DATASHEET",
                keterangan="Penyesuaian stok via Datasheet",
            )

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="DATASHEET_UPDATE",
        entity_type="item_products",
        entity_id=product_id,
        new_values={"nama_item": nama_item, "harga_jual": str(harga_jual)},
    )
    db.commit()
    return f'Barang "{nama_item}" berhasil diperbarui!'


def quick_price_update(db: Session, product_id: int, payload: dict, actor: AuthenticatedPrincipal) -> None:
    if product_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "ID produk tidak valid."})
    prod = db.get(ItemProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})

    unit_name = (payload.get("unit_name") or "").strip()
    if payload.get("harga_jual") is not None:
        harga_jual = _to_decimal(payload.get("harga_jual"))
        stmt = select(ItemPrice).where(ItemPrice.product_id == product_id)
        if unit_name:
            stmt = stmt.where(ItemPrice.unit_name == unit_name)
        prices = db.scalars(stmt).all()
        if prices:
            for p in prices:
                p.harga_jual = harga_jual
        else:
            db.add(
                ItemPrice(
                    product_id=product_id,
                    tipe_harga="Berdasarkan Satuan",
                    unit_name=unit_name or "Pcs",
                    harga_jual=harga_jual,
                    margin_persen=Decimal("0.00"),
                    min_qty=1,
                )
            )

    if payload.get("harga_pokok") is not None:
        harga_pokok = _to_decimal(payload.get("harga_pokok"))
        stmt = select(ItemUnit).where(ItemUnit.product_id == product_id)
        if unit_name:
            stmt = stmt.where(ItemUnit.nama_satuan == unit_name)
        for u in db.scalars(stmt).all():
            u.harga_pokok = harga_pokok

    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="QUICK_PRICE_UPDATE",
        entity_type="item_products",
        entity_id=product_id,
        new_values={"unit_name": unit_name or None, "harga_jual": payload.get("harga_jual"), "harga_pokok": payload.get("harga_pokok")},
    )
    db.commit()


def inline_update(db: Session, product_id: int, payload: dict) -> None:
    if (payload.get("field") or "") != "harga_jual":
        return
    harga_jual = _to_decimal(payload.get("value"))
    price_id = payload.get("priceId")
    if price_id:
        row = db.get(ItemPrice, int(price_id))
        if row is not None:
            row.harga_jual = harga_jual
    else:
        for row in db.scalars(select(ItemPrice).where(ItemPrice.product_id == product_id)).all():
            row.harga_jual = harga_jual
    db.commit()


def import_items(db: Session, items: list[dict], branch_id: int, actor: AuthenticatedPrincipal) -> int:
    if not items or len(items) > 500:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Jumlah baris impor harus antara 1 dan 500."},
        )

    reserved_codes: set[str] = set()
    imported_count = 0

    for idx, row in enumerate(items):
        row_label = f"Baris {idx + 2}"
        jenis = (row.get("jenis") or "").strip()[:50]
        raw_tipe = (row.get("tipe_item") or "").strip()
        tipe_item = "Jasa" if (raw_tipe == "Jasa" or jenis.lower() == "jasa") else "Barang"
        is_jasa = tipe_item == "Jasa"
        nama_item = _apply_item_name_case(db, row.get("nama_item") or "", tipe_item)[:150]
        if not nama_item:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"{row_label}: nama_item wajib diisi."})

        kode_item = (row.get("kode_item") or "").strip().upper()[:50]
        if not kode_item:
            kode_item = get_next_item_code(db, tipe_item, reserved=reserved_codes)
        if kode_item in reserved_codes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"{row_label}: kode_item '{kode_item}' duplikat."})
        reserved_codes.add(kode_item)

        hpp_raw = (row.get("hpp_system") or "FIFO").strip().upper()
        hpp_system = "AVG" if hpp_raw in {"AVERAGE", "AVG"} else "FIFO"

        base_unit_name = (row.get("satuan_dasar") or row.get("satuan") or "Pcs").strip()[:20] or "Pcs"
        base_barcode = (row.get("barcode_dasar") or row.get("barcode") or "").strip().upper()[:50] or None
        raw_hpp_dasar = row.get("hpp_dasar") if row.get("hpp_dasar") not in (None, "") else row.get("harga_beli")
        buy_price = _to_decimal(raw_hpp_dasar)
        sell_price = _to_decimal(row.get("harga_jual_dasar") if row.get("harga_jual_dasar") not in (None, "") else row.get("harga_jual"))
        if sell_price <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"{row_label}: harga_jual_dasar harus > 0."})

        units_spec: list[dict] = [
            {
                "nama_satuan": base_unit_name,
                "konversi": 1,
                "barcode": base_barcode,
                "explicit_hpp": _to_decimal(row.get("hpp_dasar")) if row.get("hpp_dasar") not in (None, "") else None,
                "harga_jual": sell_price,
                "is_default_unit": 1,
            }
        ]

        for n, alias in ((2, "pak"), (3, "gross")):
            uname = (row.get(f"satuan_{n}") or row.get(f"satuan_{alias}") or "").strip()[:20]
            conv = _to_int(row.get(f"konversi_{n}") or row.get(f"konversi_{alias}"), 0)
            if uname and conv > 1:
                u_bc = (row.get(f"barcode_{n}") or row.get(f"barcode_{alias}") or "").strip().upper()[:50] or None
                u_sell_raw = row.get(f"harga_jual_{n}") if row.get(f"harga_jual_{n}") not in (None, "") else row.get(f"harga_jual_{alias}")
                u_sell = _to_decimal(u_sell_raw) if u_sell_raw not in (None, "") else (sell_price * conv).quantize(Decimal("0.01"))
                u_hpp_raw = row.get(f"hpp_{n}") if row.get(f"hpp_{n}") not in (None, "") else row.get(f"hpp_{alias}")
                u_hpp = _to_decimal(u_hpp_raw) if u_hpp_raw not in (None, "") else None
                units_spec.append(
                    {
                        "nama_satuan": uname,
                        "konversi": conv,
                        "barcode": u_bc,
                        "explicit_hpp": u_hpp,
                        "harga_jual": u_sell,
                        "is_default_unit": 0,
                    }
                )

        _validate_identifiers(db, kode_item=kode_item, barcodes=[u["barcode"] for u in units_spec])

        has_extra_hpp = any(u["explicit_hpp"] is not None for u in units_spec[1:])
        max_conv = max(u["konversi"] for u in units_spec)
        if is_jasa:
            base_cost = Decimal("0.00")
        elif row.get("hpp_dasar") in (None, "") and buy_price > 0 and max_conv > 1 and not has_extra_hpp:
            base_cost = (buy_price / Decimal(max_conv)).quantize(Decimal("0.01"))
        else:
            base_cost = buy_price

        tipe_harga = _normalize_pricing_mode(row.get("tipe_harga"), is_jasa=is_jasa)

        prod = ItemProduct(
            tipe_item=tipe_item,
            kode_item=kode_item,
            nama_item=nama_item,
            jenis=jenis,
            merek=(row.get("merek") or "").strip()[:50],
            rak=(row.get("rak") or "").strip()[:50],
            hpp_system=hpp_system,
            keterangan=(row.get("keterangan") or "").strip(),
            gambar=row.get("gambar") or row.get("image") or None,
            status_jual="Masih dijual",
            tipe_harga=tipe_harga,
            stok_minimal=max(0, _to_int(row.get("stok_minimal"), 5)),
            is_serial=False,
        )
        db.add(prod)
        db.flush()

        for u in units_spec:
            u_hpp = Decimal("0.00") if is_jasa else (u["explicit_hpp"] if u["explicit_hpp"] is not None and u["explicit_hpp"] > 0 else (base_cost * u["konversi"]).quantize(Decimal("0.01")))
            db.add(
                ItemUnit(
                    product_id=prod.id,
                    nama_satuan=u["nama_satuan"],
                    konversi=u["konversi"],
                    barcode=u["barcode"],
                    harga_pokok=u_hpp,
                    is_default_unit=u["is_default_unit"],
                )
            )

        if tipe_harga == "Berdasarkan Jumlah":
            harga_jumlah = _to_decimal(row.get("harga_jumlah"))
            min_qty = _to_int(row.get("min_qty"), 2)
            if harga_jumlah <= 0 or min_qty < 2:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"{row_label}: harga_jumlah > 0 dan min_qty >= 2 wajib untuk skema jumlah."})
            db.add(ItemPrice(product_id=prod.id, tipe_harga="Berdasarkan Jumlah", unit_name=base_unit_name, harga_jual=sell_price, margin_persen=Decimal("0.00"), min_qty=1))
            db.add(ItemPrice(product_id=prod.id, tipe_harga="Berdasarkan Jumlah", unit_name=base_unit_name, harga_jual=harga_jumlah, margin_persen=Decimal("0.00"), min_qty=min_qty))
        elif tipe_harga == "Level Harga":
            l1 = _to_decimal(row.get("harga_level_1"))
            l2 = _to_decimal(row.get("harga_level_2"))
            if l1 <= 0 and l2 <= 0:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"{row_label}: minimal satu level harga harus > 0."})
            for u in units_spec:
                if l1 > 0:
                    db.add(ItemPrice(product_id=prod.id, tipe_harga="Level Harga", unit_name=u["nama_satuan"], harga_jual=(l1 * u["konversi"]).quantize(Decimal("0.01")), margin_persen=Decimal("0.00"), min_qty=1))
                if l2 > 0:
                    db.add(ItemPrice(product_id=prod.id, tipe_harga="Level Harga", unit_name=u["nama_satuan"], harga_jual=(l2 * u["konversi"]).quantize(Decimal("0.01")), margin_persen=Decimal("0.00"), min_qty=2))
        else:
            for u in units_spec:
                db.add(ItemPrice(product_id=prod.id, tipe_harga="Berdasarkan Satuan", unit_name=u["nama_satuan"], harga_jual=u["harga_jual"], margin_persen=Decimal("0.00"), min_qty=1))

        stok_awal = max(0, _to_int(row.get("stok_awal"), 0))
        if stok_awal > 0 and not is_jasa:
            opening_unit_raw = (row.get("satuan_stok_awal") or row.get("stok_awal_satuan") or base_unit_name).strip()
            matched_unit = next((u for u in units_spec if u["nama_satuan"].lower() == opening_unit_raw.lower()), None)
            if matched_unit is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"{row_label}: satuan stok awal '{opening_unit_raw}' tidak cocok dengan satuan produk."})
            opening_base = stok_awal * matched_unit["konversi"]
            ref = f"IMP-{uuid.uuid4().hex[:10].upper()}"
            append_stock_movement(
                db,
                branch_id=branch_id,
                product_id=prod.id,
                tipe_transaksi="ADJUSTMENT_MASUK",
                qty_masuk=opening_base,
                qty_keluar=0,
                unit_name=matched_unit["nama_satuan"],
                no_ref=ref,
                referensi_no=ref,
                tipe="IMPORT",
                keterangan=f"Stok awal impor {ref}",
            )

        imported_count += 1

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="IMPORT_PRODUCTS",
        entity_type="item_products",
        entity_id=str(imported_count),
        new_values={"importedCount": imported_count},
    )
    db.commit()
    return imported_count


def create_legacy_product(db: Session, payload: dict, branch_id: int, actor: AuthenticatedPrincipal) -> None:
    barcode = (payload.get("barcode") or "").strip().upper()
    nama = (payload.get("nama_barang") or "").strip()
    if not barcode or not nama:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Barcode dan nama barang wajib diisi."})
    _validate_identifiers(db, kode_item=barcode, barcodes=[barcode])

    unit_name = "Pcs"
    if payload.get("unit_id"):
        unit = db.get(Unit, int(payload["unit_id"]))
        if unit is not None:
            unit_name = unit.nama_satuan

    is_jasa = (payload.get("jenis") or "barang").strip().lower() == "jasa"
    prod = ItemProduct(
        tipe_item="Jasa" if is_jasa else "Barang",
        kode_item=barcode,
        nama_item=nama,
        tipe_harga="Berdasarkan Satuan",
        stok_minimal=max(0, _to_int(payload.get("stok_minimal"), 5)),
    )
    db.add(prod)
    db.flush()

    db.add(
        ItemUnit(
            product_id=prod.id,
            nama_satuan=unit_name,
            konversi=1,
            barcode=barcode,
            harga_pokok=_to_decimal(payload.get("harga_beli")),
            is_default_unit=1,
        )
    )
    db.add(
        ItemPrice(
            product_id=prod.id,
            tipe_harga="Berdasarkan Satuan",
            unit_name=unit_name,
            harga_jual=_to_decimal(payload.get("harga_jual")),
            margin_persen=Decimal("0.00"),
            min_qty=1,
        )
    )
    stok = 0 if is_jasa else max(0, _to_int(payload.get("stok"), 0))
    if stok > 0:
        append_stock_movement(
            db,
            branch_id=branch_id,
            product_id=prod.id,
            tipe_transaksi="ADJUSTMENT_MASUK",
            qty_masuk=stok,
            unit_name=unit_name,
            no_ref=f"INIT-{prod.id}",
            referensi_no=f"INIT-{prod.id}",
            tipe="INIT",
            keterangan="Stok awal produk",
        )
    record_audit(db, user_id=actor.id, branch_id=branch_id, action="CREATE_PRODUCT", entity_type="item_products", entity_id=prod.id)
    db.commit()


def update_legacy_product(db: Session, product_id: int, payload: dict, actor: AuthenticatedPrincipal) -> None:
    prod = db.get(ItemProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})

    barcode = (payload.get("barcode") or prod.kode_item).strip().upper()
    nama = (payload.get("nama_barang") or prod.nama_item).strip()
    _validate_identifiers(db, kode_item=barcode, barcodes=[barcode], exclude_product_id=product_id)

    is_jasa = (payload.get("jenis") or "barang").strip().lower() == "jasa"
    prod.kode_item = barcode
    prod.nama_item = nama
    prod.tipe_item = "Jasa" if is_jasa else "Barang"
    prod.stok_minimal = max(0, _to_int(payload.get("stok_minimal"), prod.stok_minimal))

    unit = db.scalar(select(ItemUnit).where(ItemUnit.product_id == product_id).order_by(desc(ItemUnit.is_default_unit)))
    if unit is not None:
        unit.barcode = barcode
        unit.harga_pokok = _to_decimal(payload.get("harga_beli"))
    price = db.scalar(select(ItemPrice).where(ItemPrice.product_id == product_id))
    if price is not None:
        price.harga_jual = _to_decimal(payload.get("harga_jual"))
    record_audit(db, user_id=actor.id, branch_id=actor.branch_id, action="UPDATE_PRODUCT", entity_type="item_products", entity_id=product_id)
    db.commit()


def delete_product(db: Session, product_id: int, actor: AuthenticatedPrincipal) -> None:
    prod = db.get(ItemProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})
    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="DELETE_PRODUCT",
        entity_type="item_products",
        entity_id=product_id,
        old_values={"kode_item": prod.kode_item, "nama_item": prod.nama_item},
    )
    db.delete(prod)
    db.commit()
