"""Tests for menu access, barcode/nota templates, QRIS (SSE/DANA/tarik), license, backup/reset, GDrive, updates, and bots."""

import base64
from datetime import datetime, timedelta, timezone
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.core.config import get_settings
from app.modules.license.service import get_machine_id, verify_offline_license_token
from tests.conftest import auth_headers, login_token


def test_menu_access_barcode_and_nota_templates(client):
    admin_tok = login_token(client, "admin", "admin123")
    kasir_tok = login_token(client, "kasir1", "kasir123")
    admin_h = auth_headers(admin_tok)
    kasir_h = auth_headers(kasir_tok)

    # Menu access: 17 default keys, kasir cannot modify
    ma_get = client.get("/api/system/menu-access", headers=kasir_h)
    assert ma_get.status_code == 200
    keys = ma_get.json()["data"]
    assert len(keys) == 17
    assert keys["pos"]["requireAdminPassword"] is False
    assert keys["setting"]["requireAdminPassword"] is True
    assert client.post("/api/system/menu-access", headers=kasir_h, json={"data": keys}).status_code == 403

    keys["laporan"]["requireAdminPassword"] = False
    assert client.post("/api/system/menu-access", headers=admin_h, json={"data": keys}).status_code == 200
    assert client.get("/api/system/menu-access", headers=kasir_h).json()["data"]["laporan"]["requireAdminPassword"] is False

    # Barcode templates: auto-seeds 3 presets, accepts snake_case, returns camelCase 53 fields
    bt_list = client.get("/api/barcode-templates", headers=admin_h)
    assert bt_list.status_code == 200
    assert len(bt_list.json()["data"]) == 3

    bt_create = client.post(
        "/api/barcode-templates",
        headers=admin_h,
        json={"name": "Custom Rak 4x2", "label_type": "rak", "width_mm": 60, "height_mm": 30, "columns_count": 2},
    )
    assert bt_create.status_code == 201
    created = bt_create.json()["data"]
    assert created["labelType"] == "rak"
    assert created["columns"] == 2
    assert created["widthMm"] == 60.0

    # Upsert same name case-insensitively returns 200
    bt_upsert = client.post(
        "/api/barcode-templates",
        headers=admin_h,
        json={"name": "custom rak 4x2", "widthMm": 65},
    )
    assert bt_upsert.status_code == 200
    assert bt_upsert.json()["data"]["widthMm"] == 65.0

    # Nota template batch save syncs paper_size on settings
    nt_save = client.post(
        "/api/nota-template",
        headers=admin_h,
        json={
            "thermal": {"paperWidth": "80", "paperSize": "80mm", "showLogo": True},
            "office": {"paperSize": "A5", "showStamp": False},
        },
    )
    assert nt_save.status_code == 200
    nt_get = client.get("/api/nota-template", headers=admin_h).json()
    assert nt_get["templates"]["thermal"]["paperWidth"] == "80"
    assert nt_get["data"]["office"]["paperSize"] == "A5"
    assert client.get("/api/settings", headers=admin_h).json()["data"]["paper_size"] == "80mm"


def test_qris_accounts_webhooks_dana_notify_and_tarik(client):
    admin_tok = login_token(client, "admin", "admin123")
    kasir_tok = login_token(client, "kasir1", "kasir123")
    admin_h = auth_headers(admin_tok)
    kasir_h = auth_headers(kasir_tok)

    # Create QRIS account via JSON + reject invalid upload MIME
    bad_up = client.post(
        "/api/qris",
        headers=admin_h,
        data={"nama": "Bad QRIS"},
        files={"qris_image": ("evil.exe", b"MZ", "application/x-msdownload")},
    )
    assert bad_up.status_code == 400

    ok_qris = client.post(
        "/api/qris",
        headers=admin_h,
        json={"nama": "DANA Kasir", "provider": "DANA", "qris_payload": "000201010211", "is_default": True},
    )
    assert ok_qris.status_code == 201
    qris_id = ok_qris.json()["data"]["id"]

    # Incoming webhook rejects invalid token, accepts valid token
    assert client.post("/api/qris/incoming-notif", json={"token": "wrong", "amount": 5000}).status_code == 401
    notif_settings = client.get("/api/qris/notif-settings", headers=admin_h).json()["data"]
    wh_ok = client.post("/api/qris/incoming-notif", json={"token": notif_settings["webhook_token"], "amount": 15000})
    assert wh_ok.status_code == 200

    # DANA SNAP BI webhook auto-completes Pending sale AND deducts stock
    client.post(
        "/api/products/item-mahir",
        headers=admin_h,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Map Plastik", "kode_item": "BRG000910"},
            "satuanList": [{"nama_satuan": "Pcs", "konversi": 1, "barcode": "8999101", "harga_pokok": 2000, "is_default_unit": 1}],
            "skemaHarga": {"tipeHarga": "Berdasarkan Satuan", "hargaJualList": [{"unit_name": "Pcs", "harga_jual": 5000}]},
        },
    )
    prod_id = client.get("/api/products", headers=admin_h).json()["data"][0]["id"]
    client.post("/api/stock-opnames/adjust", headers=admin_h, json={"product_id": prod_id, "qty": 10, "tipe_penyesuaian": "MASUK"})
    sale_res = client.post(
        "/api/sales",
        headers=kasir_h,
        json={
            "subtotal": 15000,
            "total_bayar": 15000,
            "jumlah_uang": 0,
            "metode_pembayaran": "QRIS",
            "status_pembayaran": "Pending",
            "items": [{"product_id": prod_id, "qty": 3, "satuan": "Pcs", "harga_satuan": 5000, "subtotal": 15000}],
        },
    ).json()
    no_faktur = sale_res["no_faktur"]

    dana_res = client.post(
        "/v1.0/debit/notify",
        json={
            "originalReferenceNo": "DANA-REF-001",
            "originalPartnerReferenceNo": no_faktur,
            "latestTransactionStatus": "00",
            "transactionStatusDesc": "Success",
            "amount": {"value": "15000.00", "currency": "IDR"},
        },
    )
    assert dana_res.status_code == 200
    assert dana_res.json()["responseCode"] == "2005600"
    assert client.get(f"/api/sales/{sale_res['saleId']}", headers=admin_h).json()["data"]["status_pembayaran"] == "Lunas"
    assert client.get("/api/products", headers=admin_h).json()["data"][0]["stok"] == 7

    # Tarik QRIS + Combined Transactions
    trk = client.post(
        "/api/qris/tarik",
        headers=kasir_h,
        json={"nominal": 100000, "biaya_admin": 2500, "qris_account_id": qris_id, "nama_pelanggan": "Budi"},
    )
    assert trk.status_code == 201
    assert trk.json()["data"]["total_terima"] == 102500.0
    assert trk.json()["data"]["kasir_nama"] == "Kasir Cabang 1"

    tx_comb = client.get("/api/qris/transactions", headers=kasir_h)
    assert tx_comb.status_code == 200
    rekap = tx_comb.json()["rekap"]
    assert rekap["tarik_count"] == 1
    assert rekap["pos_count"] == 1
    assert rekap["total_count"] == 2


def test_license_ed25519_verification_and_guard(client):
    admin_tok = login_token(client, "admin", "admin123")
    admin_h = auth_headers(admin_tok)

    st = client.get("/api/license/status", headers={"x-api-key": "test-api-key-1234567890"})
    assert st.status_code == 200
    assert st.json()["data"]["status"] == "trial"

    # Build a valid Ed25519 keypair to verify verify_offline_license_token logic
    priv = Ed25519PrivateKey.generate()
    pub_pem = priv.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode("utf-8")
    machine_id = get_machine_id()
    payload = {
        "v": 1,
        "machine_id": machine_id,
        "store_name": "Toko Resmi",
        "plan": "yearly",
        "mode": "hybrid",
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=365)).date().isoformat(),
    }
    b64_payload = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii").rstrip("=")
    sig = base64.urlsafe_b64encode(priv.sign(b64_payload.encode("utf-8"))).decode("ascii").rstrip("=")
    token = f"POSLIC.{b64_payload}.{sig}"

    verified = verify_offline_license_token(token, machine_id=machine_id, public_key_pem=pub_pem)
    assert verified["payload"]["store_name"] == "Toko Resmi"

    # Tampered signature fails on API endpoint
    bad_act = client.post("/api/license/activate", headers=admin_h, json={"license_key": token})
    assert bad_act.status_code == 400

    # Verify fail-closed 402 LICENSE_REQUIRED when LICENSE_ENFORCE=true and trial expired
    import os
    from app.models.integration_models import AppLicense

    db_session = next(client.app.dependency_overrides[__import__("app.core.database", fromlist=["get_db"]).get_db]())
    lic = db_session.query(AppLicense).first()
    lic.expires_at = (datetime.now(timezone.utc) - timedelta(days=2)).date()
    db_session.commit()

    os.environ["LICENSE_ENFORCE"] = "true"
    get_settings.cache_clear()
    try:
        blocked = client.get("/api/products", headers=admin_h)
        assert blocked.status_code == 402
        assert blocked.json()["code"] == "LICENSE_REQUIRED"
    finally:
        os.environ["LICENSE_ENFORCE"] = "false"
        get_settings.cache_clear()


def test_backup_restore_selective_reset_gdrive_updates_and_bots(client):
    admin_tok = login_token(client, "admin", "admin123")
    admin_h = auth_headers(admin_tok)

    # Create category + backup
    assert client.post("/api/categories", headers=admin_h, json={"nama_kategori": "Kertas", "keterangan": "A4"}).status_code == 200
    bk = client.get("/api/system/backup", headers=admin_h)
    assert bk.status_code == 200
    fname = bk.json()["fileName"]

    # Path traversal & invalid backup filename blocked on download
    assert client.get("/api/system/backups/download/..%2F..%2Fsecret.json", headers=admin_h).status_code in (400, 404)
    assert client.get("/api/system/backups/download/secret.json", headers=admin_h).status_code == 400
    assert client.get(f"/api/system/backups/download/{fname}", headers=admin_h).status_code == 200

    # Configure Telegram bot before reset (must survive selective reset!)
    tg_save = client.put(
        "/api/telegram/settings",
        headers=admin_h,
        json={"enabled": True, "allowed_chat_ids": "123456", "bot_token": "123:secret-bot-token", "gemini_api_key": "AIzaSecretTestKey"},
    )
    assert tg_save.status_code == 200
    tg_get = client.get("/api/telegram/settings", headers=admin_h).json()["data"]
    assert tg_get["has_bot_token"] is True
    assert "secret-bot-token" not in str(tg_get["bot_token_masked"])
    assert "AIzaSecretTestKey" not in str(tg_get["gemini_api_key_masked"])

    # Telegram webhook rejects missing/wrong secret
    assert client.post("/api/telegram/webhook", json={"message": {"chat": {"id": 123456}, "text": "omzet"}}).status_code == 401
    assert (
        client.post(
            "/api/telegram/webhook",
            headers={"x-telegram-bot-api-secret-token": tg_get["webhook_secret"]},
            json={"message": {"chat": {"id": 123456}, "text": "omzet"}},
        ).status_code
        == 200
    )

    # Selective reset requires RESET DATA
    assert client.post("/api/system/reset", headers=admin_h, json={"confirmationText": "SALAH"}).status_code == 400
    reset_res = client.post("/api/system/reset", headers=admin_h, json={"confirmationText": "RESET DATA"})
    assert reset_res.status_code == 200

    # Protected tables & cust-001 survive reset
    assert client.get("/api/telegram/settings", headers=admin_h).json()["data"]["has_bot_token"] is True
    assert client.get("/api/customers", headers=admin_h).json()["data"][0]["kode_pelanggan"] == "cust-001"

    # Update SSRF protection rejects non-GitHub URL
    bad_upd = client.put("/api/system/update-config", headers=admin_h, json={"manifest_url": "http://169.254.169.254/latest/meta-data"})
    assert bad_upd.status_code == 400

    # Google Drive status masks secrets
    client.put(
        "/api/system/google-drive/oauth-config",
        headers=admin_h,
        json={"clientId": "cid-123", "clientSecret": "very-secret-client", "redirectUri": "http://localhost:8000/api/system/google-drive/callback"},
    )
    gd_status = client.get("/api/system/google-drive/status", headers=admin_h).json()
    assert gd_status["configured"] is True
    assert gd_status["oauth"]["hasClientSecret"] is True
    assert "very-secret-client" not in json.dumps(gd_status)

    # WhatsApp webhook ready
    assert client.get("/api/whatsapp/webhook").status_code == 200
    assert get_settings().APP_ENV == "test"


def test_seed_initial_data_is_idempotent():
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    from app.models.core_models import Branch, Customer, Setting, User
    from scripts.seed_initial_data import seed_initial_data

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    LocalSession = sessionmaker(bind=eng)
    with LocalSession() as s:
        res1 = seed_initial_data(s, admin_password="custom-init-pass")
        assert res1["status"] == "SEEDED"
        assert res1["created"]["admin_user"] is True
        res2 = seed_initial_data(s, admin_password="different-pass")
        assert res2["status"] == "ALREADY_INITIALIZED"
        assert s.scalar(select(func.count(User.id))) == 1
        assert s.scalar(select(func.count(Branch.id))) == 1
        assert s.scalar(select(func.count(Customer.id))) == 1
        assert s.scalar(select(func.count(Setting.id))) == 1

