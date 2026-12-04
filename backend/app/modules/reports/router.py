"""Sales report routes (`/api/sales/report`)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import (
    AuthenticatedPrincipal,
    get_active_branch_id,
    require_admin,
    verify_api_key,
)
from app.modules.reports.service import build_sales_report

router = APIRouter(prefix="/sales", tags=["Reports"], dependencies=[Depends(verify_api_key)])


@router.get("/report")
def get_sales_report(
    startDate: str | None = Query(default=None),
    endDate: str | None = Query(default=None),
    period: str = Query(default="daily"),
    _: AuthenticatedPrincipal = Depends(require_admin),
    branch_id: int = Depends(get_active_branch_id),
    db: Session = Depends(get_db),
):
    return {
        "success": True,
        "data": build_sales_report(
            db,
            start_date=startDate,
            end_date=endDate,
            period=period,
            branch_id=branch_id,
        ),
    }
