"""Audit log read-only admin endpoint."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, require_admin, verify_api_key
from app.modules.audit_logs.service import list_audit_logs

router = APIRouter(prefix="/audit-logs", tags=["Audit Logs"], dependencies=[Depends(verify_api_key)])


@router.get("")
def get_audit_logs(
    entity_type: str | None = Query(default=None),
    action: str | None = Query(default=None),
    branch_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Return recent audit trail records (admin only)."""
    return {
        "success": True,
        "data": list_audit_logs(db, entity_type=entity_type, action=action, branch_id=branch_id, limit=limit),
    }
