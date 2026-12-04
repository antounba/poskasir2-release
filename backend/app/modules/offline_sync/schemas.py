"""Pydantic schemas for offline synchronization."""

from typing import Any
from pydantic import BaseModel, Field


class OfflineTxEnvelope(BaseModel):
    client_transaction_id: str = Field(min_length=8, max_length=64)
    entity_type: str = "sale"
    payload: dict[str, Any] = Field(default_factory=dict)


class OfflinePushRequest(BaseModel):
    transactions: list[OfflineTxEnvelope] = Field(default_factory=list)
