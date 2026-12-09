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


def test_update_config_auto_heals_v1_and_semver_compare(client, db_session):
    from fastapi import HTTPException
    from app.models.integration_models import AppUpdateConfig
    from app.modules.updates.router import _is_newer_version, _validate_update_url

    # Simulasikan sisa tabel app_update_config hasil restore DB V1 + path Windows
    cfg = db_session.get(AppUpdateConfig, 1)
    if cfg is None:
        cfg = AppUpdateConfig(id=1)
        db_session.add(cfg)
    cfg.github_repo = "antounba/poskasir-release"
    cfg.manifest_url = "https://raw.githubusercontent.com/antounba/poskasir-release/main/manifest.json"
    cfg.frontend_dist_path = r"D:\laragon\www\poskasir\pos-app\dist"
    db_session.commit()

    admin_tok = login_token(client, "admin", "admin123")
    ver_res = client.get("/api/system/version?check=0", headers=auth_headers(admin_tok))
    assert ver_res.status_code == 200
    body = ver_res.json()
    assert body["config"]["github_repo"] == "antounba/poskasir2-release"
    assert "poskasir2-release" in body["config"]["manifest_url"]
    assert r"\poskasir\pos-app" not in (body["config"]["frontend_dist_path"] or "")

    assert _is_newer_version("2.7", "2.8.1-v2") is False
    assert _is_newer_version("2.8.1-v2", "2.8.1-v2") is False
    assert _is_newer_version("2.8.2-v2", "2.8.1-v2") is True
    assert _is_newer_version("2.10.0-v2", "2.8.1-v2") is True

    # Pastikan _validate_update_url tetap menolak non-HTTPS dan host selain GitHub
    for bad_url in ("http://github.com/a/b.zip", "https://evil.example.com/update.zip"):
        try:
            _validate_update_url(bad_url)
            raise AssertionError("Seharusnya menolak URL non-GitHub/non-HTTPS")
        except HTTPException as exc:
            assert exc.status_code == 400


def test_apply_zip_bytes_security_and_preservation(tmp_path):
    import hashlib
    import io
    import zipfile
    from fastapi import HTTPException
    from app.modules.updates.router import _apply_zip_bytes

    app_root = tmp_path / "app"
    backend_dir = app_root / "backend"
    dist_dir = app_root / "pos-app" / "dist"
    (backend_dir / "uploads").mkdir(parents=True)
    dist_dir.mkdir(parents=True)

    (backend_dir / ".env").write_text("JWT_SECRET=keep-me", encoding="utf-8")
    (backend_dir / "uploads" / "logo.png").write_bytes(b"png-bytes")
    (dist_dir / "config.js").write_text("window.__POS_CONFIG__ = { API_URL: 'https://kasir.test/api' };", encoding="utf-8")
    (dist_dir / ".user.ini").write_text("open_basedir=/www", encoding="utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("backend/app/hello.py", "HELLO = 'v2.8.1'\n")
        zf.writestr("backend/.env", "JWT_SECRET=hacked")
        zf.writestr("pos-app/dist/index.html", "<html>new</html>")
        zf.writestr("pos-app/dist/config.js", "window.__POS_CONFIG__ = {};")
    zip_bytes = buf.getvalue()
    good_sha = hashlib.sha256(zip_bytes).hexdigest()

    # Checksum salah harus ditolak
    try:
        _apply_zip_bytes(zip_bytes, app_root, dist_dir, expected_sha256="0" * 64)
        raise AssertionError("Checksum salah harus ditolak")
    except HTTPException as exc:
        assert exc.status_code == 400

    # Checksum benar menerapkan update tanpa menimpa file sensitif lokal
    res = _apply_zip_bytes(zip_bytes, app_root, dist_dir, expected_sha256=good_sha)
    assert res["files_updated"] >= 2
    assert (backend_dir / "app" / "hello.py").read_text(encoding="utf-8") == "HELLO = 'v2.8.1'\n"
    assert (dist_dir / "index.html").read_text(encoding="utf-8") == "<html>new</html>"
    assert (backend_dir / ".env").read_text(encoding="utf-8") == "JWT_SECRET=keep-me"
    assert (backend_dir / "uploads" / "logo.png").read_bytes() == b"png-bytes"
    assert "https://kasir.test/api" in (dist_dir / "config.js").read_text(encoding="utf-8")
    assert (dist_dir / ".user.ini").read_text(encoding="utf-8") == "open_basedir=/www"

    # Arsip dengan Zip Slip harus ditolak
    evil_buf = io.BytesIO()
    with zipfile.ZipFile(evil_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../../evil.txt", "pwn")
    try:
        _apply_zip_bytes(evil_buf.getvalue(), app_root, dist_dir)
        raise AssertionError("Path traversal harus ditolak")
    except HTTPException as exc:
        assert exc.status_code == 400


def test_app_version_ignores_env_override():
    from app.core.config import Settings

    assert Settings(APP_VERSION="2.8.0-v2").APP_VERSION == "2.8.15-v2"


def test_sale_date_only_uses_current_wib_clock_not_0700():
    from datetime import datetime, timedelta, timezone
    from app.modules.sales.service import _parse_datetime

    wib = timezone(timedelta(hours=7))

    # Explicit ISO dengan offset +07:00 dikonversi tepat ke UTC
    dt_iso = _parse_datetime("2026-12-05T14:35:20+07:00")
    assert dt_iso == datetime(2026, 12, 5, 7, 35, 20, tzinfo=timezone.utc)

    # Naive datetime dianggap WIB (+07:00), bukan UTC mentah
    dt_naive = _parse_datetime("2026-12-05 14:35:20")
    assert dt_naive == datetime(2026, 12, 5, 7, 35, 20, tzinfo=timezone.utc)

    # Date-only saat edit dengan tanggal lokal WIB sama harus mempertahankan jam asli transaksi
    original = datetime(2026, 12, 5, 8, 12, 45, tzinfo=timezone.utc)  # 15:12:45 WIB
    dt_edit_same = _parse_datetime("2026-12-05", fallback_existing=original)
    assert dt_edit_same == original

    # Date-only transaksi baru menggunakan jam WIB aktual (bukan 00:00:00 UTC = 07:00 WIB)
    now_wib = datetime.now(wib)
    dt_new = _parse_datetime("2026-12-05")
    dt_new_wib = dt_new.astimezone(wib)
    assert dt_new_wib.date().isoformat() == "2026-12-05"
    assert abs((dt_new_wib.hour * 60 + dt_new_wib.minute) - (now_wib.hour * 60 + now_wib.minute)) <= 1


def test_client_config_bootstrap_and_capacitor_cors(client):
    res_json = client.get("/api/system/client-config", headers={"Origin": "http://localhost"})
    assert res_json.status_code == 200
    assert res_json.json()["success"] is True
    assert res_json.json()["apiKey"] == "test-api-key-1234567890"
    assert res_json.headers.get("access-control-allow-origin") in ("*", "http://localhost")

    res_js = client.get("/config.js")
    assert res_js.status_code == 200
    assert "test-api-key-1234567890" in res_js.text


def test_gdrive_backup_with_undecryptable_v1_token(client, db_session):
    from sqlalchemy import select
    from app.models.core_models import Setting

    row = db_session.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    assert row is not None
    row.google_client_id = "cid"
    row.google_client_secret = "sec"
    row.google_redirect_uri = "https://kasir.test/api/system/google-drive/callback"
    row.google_drive_refresh_token = "v1-legacy:deadbeef:cafebabe"
    db_session.commit()

    admin_tok = login_token(client, "admin", "admin123")
    res = client.post("/api/system/google-drive/backup", headers=auth_headers(admin_tok))
    assert res.status_code == 400
    assert "Hubungkan akun lain" in res.json()["message"]

    db_session.refresh(row)
    assert row.google_drive_refresh_token is None


def test_telegram_and_ai_assistant_v1_menu_parity(client, db_session):
    import asyncio
    from app.integrations.bot_assistant import DEFAULT_BOT_MENUS, resolve_bot_reply
    from app.modules.telegram_bot.router import build_reply_keyboard

    admin_tok = login_token(client, "admin", "admin123")
    admin_h = auth_headers(admin_tok)

    # Default menus returned when empty + webhook_url persists across saves
    tg_get = client.get("/api/telegram/settings", headers=admin_h).json()["data"]
    assert len(tg_get["menus"]) == len(DEFAULT_BOT_MENUS)
    assert tg_get["menus"][0]["command"] == "omzet"

    wh_save = client.put(
        "/api/telegram/settings",
        headers=admin_h,
        json={"enabled": True, "allowed_chat_ids": "1001", "webhook_url": "https://pos.arscomcopy.com/api/telegram/webhook"},
    )
    assert wh_save.status_code == 200
    assert wh_save.json()["data"]["webhook_url"] == "https://pos.arscomcopy.com/api/telegram/webhook"
    assert client.get("/api/telegram/settings", headers=admin_h).json()["data"]["webhook_url"] == "https://pos.arscomcopy.com/api/telegram/webhook"

    # Reply keyboard builds 2-column persistent buttons
    kb = build_reply_keyboard(tg_get["menus"])
    assert kb["resize_keyboard"] is True
    assert kb["is_persistent"] is True
    assert kb["keyboard"][0][0]["text"] == "📊 Omzet Hari Ini"

    # Add a product for interactive product search test
    client.post(
        "/api/products/item-mahir",
        headers=admin_h,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Kertas HVS A4 Sidu", "jenis": "ATK", "merek": "Sidu"},
            "satuanList": [{"nama_satuan": "Rim", "konversi": 1, "barcode": "899111222", "harga_pokok": 45000, "is_default_unit": 1}],
            "skemaHarga": {"tipeHarga": "Berdasarkan Satuan", "hargaJualList": [{"unit_name": "Rim", "harga_jual": 55000}]},
        },
    )

    chat_modes: dict[str, str] = {}

    async def _run():
        # Ketik "menu" harus mengembalikan daftar menu V1 lengkap (bukan ringkasan omzet)
        menu_reply = await resolve_bot_reply(
            db_session,
            text="menu",
            sender_key="tg-1001",
            menus=DEFAULT_BOT_MENUS,
            gemini_api_key="dummy-key",
            chat_mode_map=chat_modes,
            style="html",
            id_label="Chat ID Anda",
            id_value="1001",
        )
        assert "Asisten POS Kasir (Read-Only)" in menu_reply
        assert "Daftar Menu &amp; Perintah:" in menu_reply
        assert "📊 Omzet Hari Ini" in menu_reply
        assert "⚠️ Stok Menipis" in menu_reply
        assert "💳 Daftar Cashbon" in menu_reply
        assert "🔍 Cari Barang" in menu_reply
        assert "🧾 Cari Faktur" in menu_reply
        assert "AI Gemini Aktif" in menu_reply

        # Klik tombol Cari Barang -> masuk mode product -> ketik nama barang
        prompt_prod = await resolve_bot_reply(
            db_session,
            text="🔍 Cari Barang",
            sender_key="tg-1001",
            menus=DEFAULT_BOT_MENUS,
            gemini_api_key=None,
            chat_mode_map=chat_modes,
            style="html",
        )
        assert "Mode Cari Barang" in prompt_prod or "Silakan ketik" in prompt_prod
        assert chat_modes.get("tg-1001") == "product"

        search_reply = await resolve_bot_reply(
            db_session,
            text="kertas a4",
            sender_key="tg-1001",
            menus=DEFAULT_BOT_MENUS,
            gemini_api_key=None,
            chat_mode_map=chat_modes,
            style="html",
        )
        assert "Kertas HVS A4 Sidu" in search_reply
        assert "Rp 55.000" in search_reply

        # Tombol Omzet Hari Ini
        omzet_reply = await resolve_bot_reply(
            db_session,
            text="📊 Omzet Hari Ini",
            sender_key="tg-1001",
            menus=DEFAULT_BOT_MENUS,
            gemini_api_key=None,
            chat_mode_map=chat_modes,
            style="html",
        )
        assert "Ringkasan Penjualan Hari Ini" in omzet_reply

        # /cekai tanpa key
        cekai_reply = await resolve_bot_reply(
            db_session,
            text="/cekai",
            sender_key="tg-1001",
            menus=DEFAULT_BOT_MENUS,
            gemini_api_key=None,
            chat_mode_map=chat_modes,
            style="html",
        )
        assert "Gemini API Key belum diisi" in cekai_reply

        # WhatsApp numeric menu pick "1" -> Omzet Hari Ini format WA (*tebal*)
        wa_reply = await resolve_bot_reply(
            db_session,
            text="1",
            sender_key="wa-628123",
            menus=DEFAULT_BOT_MENUS,
            gemini_api_key=None,
            chat_mode_map={},
            style="wa",
            allow_numeric_pick=True,
        )
        assert "*Ringkasan Penjualan Hari Ini*" in wa_reply

    asyncio.run(_run())


