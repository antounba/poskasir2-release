"""Pydantic schemas for product endpoints."""

from typing import Any
from pydantic import BaseModel, Field


class ItemMahirPayload(BaseModel):
    dataUmum: dict[str, Any] = Field(default_factory=dict)
    satuanList: list[dict[str, Any]] = Field(default_factory=list)
    skemaHarga: dict[str, Any] = Field(default_factory=dict)


class DatasheetRowPayload(BaseModel):
    kode_item: str | None = None
    barcode: str | None = None
    nama_item: str = ""
    jenis: str | None = ""
    merek: str | None = ""
    keterangan: str | None = None
    satuan: str | None = "Pcs"
    harga_pokok: float | int | str | None = 0
    harga_jual: float | int | str | None = None
    harga_satuan: float | int | str | None = None
    harga_level_1: float | int | str | None = None
    harga_level_2: float | int | str | None = None
    harga_jual_level_2: float | int | str | None = None
    tipe_harga: str | None = None
    qty_tiers: list[dict[str, Any]] | None = None
    stok: int | str | None = 0
    stok_minimal: int | str | None = 5
    tipe_item: str | None = "Barang"
    unit_id: int | None = None
    price_id: int | None = None


class QuickPricePayload(BaseModel):
    harga_jual: float | int | str | None = None
    harga_pokok: float | int | str | None = None
    unit_name: str | None = None


class InlineUpdatePayload(BaseModel):
    field: str = ""
    value: float | int | str = 0
    priceId: int | None = None


class ProductImportPayload(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class LegacyProductPayload(BaseModel):
    barcode: str = ""
    nama_barang: str = ""
    jenis: str | None = "barang"
    unit_id: int | None = None
    harga_beli: float | int | str | None = 0
    harga_jual: float | int | str = 0
    stok: int | None = 0
    stok_minimal: int | None = 5
