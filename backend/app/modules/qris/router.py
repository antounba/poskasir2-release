"""QRIS routes (`/api/qris/*`) — static subpaths ordered before `/{qris_id}`."""

import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    get_current_user,
    require_admin,
    verify_api_key,
)
from app.modules.qris.service import (
    create_qris_account,
    create_tarik_history,
    delete_qris_account,
    delete_tarik_history,
    get_combined_qris_transactions,
    get_notif_settings,
    get_tarik_history,
    list_qris_accounts,
    mark_tarik_wa_sent,
    process_dana_notify,
    process_incoming_webhook,
    qris_sse_hub,
    sandbox_create_dana_order,
    save_notif_settings,
    set_default_qris,
    update_qris_account,
)

# Public QRIS endpoints (SSE stream & payment gateway webhooks)
qris_public_router = APIRouter(prefix="/qris", tags=["QRIS Webhooks"])
# Protected QRIS endpoints
qris_router = APIRouter(prefix="/qris", tags=["QRIS"], dependencies=[Depends(verify_api_key)])


class NotifSettingsBody(BaseModel):
    sound_enabled: Any = None
    trigger_mode: str | None = None
    regenerate_token: bool = False
    dana_public_key: str | None = None
    dana_partner_id: str | None = None
    dana_auto_complete: Any = None


class TarikCreateBody(BaseModel):
    nominal: float | int | str
    biaya_admin: float | int | str = 0
    qris_account_id: int | None = None
    qris_nama: str | None = "QRIS"
    qris_provider: str | None = "QRIS"
    nama_pelanggan: str | None = None
    no_wa: str | None = None
    catatan: str | None = None
    kasir_nama: str | None = None
    wa_sent: Any = False


class TarikWaBody(BaseModel):
    no_wa: str | None = None


@qris_public_router.get("/stream")
async def stream_qris_notif(request: Request):
    queue = qris_sse_hub.subscribe()

    async def event_gen():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'ts': int(time.time() * 1000)})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            qris_sse_hub.unsubscribe(queue)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@qris_public_router.post("/incoming-notif")
async def route_incoming_notif(
    request: Request,
    token_q: str | None = Query(default=None, alias="token"),
    x_webhook_token: str | None = Header(default=None, alias="x-webhook-token"),
    db: Session = Depends(get_db),
):
    body = await request.json()
    if not isinstance(body, dict):
        body = {}
    token = body.get("token") or token_q or x_webhook_token
    res = process_incoming_webhook(db, token=token, payload=body)
    return {"success": True, "message": "Notifikasi QRIS diproses.", **res}


@qris_public_router.post("/dana/notify")
async def route_dana_notify(
    request: Request,
    x_signature: str | None = Header(default=None, alias="x-signature"),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    payload = json.loads(raw_body.decode("utf-8") or "{}")
    process_dana_notify(db, raw_body=raw_body, payload=payload, signature=x_signature)
    return {"responseCode": "2005600", "responseMessage": "Successful"}


@qris_router.get("/transactions")
def route_qris_transactions(
    startDate: str | None = Query(default=None),
    endDate: str | None = Query(default=None),
    source: str = Query(default="all"),
    search: str | None = Query(default=None),
    limit: int = Query(default=300),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    res = get_combined_qris_transactions(
        db,
        branch_id=branch_id,
        start_date=startDate,
        end_date=endDate,
        source=source,
        search=search,
        limit=limit,
    )
    return {"success": True, **res}


@qris_router.get("/tarik")
def route_get_tarik(
    startDate: str | None = Query(default=None),
    endDate: str | None = Query(default=None),
    qris_account_id: int | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=200),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    res = get_tarik_history(
        db,
        branch_id=branch_id,
        start_date=startDate,
        end_date=endDate,
        qris_account_id=qris_account_id,
        search=search,
        limit=limit,
    )
    return {"success": True, **res}


@qris_router.post("/tarik", status_code=status.HTTP_201_CREATED)
def route_create_tarik(
    body: TarikCreateBody,
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    data = create_tarik_history(db, body.model_dump(), branch_id, current_user)
    return {"success": True, "message": "Transaksi Tarik QRIS berhasil dicatat!", "data": data}


@qris_router.patch("/tarik/{tarik_id}/wa-sent")
def route_tarik_wa_sent(
    tarik_id: int,
    body: TarikWaBody,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    mark_tarik_wa_sent(db, tarik_id, branch_id, body.no_wa)
    return {"success": True, "message": "Status kirim WhatsApp diperbarui."}


@qris_router.delete("/tarik/{tarik_id}")
def route_delete_tarik(
    tarik_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    delete_tarik_history(db, tarik_id, branch_id, current_user)
    return {"success": True, "message": "Riwayat tarik QRIS berhasil dihapus."}


@qris_router.get("/notif-settings")
def route_get_notif_settings(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_notif_settings(db)}


@qris_router.put("/notif-settings")
def route_save_notif_settings(
    body: NotifSettingsBody,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    data = save_notif_settings(db, body.model_dump(exclude_unset=True))
    return {"success": True, "message": "Pengaturan notifikasi QRIS disimpan!", "data": data}


@qris_router.post("/dana/sandbox-create-order")
async def route_dana_sandbox(
    request: Request,
    _: AuthenticatedPrincipal = Depends(require_admin),
):
    body = await request.json()
    return await sandbox_create_dana_order(body if isinstance(body, dict) else {})


@qris_router.get("")
def route_get_all_qris(
    active: str | None = Query(default=None),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": list_qris_accounts(db, active_only=(active == "1"))}


@qris_router.post("", status_code=status.HTTP_201_CREATED)
async def route_create_qris(
    request: Request,
    _: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    data = await create_qris_account(db, request, branch_id)
    return {"success": True, "message": "Akun QRIS berhasil ditambahkan!", "data": data}


@qris_router.put("/{qris_id}")
async def route_update_qris(
    qris_id: int,
    request: Request,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    data = await update_qris_account(db, qris_id, request)
    return {"success": True, "message": "Akun QRIS berhasil diperbarui!", "data": data}


@qris_router.post("/{qris_id}/default")
def route_set_default_qris(
    qris_id: int,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    set_default_qris(db, qris_id)
    return {"success": True, "message": "Akun QRIS default diperbarui!"}


@qris_router.delete("/{qris_id}")
def route_delete_qris(
    qris_id: int,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    delete_qris_account(db, qris_id)
    return {"success": True, "message": "Akun QRIS berhasil dihapus!"}
