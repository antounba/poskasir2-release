"""Pydantic schemas for customers."""

from decimal import Decimal
from pydantic import BaseModel


class CustomerPayload(BaseModel):
    kode_pelanggan: str | None = None
    nama: str = ""
    telepon: str | None = ""
    alamat: str | None = ""
    level_harga: str | None = "level_1"
    limit_cashbon: Decimal | float | int | str | None = 0
