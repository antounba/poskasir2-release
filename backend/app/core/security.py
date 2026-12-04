"""Argon2id hashing, legacy bcrypt verification, JWT tokens, and rate limiting."""

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import hmac
import re
import time
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
import bcrypt
import jwt

from app.core.config import get_settings

PIN_PATTERN = re.compile(r"^\d{6}$")
_ARGON2 = PasswordHasher()
_FALLBACK_DEV_JWT = "dev-only-ephemeral-jwt-signing-key-change-me"


class TokenError(Exception):
    """Raised when JWT decoding fails with a specific compatibility error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def hash_secret(plain: str) -> str:
    """Hash a password or PIN with Argon2id."""
    return _ARGON2.hash(plain)


def is_bcrypt_hash(value: str) -> bool:
    return value.startswith(("$2a$", "$2b$", "$2y$"))


def is_argon2_hash(value: str) -> bool:
    return value.startswith("$argon2")


def verify_secret(plain: str, stored: str | None) -> tuple[bool, bool]:
    """Verify plain secret against Argon2, legacy bcrypt, or legacy plaintext.

    Returns (is_valid, needs_rehash).
    """
    if not plain or not stored:
        return False, False

    if is_argon2_hash(stored):
        try:
            _ARGON2.verify(stored, plain)
            return True, _ARGON2.check_needs_rehash(stored)
        except (VerifyMismatchError, InvalidHashError):
            return False, False

    if is_bcrypt_hash(stored):
        try:
            ok = bcrypt.checkpw(plain.encode("utf-8"), stored.encode("utf-8"))
            return ok, ok
        except ValueError:
            return False, False

    if get_settings().ALLOW_LEGACY_PLAINTEXT_UPGRADE:
        ok = hmac.compare_digest(plain, stored)
        return ok, ok
    return False, False


def _jwt_key() -> str:
    settings = get_settings()
    if settings.JWT_SECRET:
        return settings.JWT_SECRET
    if settings.APP_ENV.lower() == "production":
        raise RuntimeError("JWT_SECRET wajib dikonfigurasi pada production.")
    return _FALLBACK_DEV_JWT


def create_access_token(
    user_id: int,
    username: str,
    role: str,
    branch_id: int = 1,
) -> tuple[str, int]:
    """Create HS256 JWT token and return (token, expires_at_epoch_ms)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expires_delta = timedelta(minutes=max(1, settings.JWT_EXPIRES_MINUTES))
    exp = now + expires_delta
    payload: dict[str, Any] = {
        "id": user_id,
        "username": username,
        "role": role,
        "branch_id": branch_id,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, _jwt_key(), algorithm="HS256")
    return token, int(exp.timestamp()) * 1000


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode JWT token or raise TokenError with SESSION_EXPIRED / SESSION_INVALID."""
    try:
        return jwt.decode(token, _jwt_key(), algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("SESSION_EXPIRED", "Sesi login telah berakhir, silakan login ulang.") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenError("SESSION_INVALID", "Token sesi tidak valid.") from exc


class InMemoryRateLimiter:
    """Simple sliding-window rate limiter keyed by endpoint bucket and client key."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, max_requests: int, window_seconds: int) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= max_requests:
            return False
        bucket.append(now)
        return True

    def clear(self) -> None:
        self._hits.clear()


rate_limiter = InMemoryRateLimiter()
