"""Printer, cash drawer, and WhatsApp receipt routes under `/api/sales/*`."""

from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, verify_api_key
from app.modules.printers.service import (
    build_cash_drawer_hex,
    build_thermal_receipt_bytes,
    get_system_printers,
    resolve_target_printer,
    send_raw_bytes_windows,
    send_whatsapp_fonnte,
    set_default_printer,
)

router = APIRouter(prefix="/sales", tags=["Printers & WhatsApp"], dependencies=[Depends(verify_api_key)])


class DefaultPrinterRequest(BaseModel):
    printerName: str = ""


class CashDrawerRequest(BaseModel):
    printerName: str | None = None
    commandHex: str | None = None
    settings: dict[str, Any] | None = None
    commandMode: str | None = None
    pulsePin: int | None = None
    pulseOnMs: int | None = None
    pulseOffMs: int | None = None
    customHex: str | None = None


class ThermalPrintRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    printerName: str | None = None
    mode: str | None = "thermal"
    transactionData: dict[str, Any] = {}
    template: dict[str, Any] | None = None
    openDrawer: bool = False
    drawerSettings: dict[str, Any] | None = None
    logoBase64: str | None = ""
    qrPngBase64: str | None = ""
    barcodePngBase64: str | None = ""
    receiptRasterHex: str | None = ""
    logoRasterHex: str | None = ""
    qrRasterHex: str | None = ""
    barcodeRasterHex: str | None = ""


class SendWhatsAppRequest(BaseModel):
    targetPhone: str = ""
    message: str = ""
    fonnteToken: str | None = None
    token: str | None = None


@router.get("/printers")
def route_get_printers(_: AuthenticatedPrincipal = Depends(get_current_user)):
    info = get_system_printers()
    return {"success": True, **info}


@router.post("/default-printer")
def route_set_default_printer(
    body: DefaultPrinterRequest,
    _: AuthenticatedPrincipal = Depends(get_current_user),
):
    printer = set_default_printer(body.printerName)
    return {"success": True, "printer": printer, "message": f"Printer default diatur ke {printer}"}


@router.post("/cash-drawer")
def route_open_cash_drawer(
    body: CashDrawerRequest,
    _: AuthenticatedPrincipal = Depends(get_current_user),
):
    target = resolve_target_printer(body.printerName)
    if not target:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Printer thermal belum tersedia di host."})
    cmd_hex = build_cash_drawer_hex(body.model_dump(exclude_none=True))
    send_raw_bytes_windows(target, bytes.fromhex(cmd_hex), doc_name="POS RJ11 Cash Drawer Kick")
    return {"success": True, "printer": target, "message": "Perintah buka laci kasir terkirim."}


@router.post("/print-thermal")
def route_print_thermal(
    body: ThermalPrintRequest,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    target = resolve_target_printer(body.printerName)
    if not target:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Printer thermal belum tersedia di host."})

    tx = body.transactionData or {}
    raw = build_thermal_receipt_bytes(
        db,
        mode=body.mode or "thermal",
        transaction_data=tx,
        template=body.template,
        open_drawer=bool(body.openDrawer),
        drawer_settings=body.drawerSettings,
        receipt_raster_hex=body.receiptRasterHex or "",
        logo_raster_hex=body.logoRasterHex or "",
        qr_raster_hex=body.qrRasterHex or "",
        barcode_raster_hex=body.barcodeRasterHex or "",
    )
    doc_title = f"Struk POS {tx.get('no_faktur') or ''}".strip()
    send_raw_bytes_windows(target, raw, doc_name=doc_title)
    return {
        "success": True,
        "printer": target,
        "transport": "direct_thermal",
        "drawerOpened": bool(body.openDrawer),
        "message": f"Struk thermal berhasil dikirim ke printer '{target}'.",
    }


@router.post("/send-whatsapp")
async def route_send_whatsapp(
    body: SendWhatsAppRequest,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    fonnte = await send_whatsapp_fonnte(
        db,
        target_phone=body.targetPhone,
        message=body.message,
        token_override=body.fonnteToken or body.token,
    )
    return {"success": True, "message": "Pesan WhatsApp berhasil dikirim!", "fonnte": fonnte}
