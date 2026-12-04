"""Thermal and office receipt template persistence and paper_size sync."""

import json
from typing import Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.models.core_models import Setting
from app.models.integration_models import NotaTemplate

router = APIRouter(prefix="/nota-template", tags=["Nota Templates"], dependencies=[Depends(verify_api_key)])


class NotaTemplateSaveRequest(BaseModel):
    thermal: dict[str, Any] | None = None
    office: dict[str, Any] | None = None
    template_type: str | None = None
    paper_width: str | None = None
    paper_size: str | None = None
    settings: dict[str, Any] | None = None


def _upsert_nota_template(
    db: Session,
    *,
    template_type: str,
    paper_width: str,
    paper_size: str,
    settings_dict: dict[str, Any],
) -> None:
    row = db.scalar(select(NotaTemplate).where(NotaTemplate.template_type == template_type))
    if row is None:
        db.add(
            NotaTemplate(
                template_type=template_type,
                paper_width=paper_width,
                paper_size=paper_size,
                settings_json=settings_dict,
            )
        )
    else:
        row.paper_width = paper_width
        row.paper_size = paper_size
        row.settings_json = settings_dict


def _sync_store_paper_size(db: Session, paper_width: str) -> None:
    setting = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    if setting is not None:
        setting.paper_size = "80mm" if str(paper_width).strip() == "80" else "58mm"


@router.get("")
def get_nota_templates(
    _: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(NotaTemplate)).all()
    if not rows:
        return {"success": True, "templates": None, "data": None}

    templates: dict[str, Any] = {}
    for r in rows:
        raw_settings = r.settings_json
        if isinstance(raw_settings, str):
            try:
                raw_settings = json.loads(raw_settings)
            except json.JSONDecodeError:
                raw_settings = {}
        obj = dict(raw_settings or {}) if isinstance(raw_settings, dict) else {}
        obj["paperWidth"] = r.paper_width
        obj["paperSize"] = r.paper_size
        templates[r.template_type] = obj
    return {"success": True, "templates": templates, "data": templates}


@router.post("")
def save_nota_templates(
    body: NotaTemplateSaveRequest,
    _: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if body.thermal is not None or body.office is not None:
        if body.thermal is not None:
            pw = str(body.thermal.get("paperWidth") or "58")
            ps = str(body.thermal.get("paperSize") or "A4")
            _upsert_nota_template(db, template_type="thermal", paper_width=pw, paper_size=ps, settings_dict=body.thermal)
            _sync_store_paper_size(db, pw)
        if body.office is not None:
            pw = str(body.office.get("paperWidth") or "58")
            ps = str(body.office.get("paperSize") or "A4")
            _upsert_nota_template(db, template_type="office", paper_width=pw, paper_size=ps, settings_dict=body.office)
    else:
        t_type = (body.template_type or "thermal").strip()
        settings_dict = dict(body.settings or {})
        pw = str(body.paper_width or settings_dict.get("paperWidth") or "58")
        ps = str(body.paper_size or settings_dict.get("paperSize") or "A4")
        _upsert_nota_template(db, template_type=t_type, paper_width=pw, paper_size=ps, settings_dict=settings_dict)
        if t_type != "office":
            _sync_store_paper_size(db, pw)

    db.commit()
    return {"success": True, "message": "Template nota berhasil disimpan!"}
