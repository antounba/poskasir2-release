"""Barcode template CRUD (53 fields, camelCase/snake_case input, camelCase output, 3 default presets)."""

from decimal import Decimal, InvalidOperation
from typing import Any
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.integration_models import BarcodeTemplate

ALLOWED_POSITIONS = {
    "top-full", "top-left", "top", "top-right",
    "center-full", "left", "center", "right",
    "bottom-full", "bottom-left", "bottom", "bottom-right",
}

# Mapping (camelCase_key, snake_case_col, kind, default)
FIELD_SPEC: list[tuple[str, str, str, Any]] = [
    ("name", "name", "str", ""),
    ("labelType", "label_type", "str", "produk"),
    ("widthMm", "width_mm", "dec", "110.00"),
    ("heightMm", "height_mm", "dec", "15.00"),
    ("columns", "columns_count", "int", 3),
    ("gapMm", "gap_mm", "dec", "2.00"),
    ("paddingMm", "padding_mm", "dec", "1.00"),
    ("showQr", "show_qr", "bool", True),
    ("qrPosition", "qr_position", "pos", "left"),
    ("qrSizeMm", "qr_size_mm", "dec", "8.00"),
    ("qrOffsetXMm", "qr_offset_x_mm", "dec", "0.00"),
    ("qrOffsetYMm", "qr_offset_y_mm", "dec", "0.00"),
    ("showBarcode", "show_barcode", "bool", True),
    ("barcodePosition", "barcode_position", "pos", "center"),
    ("barcodeWidthMm", "barcode_width_mm", "dec", "20.00"),
    ("barcodeHeightMm", "barcode_height_mm", "dec", "7.00"),
    ("showBarcodeValue", "show_barcode_value", "bool", True),
    ("barcodeFontSizePt", "barcode_font_size_pt", "dec", "5.0"),
    ("barcodeOffsetXMm", "barcode_offset_x_mm", "dec", "0.00"),
    ("barcodeOffsetYMm", "barcode_offset_y_mm", "dec", "0.00"),
    ("showProductName", "show_product_name", "bool", True),
    ("namePosition", "name_position", "pos", "top-full"),
    ("nameFontSizePt", "name_font_size_pt", "dec", "6.0"),
    ("nameWidthMm", "name_width_mm", "dec", "0.00"),
    ("nameWrap", "name_wrap", "bool", True),
    ("nameMaxLines", "name_max_lines", "int", 0),
    ("showNameUnit", "show_name_unit", "bool", False),
    ("nameOffsetXMm", "name_offset_x_mm", "dec", "0.00"),
    ("nameOffsetYMm", "name_offset_y_mm", "dec", "0.00"),
    ("showPrice", "show_price", "bool", True),
    ("pricePosition", "price_position", "pos", "bottom-full"),
    ("priceFontSizePt", "price_font_size_pt", "dec", "7.0"),
    ("priceWidthMm", "price_width_mm", "dec", "0.00"),
    ("showPriceUnit", "show_price_unit", "bool", True),
    ("showPriceCurrency", "show_price_currency", "bool", True),
    ("priceOffsetXMm", "price_offset_x_mm", "dec", "0.00"),
    ("priceOffsetYMm", "price_offset_y_mm", "dec", "0.00"),
    ("showStoreName", "show_store_name", "bool", False),
    ("storeNameText", "store_name_text", "str", ""),
    ("storeNameDirection", "store_name_direction", "str", "bottom-to-top"),
    ("storeNameFontSizePt", "store_name_font_size_pt", "dec", "5.5"),
    ("storeNameOffsetXMm", "store_name_offset_x_mm", "dec", "0.00"),
    ("storeNameOffsetYMm", "store_name_offset_y_mm", "dec", "0.00"),
    ("fontFamily", "font_family", "str", "Arial, Helvetica, sans-serif"),
    ("storeNameFontFamily", "store_name_font_family", "str", "Arial, Helvetica, sans-serif"),
    ("nameFontFamily", "name_font_family", "str", "Arial, Helvetica, sans-serif"),
    ("priceFontFamily", "price_font_family", "str", "Arial, Helvetica, sans-serif"),
    ("barcodeFontFamily", "barcode_font_family", "str", '"Courier New", Courier, monospace'),
    ("printerName", "printer_name", "opt_str", None),
    ("isDefault", "is_default", "bool", False),
]


def _coerce_value(val: Any, kind: str, default: Any) -> Any:
    if val is None:
        return Decimal(default) if kind == "dec" else default
    if kind == "bool":
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in {"1", "true", "yes"}
    if kind == "int":
        return int(float(str(val)))
    if kind == "dec":
        try:
            return Decimal(str(val))
        except (InvalidOperation, ValueError):
            return Decimal(default)
    if kind == "pos":
        pos = str(val).strip()
        return pos if pos in ALLOWED_POSITIONS else default
    if kind == "opt_str":
        s = str(val).strip()
        return s or None
    return str(val).strip()


def map_row_to_template(row: BarcodeTemplate) -> dict[str, Any]:
    out: dict[str, Any] = {"id": row.id}
    for camel, snake, kind, _ in FIELD_SPEC:
        val = getattr(row, snake)
        if kind == "dec" and val is not None:
            out[camel] = float(val)
        else:
            out[camel] = val
    out["createdAt"] = row.created_at.isoformat() if row.created_at else None
    out["updatedAt"] = row.updated_at.isoformat() if row.updated_at else None
    return out


def ensure_default_templates(db: Session) -> None:
    count = db.scalar(select(func.count(BarcodeTemplate.id))) or 0
    if count > 0:
        return
    presets = [
        {
            "name": "Standar 3 Kolom",
            "label_type": "produk",
            "width_mm": Decimal("110.00"),
            "height_mm": Decimal("15.00"),
            "columns_count": 3,
            "is_default": True,
        },
        {
            "name": "Label Produk 2 Kolom",
            "label_type": "produk",
            "width_mm": Decimal("70.00"),
            "height_mm": Decimal("20.00"),
            "columns_count": 2,
            "is_default": False,
        },
        {
            "name": "Label Rak Toko 1 Kolom",
            "label_type": "rak",
            "width_mm": Decimal("50.00"),
            "height_mm": Decimal("30.00"),
            "columns_count": 1,
            "is_default": False,
        },
    ]
    for p in presets:
        db.add(BarcodeTemplate(**p))
    db.commit()


def _extract_fields(payload: dict[str, Any], partial: bool = False) -> dict[str, Any]:
    extracted: dict[str, Any] = {}
    for camel, snake, kind, default in FIELD_SPEC:
        has_camel = camel in payload
        has_snake = snake in payload
        if partial and not has_camel and not has_snake:
            continue
        raw = payload.get(camel) if has_camel else payload.get(snake)
        extracted[snake] = _coerce_value(raw, kind, default)
    return extracted


def list_templates(db: Session) -> list[dict[str, Any]]:
    ensure_default_templates(db)
    rows = db.scalars(select(BarcodeTemplate).order_by(BarcodeTemplate.is_default.desc(), BarcodeTemplate.id.asc())).all()
    return [map_row_to_template(r) for r in rows]


def get_template_by_id(db: Session, template_id: int) -> dict[str, Any]:
    if template_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "ID template tidak valid."})
    row = db.get(BarcodeTemplate, template_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Template barcode tidak ditemukan."})
    return map_row_to_template(row)


def create_or_upsert_template(db: Session, payload: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    fields = _extract_fields(payload, partial=False)
    name = (fields.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama template wajib diisi."})
    fields["name"] = name

    existing = db.scalar(select(BarcodeTemplate).where(func.lower(BarcodeTemplate.name) == name.lower()))
    if fields.get("is_default"):
        db.query(BarcodeTemplate).update({BarcodeTemplate.is_default: False})

    if existing is not None:
        for k, v in fields.items():
            setattr(existing, k, v)
        db.commit()
        db.refresh(existing)
        return False, map_row_to_template(existing)

    row = BarcodeTemplate(**fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return True, map_row_to_template(row)


def update_template(db: Session, template_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if template_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "ID template tidak valid."})
    row = db.get(BarcodeTemplate, template_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Template barcode tidak ditemukan."})

    fields = _extract_fields(payload, partial=True)
    if "name" in fields:
        new_name = (fields["name"] or "").strip()
        if not new_name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nama template tidak boleh kosong."})
        dup = db.scalar(select(BarcodeTemplate).where(func.lower(BarcodeTemplate.name) == new_name.lower(), BarcodeTemplate.id != template_id))
        if dup is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"success": False, "message": "Nama template sudah digunakan."})
        fields["name"] = new_name

    if fields.get("is_default"):
        db.query(BarcodeTemplate).filter(BarcodeTemplate.id != template_id).update({BarcodeTemplate.is_default: False})

    for k, v in fields.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return map_row_to_template(row)


def set_default_template(db: Session, template_id: int) -> dict[str, Any]:
    if template_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "ID template tidak valid."})
    row = db.get(BarcodeTemplate, template_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Template barcode tidak ditemukan."})
    db.query(BarcodeTemplate).update({BarcodeTemplate.is_default: False})
    row.is_default = True
    db.commit()
    db.refresh(row)
    return map_row_to_template(row)


def delete_template(db: Session, template_id: int) -> None:
    if template_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "ID template tidak valid."})
    row = db.get(BarcodeTemplate, template_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Template barcode tidak ditemukan."})
    db.delete(row)
    db.commit()
