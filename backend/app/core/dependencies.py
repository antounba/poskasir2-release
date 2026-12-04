"""FastAPI dependency guards for API key, JWT, RBAC, rate limiting, and branch isolation."""

from dataclasses import dataclass
import hmac
from fastapi import Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import TokenError, decode_access_token, rate_limiter
from app.models.core_models import Branch, User

ADMIN_ROLES = {"admin", "superadmin", "administrator", "owner"}


@dataclass
class AuthenticatedPrincipal:
    """Resolved authenticated user bound to current request."""

    id: int
    username: str
    name: str
    role: str
    branch_id: int

    @property
    def is_admin(self) -> bool:
        return (self.role or "").strip().lower() in ADMIN_ROLES


def verify_api_key(x_api_key: str | None = Header(default=None, alias="x-api-key")) -> None:
    """Validate x-api-key header when API_SECRET_KEY is configured."""
    expected = get_settings().API_SECRET_KEY
    if not expected:
        return
    if not x_api_key or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "API Key tidak valid atau tidak ditemukan."},
        )


def get_current_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
) -> AuthenticatedPrincipal:
    """Decode Bearer JWT and ensure user still exists in database."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "success": False,
                "code": "SESSION_REQUIRED",
                "message": "Sesi login diperlukan.",
            },
        )
    token = authorization.split(" ", 1)[1].strip()
    try:
        claims = decode_access_token(token)
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "code": exc.code, "message": exc.message},
        ) from exc

    user_id = claims.get("id")
    user = db.get(User, user_id) if user_id is not None else None
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "success": False,
                "code": "SESSION_INVALID",
                "message": "Akun pengguna tidak ditemukan.",
            },
        )
    return AuthenticatedPrincipal(
        id=user.id,
        username=user.username,
        name=user.name,
        role=user.role or "kasir",
        branch_id=user.branch_id or 1,
    )


def require_admin(
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
) -> AuthenticatedPrincipal:
    """Require an administrative role."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"success": False, "message": "Akses ditolak: hanya admin yang diizinkan."},
        )
    return current_user


def get_active_branch_id(
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    x_branch_id: int | None = Header(default=None, alias="x-branch-id"),
    branch_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> int:
    """Enforce multi-branch isolation.

    Non-admin users are locked to their assigned branch_id. Admins may switch to any active branch.
    """
    requested = branch_id if branch_id is not None else x_branch_id
    if requested is None:
        return current_user.branch_id or 1

    if requested <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "branch_id tidak valid."},
        )

    if not current_user.is_admin and requested != (current_user.branch_id or 1):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"success": False, "message": "Akses antar cabang ditolak untuk akun ini."},
        )

    branch = db.get(Branch, requested)
    if branch is None or not branch.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"success": False, "message": "Cabang tidak ditemukan atau nonaktif."},
        )
    return branch.id


def enforce_rate_limit(bucket: str, max_requests: int = 10, window_seconds: int = 60):
    """Dependency factory for rate limiting sensitive auth endpoints."""

    def _checker(request: Request) -> None:
        client_host = request.client.host if request.client else "unknown"
        if not rate_limiter.check(f"{bucket}:{client_host}", max_requests, window_seconds):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "success": False,
                    "message": "Terlalu banyak percobaan. Silakan tunggu beberapa saat.",
                },
            )

    return _checker
