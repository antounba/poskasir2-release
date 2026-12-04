"""Pydantic schemas for branch management."""

from pydantic import BaseModel, Field


class BranchCreate(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    address: str | None = None
    phone: str | None = Field(default=None, max_length=30)
    is_active: bool = True


class BranchUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=30)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = None
    phone: str | None = Field(default=None, max_length=30)
    is_active: bool | None = None
