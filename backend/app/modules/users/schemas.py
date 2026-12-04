"""Pydantic schemas for user management."""

from pydantic import BaseModel


class UserCreate(BaseModel):
    username: str = ""
    name: str = ""
    password: str = ""
    role: str = "kasir"
    branch_id: int = 1


class UserUpdate(BaseModel):
    username: str = ""
    name: str = ""
    role: str = "kasir"
    branch_id: int | None = None


class ResetPasswordRequest(BaseModel):
    newPassword: str = ""


class ChangeOwnPasswordRequest(BaseModel):
    userId: int | None = None
    username: str | None = None
    oldPassword: str = ""
    newPassword: str = ""
