"""Central API router registering all domain, webhook, and system routers under `/api`."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import verify_api_key
from app.modules.audit_logs.router import router as audit_logs_router
from app.modules.auth.router import auth_router, verify_admin_router
from app.modules.backup.router import router as backup_router
from app.modules.barcode_templates.router import router as barcode_templates_router
from app.modules.branches.router import router as branches_router
from app.modules.brands.router import router as brands_router
from app.modules.cashbon.router import router as cashbon_router
from app.modules.categories.router import router as categories_router
from app.modules.customers.router import router as customers_router
from app.modules.deposits.router import router as deposits_router
from app.modules.google_drive.router import google_drive_public_router, google_drive_router
from app.modules.license.router import router as license_router
from app.modules.license.service import verify_license_guard
from app.modules.menu_access.router import router as menu_access_router
from app.modules.nota_templates.router import router as nota_templates_router
from app.modules.offline_sync.router import router as offline_sync_router
from app.modules.printers.router import router as printers_router
from app.modules.products.router import router as products_router
from app.modules.purchases.router import router as purchases_router
from app.modules.qris.router import qris_public_router, qris_router
from app.modules.reports.router import router as reports_router
from app.modules.sales.router import router as sales_router
from app.modules.settings.router import router as settings_router
from app.modules.stock_opnames.router import router as stock_opnames_router
from app.modules.suppliers.router import router as suppliers_router
from app.modules.telegram_bot.router import telegram_public_router, telegram_router
from app.modules.units.router import router as units_router
from app.modules.updates.router import router as updates_router
from app.modules.users.router import router as users_router
from app.modules.whatsapp_bot.router import whatsapp_public_router, whatsapp_router

api_router = APIRouter(prefix="/api")


@api_router.get("/system/status", tags=["System"])
def system_status(db: Session = Depends(get_db)):
    """Public database & server health endpoint."""
    try:
        db.execute(text("SELECT 1"))
        return {"success": True, "status": "online", "server": "online", "database": "online"}
    except Exception:
        return {"success": False, "status": "offline", "server": "online", "database": "offline"}


@api_router.get("/system/ping", tags=["System"])
def system_ping():
    """Lightweight connectivity ping for frontend login fallback."""
    return {"success": True, "status": "online"}


@api_router.get("/system/client-config", tags=["System"])
def system_client_config():
    """Public client bootstrap config (same API key already exposed via dist/config.js)."""
    return {
        "success": True,
        "apiKey": get_settings().API_SECRET_KEY or "",
    }


@api_router.get("/system/auth-check", tags=["System"], dependencies=[Depends(verify_api_key)])
def system_auth_check(_request: Request):
    """Verify x-api-key validity."""
    return {"success": True, "status": "authorized"}


# Public & License-Exempt Routers
api_router.include_router(auth_router)
api_router.include_router(license_router)
api_router.include_router(menu_access_router)
api_router.include_router(google_drive_public_router)
api_router.include_router(qris_public_router)
api_router.include_router(telegram_public_router)
api_router.include_router(whatsapp_public_router)

# License-Protected Business Routers (static subpaths MUST precede dynamic /{id} routes)
_lic_deps = [Depends(verify_license_guard)]
api_router.include_router(verify_admin_router, dependencies=_lic_deps)
api_router.include_router(printers_router, dependencies=_lic_deps)
api_router.include_router(reports_router, dependencies=_lic_deps)
api_router.include_router(sales_router, dependencies=_lic_deps)
api_router.include_router(branches_router, dependencies=_lic_deps)
api_router.include_router(users_router, dependencies=_lic_deps)
api_router.include_router(settings_router, dependencies=_lic_deps)
api_router.include_router(units_router, dependencies=_lic_deps)
api_router.include_router(categories_router, dependencies=_lic_deps)
api_router.include_router(brands_router, dependencies=_lic_deps)
api_router.include_router(customers_router, dependencies=_lic_deps)
api_router.include_router(suppliers_router, dependencies=_lic_deps)
api_router.include_router(products_router, dependencies=_lic_deps)
api_router.include_router(purchases_router, dependencies=_lic_deps)
api_router.include_router(stock_opnames_router, dependencies=_lic_deps)
api_router.include_router(cashbon_router, dependencies=_lic_deps)
api_router.include_router(deposits_router, dependencies=_lic_deps)
api_router.include_router(barcode_templates_router, dependencies=_lic_deps)
api_router.include_router(nota_templates_router, dependencies=_lic_deps)
api_router.include_router(qris_router, dependencies=_lic_deps)
api_router.include_router(backup_router, dependencies=_lic_deps)
api_router.include_router(google_drive_router, dependencies=_lic_deps)
api_router.include_router(updates_router, dependencies=_lic_deps)
api_router.include_router(telegram_router, dependencies=_lic_deps)
api_router.include_router(whatsapp_router, dependencies=_lic_deps)
api_router.include_router(offline_sync_router, dependencies=_lic_deps)
api_router.include_router(audit_logs_router, dependencies=_lic_deps)
