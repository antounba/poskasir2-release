"""Pydantic schemas for auth endpoints."""

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = ""
    password: str = ""
    pin: str | None = None
    newPinInput: str | None = None


class SetPinRequest(BaseModel):
    username: str = ""
    password: str = ""
    pin: str = ""


class LoginPinRequest(BaseModel):
    username: str = ""
    pin: str = ""


class PinStatusRequest(BaseModel):
    usernames: list[str] = Field(default_factory=list)


class VerifyAdminRequest(BaseModel):
    password: str = ""
