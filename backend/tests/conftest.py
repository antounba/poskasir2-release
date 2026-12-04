"""Pytest fixtures: SQLite in-memory database or live PostgreSQL via TEST_DATABASE_URL."""

import os
from pathlib import Path
import tempfile

import bcrypt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Configure test environment before importing app modules
_TEMP_DIR = Path(tempfile.mkdtemp(prefix="poskasir_v2_test_"))
os.environ["APP_ENV"] = "test"
os.environ["API_SECRET_KEY"] = "test-api-key-1234567890"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-pytest-only-123456"
os.environ["UPLOAD_DIR"] = str(_TEMP_DIR / "uploads")
os.environ["BACKUP_DIR"] = str(_TEMP_DIR / "backups")

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.core.database import Base, get_db  # noqa: E402
from app.core.security import hash_secret, rate_limiter  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.core_models import Branch, Customer, Setting, User  # noqa: E402

_PG_ENGINE = None


def _get_pg_engine():
    global _PG_ENGINE
    if _PG_ENGINE is None:
        pg_url = TEST_DATABASE_URL
        if pg_url.startswith("postgresql://") and "+psycopg" not in pg_url:
            pg_url = pg_url.replace("postgresql://", "postgresql+psycopg://", 1)
        _PG_ENGINE = create_engine(pg_url, pool_pre_ping=True)
        Base.metadata.create_all(bind=_PG_ENGINE)
    return _PG_ENGINE


def _seed_base_data(db, *, is_postgres: bool) -> None:
    b1 = Branch(id=1, code="PUSAT", name="Cabang Pusat", is_active=True, is_default=True)
    b2 = Branch(id=2, code="CAB2", name="Cabang Selatan", is_active=True, is_default=False)
    db.add_all([b1, b2])
    db.flush()

    admin_user = User(
        id=1,
        name="Owner Admin",
        username="admin",
        password=hash_secret("admin123"),
        role="admin",
        branch_id=1,
    )
    legacy_bcrypt_pw = bcrypt.hashpw(b"kasir123", bcrypt.gensalt(rounds=4)).decode("utf-8")
    kasir_user = User(
        id=2,
        name="Kasir Cabang 1",
        username="kasir1",
        password=legacy_bcrypt_pw,
        role="kasir",
        branch_id=1,
    )
    kasir_b2 = User(
        id=3,
        name="Kasir Cabang 2",
        username="kasir2",
        password=hash_secret("kasir234"),
        role="kasir",
        branch_id=2,
    )
    default_customer = Customer(
        id=1,
        kode_pelanggan="cust-001",
        nama="Cash / Umum",
        telepon="",
        alamat="",
        level_harga="level_1",
    )
    settings_row = Setting(
        id=1,
        branch_id=1,
        nama_toko="Toko V2 Test",
        fonnte_token="secret-fonnte-token-value",
        google_client_secret="secret-google-client-secret",
        google_token_encryption_key="secret-google-enc-key",
        google_drive_refresh_token="secret-refresh-token",
    )
    db.add_all([admin_user, kasir_user, kasir_b2, default_customer, settings_row])
    db.commit()

    if is_postgres:
        for tbl in ("branches", "users", "customers", "settings"):
            db.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {tbl}), 1), true)"
                )
            )
        db.commit()


@pytest.fixture()
def db_session():
    """Provide a clean isolated session (SQLite in-memory or PostgreSQL via TEST_DATABASE_URL)."""
    if TEST_DATABASE_URL:
        engine = _get_pg_engine()
        with engine.begin() as conn:
            table_names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
            if table_names:
                conn.execute(text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE"))
        TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
        db = TestingSession()
        _seed_base_data(db, is_postgres=True)
        try:
            yield db
        finally:
            db.close()
        return

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    db = TestingSession()
    _seed_base_data(db, is_postgres=False)

    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _dispose_pg_engine_at_exit():
    yield
    if _PG_ENGINE is not None:
        _PG_ENGINE.dispose()


@pytest.fixture()
def client(db_session):
    """FastAPI TestClient bound to the isolated test DB."""
    rate_limiter.clear()
    app = create_app()

    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c


def auth_headers(token: str, branch_id: int | None = None) -> dict[str, str]:
    headers = {
        "x-api-key": "test-api-key-1234567890",
        "Authorization": f"Bearer {token}",
    }
    if branch_id is not None:
        headers["x-branch-id"] = str(branch_id)
    return headers


def login_token(client: TestClient, username: str, password: str) -> str:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["data"]["token"]
