"""Tests for authentication, Argon2/bcrypt migration, Quick PIN, RBAC, rate limit, and security."""

from datetime import datetime, timedelta, timezone
import jwt

from app.core.config import get_settings
from app.core.security import is_argon2_hash, is_bcrypt_hash
from app.models.core_models import User
from tests.conftest import auth_headers, login_token


def test_login_argon2_and_legacy_bcrypt_auto_rehash(client, db_session):
    # Verify kasir1 initially holds a bcrypt hash
    kasir_before = db_session.get(User, 2)
    assert is_bcrypt_hash(kasir_before.password)

    res = client.post("/api/auth/login", json={"username": "kasir1", "password": "kasir123"})
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["username"] == "kasir1"
    assert body["data"]["branch_id"] == 1
    assert body["data"]["token"]
    assert body["data"]["token_expires_at"] > 0

    # Password hash must have been auto-upgraded to Argon2id
    db_session.refresh(kasir_before)
    assert is_argon2_hash(kasir_before.password)


def test_quick_pin_flow(client):
    # Login PIN before registration returns PIN_NOT_SET 400
    res_unset = client.post("/api/auth/login-pin", json={"username": "admin", "pin": "123456"})
    assert res_unset.status_code == 400
    assert res_unset.json()["code"] == "PIN_NOT_SET"

    # Register 6-digit PIN
    res_set = client.post("/api/auth/set-pin", json={"username": "admin", "password": "admin123", "pin": "654321"})
    assert res_set.status_code == 200

    # Check pin-status
    res_status = client.post("/api/auth/pin-status", json={"usernames": ["admin", "kasir1", "missing"]})
    assert res_status.status_code == 200
    statuses = {u["username"]: u for u in res_status.json()["data"]}
    assert statuses["admin"]["has_pin"] is True
    assert statuses["kasir1"]["has_pin"] is False
    assert "missing" not in statuses

    # Login via Quick PIN
    res_login_pin = client.post("/api/auth/login-pin", json={"username": "admin", "pin": "654321"})
    assert res_login_pin.status_code == 200
    assert res_login_pin.json()["data"]["has_pin"] is True


def test_jwt_session_codes_and_api_key(client):
    # Missing API key on protected route -> 401
    res_no_key = client.get("/api/users")
    assert res_no_key.status_code == 401

    # Missing Bearer token -> SESSION_REQUIRED
    res_no_jwt = client.get("/api/users", headers={"x-api-key": "test-api-key-1234567890"})
    assert res_no_jwt.status_code == 401
    assert res_no_jwt.json()["code"] == "SESSION_REQUIRED"

    # Expired token -> SESSION_EXPIRED
    expired_token = jwt.encode(
        {
            "id": 1,
            "username": "admin",
            "role": "admin",
            "branch_id": 1,
            "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
        },
        get_settings().JWT_SECRET,
        algorithm="HS256",
    )
    res_exp = client.get("/api/users", headers=auth_headers(expired_token))
    assert res_exp.status_code == 401
    assert res_exp.json()["code"] == "SESSION_EXPIRED"


def test_rbac_and_settings_secret_masking(client):
    kasir_tok = login_token(client, "kasir1", "kasir123")
    admin_tok = login_token(client, "admin", "admin123")

    # Kasir cannot create users or update settings
    res_create = client.post(
        "/api/users",
        headers=auth_headers(kasir_tok),
        json={"username": "hacker", "name": "H", "password": "123", "role": "admin"},
    )
    assert res_create.status_code == 403

    # Settings must NEVER leak secrets
    res_settings = client.get("/api/settings", headers=auth_headers(admin_tok))
    assert res_settings.status_code == 200
    data = res_settings.json()["data"]
    assert "google_client_secret" not in data
    assert "google_token_encryption_key" not in data
    assert "google_drive_refresh_token" not in data
    assert "fonnte_token" not in data
    assert data["has_fonnte_token"] is True
    assert data["has_google_client_secret"] is True

    # Public settings endpoint works with API key only (no JWT) and exposes only safe branding fields
    res_public = client.get("/api/settings/public", headers={"x-api-key": "test-api-key-1234567890"})
    assert res_public.status_code == 200
    pub_data = res_public.json()["data"]
    assert pub_data["nama_toko"]
    assert "logo_toko" in pub_data
    assert set(pub_data.keys()) == {"nama_toko", "logo_toko"}

    # Invalid file upload MIME rejected
    res_upload = client.post(
        "/api/products/upload-image",
        headers=auth_headers(admin_tok),
        files={"image": ("shell.php", b"<?php echo 1; ?>", "application/x-php")},
    )
    assert res_upload.status_code == 400


def test_login_rate_limiter(client):
    for _ in range(10):
        res = client.post("/api/auth/login-pin", json={"username": "admin", "pin": "000000"})
        assert res.status_code in (400, 401)
    blocked = client.post("/api/auth/login-pin", json={"username": "admin", "pin": "000000"})
    assert blocked.status_code == 429
