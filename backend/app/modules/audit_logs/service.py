"""Audit trail helper functions."""

from typing import Any
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.core_models import AuditLog


def record_audit(
    db: Session,
    *,
    user_id: int | None,
    branch_id: int | None,
    action: str,
    entity_type: str,
    entity_id: str | int | None = None,
    old_values: dict[str, Any] | None = None,
    new_values: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Append an audit entry in the active transaction."""
    entry = AuditLog(
        user_id=user_id,
        branch_id=branch_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        old_values=old_values,
        new_values=new_values,
        ip_address=ip_address,
    )
    db.add(entry)
    return entry


def list_audit_logs(
    db: Session,
    *,
    entity_type: str | None = None,
    action: str | None = None,
    branch_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Query recent audit logs with optional filters."""
    stmt = select(AuditLog).order_by(desc(AuditLog.id)).limit(max(1, min(limit, 500)))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if branch_id is not None:
        stmt = stmt.where(AuditLog.branch_id == branch_id)
    rows = db.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "user_id": row.user_id,
            "branch_id": row.branch_id,
            "action": row.action,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "old_values": row.old_values,
            "new_values": row.new_values,
            "ip_address": row.ip_address,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
