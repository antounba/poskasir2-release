"""Pydantic schemas for purchases."""

from typing import Any
from pydantic import BaseModel, Field


class PurchasePayload(BaseModel):
    supplier_id: int | None = None
    total_amount: float | int | str = 0
    items: list[dict[str, Any]] = Field(default_factory=list)
    notes: str | None = None
    updateMasterPrices: bool = False
    invoice_no: str | None = None
    transaction_date: str | None = None
