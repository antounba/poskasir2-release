"""Pydantic schemas for sales endpoints."""

from typing import Any
from pydantic import BaseModel, Field


class SaleItemInput(BaseModel):
    product_id: int | None = None
    qty: int = 1
    satuan: str | None = "Pcs"
    harga_satuan: float | int | str = 0
    subtotal: float | int | str | None = None


class SaleCreateRequest(BaseModel):
    no_faktur: str | None = None
    tanggal: str | None = None
    user_id: int | None = None
    customer_id: int | None = None
    subtotal: float | int | str = 0
    diskon: float | int | str = 0
    total_bayar: float | int | str = 0
    jumlah_uang: float | int | str = 0
    kembalian: float | int | str = 0
    metode_pembayaran: str | None = "Tunai"
    status_pembayaran: str | None = "Lunas"
    print_mode: str | None = "thermal"
    keterangan_antrian: str | None = None
    keterangan: str | None = None
    client_transaction_id: str | None = None
    items: list[SaleItemInput] = Field(default_factory=list)


class SaleUpdateRequest(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    diskon: float | int | str | None = 0
    jumlah_uang: float | int | str | None = None
    metode_pembayaran: str | None = None
    status_pembayaran: str | None = None
    customer_id: int | None = None
    keterangan: str | None = None
    tanggal: str | None = None


class PaymentStatusUpdateRequest(BaseModel):
    status_pembayaran: str | None = None
    metode_pembayaran: str | None = None
    customer_id: int | None = None
    jumlah_uang: float | int | str | None = None
    keterangan: str | None = None
