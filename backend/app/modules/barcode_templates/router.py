"""Barcode template & barcode system printer routes (`/api/barcode-templates`)."""

from typing import Any
from fastapi import APIRouter, Body, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, verify_api_key
from app.modules.barcode_templates.service import (
    create_or_upsert_template,
    delete_template,
    get_template_by_id,
    list_templates,
    set_default_template,
    update_template,
)
from app.modules.printers.service import get_system_printers, set_default_printer

router = APIRouter(prefix="/barcode-templates", tags=["Barcode Templates"], dependencies=[Depends(verify_api_key)])


class BarcodePrinterBody(BaseModel):
    printerName: str = ""


@router.get("/system/printers")
def route_barcode_printers(_: AuthenticatedPrincipal = Depends(get_current_user)):
    info = get_system_printers()
    return {
        "success": True,
        "platform": info["platform"],
        "printers": info["printers"],
        "printerDetails": info["printerDetails"],
        "defaultPrinter": info["defaultPrinter"],
    }


@router.post("/system/default-printer")
def route_barcode_default_printer(
    body: BarcodePrinterBody,
    _: AuthenticatedPrincipal = Depends(get_current_user),
):
    printer = set_default_printer(body.printerName)
    return {"success": True, "printer": printer, "message": f"Printer barcode default diatur ke {printer}"}


@router.get("")
def route_list_templates(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": list_templates(db)}


@router.get("/{template_id}")
def route_get_template(
    template_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {"success": True, "data": get_template_by_id(db, template_id)}


@router.post("")
def route_create_template(
    response: Response,
    payload: dict[str, Any] = Body(...),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    is_new, data = create_or_upsert_template(db, payload)
    response.status_code = status.HTTP_201_CREATED if is_new else status.HTTP_200_OK
    return {
        "success": True,
        "message": "Template barcode berhasil disimpan!" if is_new else "Template barcode berhasil diperbarui!",
        "data": data,
    }


@router.put("/{template_id}/default")
def route_set_default_template(
    template_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    data = set_default_template(db, template_id)
    return {"success": True, "message": "Template default berhasil diatur!", "data": data}


@router.put("/{template_id}")
def route_update_template(
    template_id: int,
    payload: dict[str, Any] = Body(...),
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    data = update_template(db, template_id, payload)
    return {"success": True, "message": "Template barcode berhasil diperbarui!", "data": data}


@router.delete("/{template_id}")
def route_delete_template(
    template_id: int,
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    delete_template(db, template_id)
    return {"success": True, "message": "Template barcode berhasil dihapus!"}
