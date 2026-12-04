"""Pydantic schemas for stock opnames & adjustments."""

from pydantic import BaseModel, Field


class AdjustStockRequest(BaseModel):
    product_id: int
    unit_name: str | None = "Pcs"
    qty: int
    tipe_penyesuaian: str = "MASUK"
    keterangan: str | None = None


class BatchAdjustItem(BaseModel):
    product_id: int
    unit_name: str | None = "Pcs"
    qty: int


class BatchAdjustRequest(BaseModel):
    tipe_penyesuaian: str = "MASUK"
    keterangan: str | None = None
    items: list[BatchAdjustItem] = Field(default_factory=list)


class MinStockUpdate(BaseModel):
    stok_minimal: int = 5
