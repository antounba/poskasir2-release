"""User management business logic with Argon2id hashing and audit trail."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.dependencies import AuthenticatedPrincipal
from app.core.security import hash_secret, verify_secret
from app.models.core_models import Branch, User
from app.modules.audit_logs.service import record_audit


def list_users(db: Session) -> list[dict]:
    rows = db.scalars(select(User).order_by(User.id.asc())).all()
    return [
        {
            "id": row.id,
            "username": row.username,
            "name": row.name,
            "role": row.role,
            "branch_id": row.branch_id or 1,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def create_user(db: Session, payload: dict, actor: AuthenticatedPrincipal) -> None:
    username = (payload.get("username") or "").strip()
    name = (payload.get("name") or "").strip()
    password = payload.get("password") or ""
    role = (payload.get("role") or "kasir").strip() or "kasir"
    branch_id = int(payload.get("branch_id") or 1)

    if not username or not name or not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Username, nama, dan password wajib diisi!"},
        )
    if db.scalar(select(User).where(User.username == username)) is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Username sudah terdaftar!"},
        )
    if db.get(Branch, branch_id) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Cabang tidak ditemukan."},
        )

    user = User(
        username=username,
        name=name,
        password=hash_secret(password),
        role=role,
        branch_id=branch_id,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="CREATE_USER",
        entity_type="users",
        entity_id=user.id,
        new_values={"username": username, "name": name, "role": role, "branch_id": branch_id},
    )
    db.commit()


def update_user(db: Session, user_id: int, payload: dict, actor: AuthenticatedPrincipal) -> None:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "User tidak ditemukan."})

    username = (payload.get("username") or "").strip()
    name = (payload.get("name") or "").strip()
    role = (payload.get("role") or user.role).strip()
    if not username or not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Username dan nama wajib diisi."})

    dup = db.scalar(select(User).where(User.username == username, User.id != user_id))
    if dup is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Username sudah digunakan user lain."})

    old_values = {"username": user.username, "name": user.name, "role": user.role, "branch_id": user.branch_id}
    user.username = username
    user.name = name
    user.role = role
    if payload.get("branch_id") is not None:
        branch_id = int(payload["branch_id"])
        if db.get(Branch, branch_id) is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Cabang tidak ditemukan."})
        user.branch_id = branch_id

    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="UPDATE_USER",
        entity_type="users",
        entity_id=user.id,
        old_values=old_values,
        new_values={"username": user.username, "name": user.name, "role": user.role, "branch_id": user.branch_id},
    )
    db.commit()


def reset_user_password(db: Session, user_id: int, new_password: str, actor: AuthenticatedPrincipal) -> None:
    if not new_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Password baru wajib diisi!"})
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "User tidak ditemukan."})

    user.password = hash_secret(new_password)
    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="RESET_USER_PASSWORD",
        entity_type="users",
        entity_id=user.id,
    )
    db.commit()


def change_own_password(db: Session, payload: dict, actor: AuthenticatedPrincipal) -> None:
    old_password = payload.get("oldPassword") or ""
    new_password = payload.get("newPassword") or ""
    if not old_password or not new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Password lama dan baru wajib diisi!"},
        )

    user = db.get(User, actor.id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "User tidak ditemukan."})

    valid, _ = verify_secret(old_password, user.password)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Password lama tidak sesuai!"},
        )

    user.password = hash_secret(new_password)
    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="CHANGE_OWN_PASSWORD",
        entity_type="users",
        entity_id=user.id,
    )
    db.commit()


def delete_user(db: Session, user_id: int, actor: AuthenticatedPrincipal) -> None:
    if user_id == actor.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Tidak dapat menghapus akun yang sedang aktif."})
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "User tidak ditemukan."})

    record_audit(
        db,
        user_id=actor.id,
        branch_id=actor.branch_id,
        action="DELETE_USER",
        entity_type="users",
        entity_id=user.id,
        old_values={"username": user.username, "role": user.role},
    )
    db.delete(user)
    db.commit()
