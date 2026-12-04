"""Offline synchronization routes (`/api/offline-sync/*`)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    verify_api_key,
)
from app.modules.offline_sync.schemas import OfflinePushRequest
from app.modules.offline_sync.service import list_sync_logs, push_offline_transactions

router = APIRouter(prefix="/offline-sync", tags=["Offline Sync"], dependencies=[Depends(verify_api_key)])


@router.post("/push")
def route_push_offline(
    body: OfflinePushRequest,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    summary = push_offline_transactions(
        db,
        [tx.model_dump() for tx in body.transactions],
        branch_id,
        current_user,
    )
    return {"success": True, "message": "Sinkronisasi offline selesai.", "data": summary}


@router.get("/status")
def route_sync_status(
    limit: int = Query(default=100, ge=1, le=500),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": list_sync_logs(db, branch_id, limit)}
