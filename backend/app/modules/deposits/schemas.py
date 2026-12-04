"""Pydantic schemas for deposits."""

from pydantic import BaseModel


class DepositPayload(BaseModel):
    no_referensi: str | None = None
    customer_id: int | None = None
    kode_pelanggan: str | None = None
    nama_pelanggan: str | None = None
    tipe: str | None = "TOPUP"
    nominal: float | int | str = 0
    metode: str | None = "Tunai"
    tanggal: str | None = None
    keterangan: str | None = None
    no_faktur_terkait: str | None = None
