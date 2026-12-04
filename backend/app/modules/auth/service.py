"""Authentication, Quick PIN, Argon2 auto-rehash, and admin password verification."""

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dependencies import ADMIN_ROLES
from app.core.security import PIN_PATTERN, create_access_token, hash_secret, verify_secret
from app.models.core_models import User
from app.modules.audit_logs.service import record_audit


def build_session_response(user: User) -> dict:
    """Build session payload matching existing pos-app contract plus branch_id."""
    branch_id = user.branch_id or 1
    token, expires_at = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role or "kasir",
        branch_id=branch_id,
    )
    return {
        "id": user.id,
        "name": user.name,
        "username": user.username,
        "role": user.role or "kasir",
        "branch_id": branch_id,
        "has_pin": bool(user.pin_code),
        "token": token,
        "token_expires_at": expires_at,
    }


def login_with_password(
    db: Session,
    *,
    username: str,
    password: str,
    pin: str | None = None,
    ip_address: str | None = None,
) -> dict:
    uname = (username or "").strip()
    if not uname or not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Username dan password wajib diisi!"},
        )

    clean_pin = (pin or "").strip()
    if clean_pin and not PIN_PATTERN.match(clean_pin):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "PIN harus terdiri dari 6 digit angka!"},
        )

    user = db.scalar(select(User).where(User.username == uname))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "Username atau password salah!"},
        )

    valid, needs_rehash = verify_secret(password, user.password)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "Username atau password salah!"},
        )

    changed = False
    if needs_rehash:
        user.password = hash_secret(password)
        changed = True
    if clean_pin:
        user.pin_code = hash_secret(clean_pin)
        changed = True

    record_audit(
        db,
        user_id=user.id,
        branch_id=user.branch_id or 1,
        action="LOGIN_PASSWORD",
        entity_type="users",
        entity_id=user.id,
        new_values={"rehashed": needs_rehash, "pin_updated": bool(clean_pin)} if changed else None,
        ip_address=ip_address,
    )
    db.commit()
    return build_session_response(user)


def set_user_pin(db: Session, *, username: str, password: str, pin: str, ip_address: str | None = None) -> None:
    uname = (username or "").strip()
    clean_pin = (pin or "").strip()
    if not uname or not password or not clean_pin:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Username, password, dan PIN wajib diisi!"},
        )
    if not PIN_PATTERN.match(clean_pin):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "PIN harus 6 digit angka!"},
        )

    user = db.scalar(select(User).where(User.username == uname))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "Username atau password salah!"},
        )

    valid, needs_rehash = verify_secret(password, user.password)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "Username atau password salah!"},
        )

    if needs_rehash:
        user.password = hash_secret(password)
    user.pin_code = hash_secret(clean_pin)
    record_audit(
        db,
        user_id=user.id,
        branch_id=user.branch_id or 1,
        action="SET_PIN",
        entity_type="users",
        entity_id=user.id,
        ip_address=ip_address,
    )
    db.commit()


def login_with_pin(db: Session, *, username: str, pin: str, ip_address: str | None = None) -> dict:
    uname = (username or "").strip()
    clean_pin = (pin or "").strip()
    if not uname or not clean_pin:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Username dan PIN wajib diisi!"},
        )
    if not PIN_PATTERN.match(clean_pin):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "PIN harus 6 digit angka!"},
        )

    user = db.scalar(select(User).where(User.username == uname))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "Akun atau PIN salah!"},
        )

    if not user.pin_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "success": False,
                "code": "PIN_NOT_SET",
                "message": "PIN belum didaftarkan untuk akun ini!",
            },
        )

    valid, needs_rehash = verify_secret(clean_pin, user.pin_code)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"success": False, "message": "PIN yang Anda masukkan salah!"},
        )

    if needs_rehash:
        user.pin_code = hash_secret(clean_pin)

    record_audit(
        db,
        user_id=user.id,
        branch_id=user.branch_id or 1,
        action="LOGIN_PIN",
        entity_type="users",
        entity_id=user.id,
        ip_address=ip_address,
    )
    db.commit()
    return build_session_response(user)


def get_pin_statuses(db: Session, usernames: list[str]) -> list[dict]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in usernames:
        name = (raw or "").strip()
        if name and name not in seen:
            seen.add(name)
            cleaned.append(name)
        if len(cleaned) >= 50:
            break
    if not cleaned:
        return []

    rows = db.scalars(select(User).where(User.username.in_(cleaned))).all()
    return [
        {
            "username": row.username,
            "name": row.name,
            "role": row.role,
            "has_pin": bool(row.pin_code),
        }
        for row in rows
    ]


def verify_admin_password(db: Session, password: str) -> bool:
    if not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Password admin wajib diisi."},
        )
    admins = db.scalars(
        select(User).where(func.lower(User.role).in_(list(ADMIN_ROLES)))
    ).all()
    for admin in admins:
        valid, needs_rehash = verify_secret(password, admin.password)
        if valid:
            if needs_rehash:
                admin.password = hash_secret(password)
                db.commit()
            return True
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"success": False, "message": "Password admin tidak valid."},
    )
