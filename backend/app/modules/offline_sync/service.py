"""Idempotent offline queue processor with per-item savepoint isolation."""

import hashlib
import json
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.dependencies import AuthenticatedPrincipal
from app.models.core_models import OfflineSyncLog
from app.modules.sales.service import create_sale


def _payload_digest(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def push_offline_transactions(
    db: Session,
    transactions: list[dict],
    branch_id: int,
    actor: AuthenticatedPrincipal,
) -> dict:
    synced = 0
    duplicates = 0
    failed = 0
    results: list[dict] = []

    for item in transactions:
        cid = item["client_transaction_id"].strip()
        entity_type = (item.get("entity_type") or "sale").strip().lower()
        payload = dict(item.get("payload") or {})
        digest = _payload_digest(payload)

        existing_log = db.scalar(select(OfflineSyncLog).where(OfflineSyncLog.client_transaction_id == cid))
        if existing_log is not None:
            duplicates += 1
            results.append(
                {
                    "client_transaction_id": cid,
                    "status": "DUPLICATE",
                    "server_record_id": existing_log.server_record_id,
                }
            )
            continue

        if entity_type != "sale":
            failed += 1
            results.append(
                {
                    "client_transaction_id": cid,
                    "status": "FAILED",
                    "error": f"entity_type '{entity_type}' belum didukung.",
                }
            )
            continue

        payload["client_transaction_id"] = cid
        try:
            with db.begin_nested():
                sale_res = create_sale(db, payload, branch_id, actor, commit=False)
                server_id = sale_res["saleId"]
                sync_status = "DUPLICATE" if sale_res.get("idempotent_replay") else "SYNCED"
                db.add(
                    OfflineSyncLog(
                        client_transaction_id=cid,
                        entity_type="sale",
                        branch_id=branch_id,
                        user_id=actor.id,
                        payload_hash=digest,
                        status=sync_status,
                        server_record_id=server_id,
                    )
                )
            if sale_res.get("idempotent_replay"):
                duplicates += 1
            else:
                synced += 1
            results.append(
                {
                    "client_transaction_id": cid,
                    "status": sync_status,
                    "server_record_id": server_id,
                    "no_faktur": sale_res["no_faktur"],
                }
            )
        except Exception as exc:
            failed += 1
            err_msg = getattr(exc, "detail", None)
            if isinstance(err_msg, dict):
                err_msg = err_msg.get("message")
            results.append(
                {
                    "client_transaction_id": cid,
                    "status": "FAILED",
                    "error": str(err_msg or exc),
                }
            )

    db.commit()
    return {"synced": synced, "duplicates": duplicates, "failed": failed, "results": results}


def list_sync_logs(db: Session, branch_id: int, limit: int = 100) -> list[dict]:
    rows = db.scalars(
        select(OfflineSyncLog)
        .where(OfflineSyncLog.branch_id == branch_id)
        .order_by(desc(OfflineSyncLog.id))
        .limit(max(1, min(limit, 500)))
    ).all()
    return [
        {
            "id": r.id,
            "client_transaction_id": r.client_transaction_id,
            "entity_type": r.entity_type,
            "branch_id": r.branch_id,
            "user_id": r.user_id,
            "status": r.status,
            "server_record_id": r.server_record_id,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
