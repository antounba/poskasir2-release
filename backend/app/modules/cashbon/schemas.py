"""Pydantic schemas for cashbon installment & settlement endpoints."""

from pydantic import BaseModel


class PayCashbonRequest(BaseModel):
    sale_id: int
    customer_id: int | None = None
    jumlah_bayar: float | int | str
    keterangan: str | None = ""


class PayAllCashbonRequest(BaseModel):
    customer_id: int
    jumlah_bayar: float | int | str | None = None
    keterangan: str | None = ""
