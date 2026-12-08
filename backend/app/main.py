"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager
import json
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.orm import Session

from app.api.router import api_router
from app.core.config import get_settings
from app.core.database import engine, get_db
from app.core.logging import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.modules.qris.service import process_dana_notify


def _ensure_runtime_columns() -> None:
    """Idempotently ensure lightweight additive columns exist before serving traffic."""
    try:
        with engine.begin() as conn:
            inspector = sa_inspect(conn)
            tables = set(inspector.get_table_names())
            if "item_products" in tables:
                cols = {col["name"] for col in inspector.get_columns("item_products")}
                if "tipe_harga" not in cols:
                    conn.execute(text("ALTER TABLE item_products ADD COLUMN tipe_harga VARCHAR(40)"))
            if "telegram_bot_settings" in tables:
                tg_cols = {col["name"] for col in inspector.get_columns("telegram_bot_settings")}
                if "webhook_url" not in tg_cols:
                    conn.execute(text("ALTER TABLE telegram_bot_settings ADD COLUMN webhook_url VARCHAR(500)"))
            if "categories" in tables:
                cat_cols = {col["name"] for col in inspector.get_columns("categories")}
                if "warna" not in cat_cols:
                    conn.execute(text("ALTER TABLE categories ADD COLUMN warna VARCHAR(30)"))
            if "settings" in tables:
                set_cols = {col["name"] for col in inspector.get_columns("settings")}
                if "uppercase_nama_jasa" not in set_cols:
                    conn.execute(text("ALTER TABLE settings ADD COLUMN uppercase_nama_jasa BOOLEAN NOT NULL DEFAULT TRUE"))
                if "uppercase_nama_barang" not in set_cols:
                    conn.execute(text("ALTER TABLE settings ADD COLUMN uppercase_nama_barang BOOLEAN NOT NULL DEFAULT FALSE"))
    except Exception:
        # Never block startup if DB is managed externally or read-only during tests
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.validate_runtime_secrets()
    _ensure_runtime_columns()
    settings.upload_path.mkdir(parents=True, exist_ok=True)
    settings.backup_path.mkdir(parents=True, exist_ok=True)
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    configure_logging()

    app = FastAPI(
        title="POSKasir V2 API",
        version=settings.APP_VERSION,
        lifespan=lifespan,
    )

    app.add_middleware(RequestLoggingMiddleware)
    cors_regex = (
        r"^https?://(localhost|127\.0\.0\.1|[a-z0-9_-]+\.test|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?$"
        if settings.APP_ENV != "production"
        else None
    )
    effective_origins = list(settings.cors_origin_list)
    if "*" not in effective_origins:
        for native_origin in ("http://localhost", "https://localhost", "capacitor://localhost"):
            if native_origin not in effective_origins:
                effective_origins.append(native_origin)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=effective_origins,
        allow_origin_regex=cors_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "x-api-key", "x-branch-id"],
    )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        if isinstance(exc.detail, dict):
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"success": False, "message": str(exc.detail)},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError):
        errors = exc.errors()
        first_msg = errors[0].get("msg", "Input tidak valid") if errors else "Input tidak valid"
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"success": False, "message": first_msg},
        )

    @app.post("/v1.0/debit/notify", tags=["QRIS Webhooks"])
    async def dana_snap_root_notify(
        request: Request,
        x_signature: str | None = Header(default=None, alias="x-signature"),
        db: Session = Depends(get_db),
    ):
        """Standard DANA SNAP BI debit notification path outside /api prefix."""
        raw_body = await request.body()
        payload = json.loads(raw_body.decode("utf-8") or "{}")
        process_dana_notify(db, raw_body=raw_body, payload=payload, signature=x_signature)
        return {"responseCode": "2005600", "responseMessage": "Successful"}

    @app.get("/config.js", include_in_schema=False)
    async def runtime_client_config_js():
        """Serve runtime frontend/APK client bootstrap config (same as dist/config.js)."""
        payload = (
            "window.__POS_CONFIG__ = {\n"
            "  API_URL: '',\n"
            f"  API_KEY: {json.dumps(settings.API_SECRET_KEY or '')}\n"
            "};\n"
        )
        return Response(
            content=payload,
            media_type="application/javascript",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    app.include_router(api_router)
    settings.upload_path.mkdir(parents=True, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=str(settings.upload_path)), name="uploads")
    return app


app = create_app()
