"""API compatibility and business regression tests covering Express->FastAPI parity."""

from datetime import datetime, timezone

from tests.conftest import auth_headers, login_token


def test_public_health_and_error_envelopes(client):
    # Health / ping / auth-check
    st = client.get("/api/system/status")
    assert st.status_code == 200
    st_json = st.json()
    assert st_json["success"] is True
    assert st_json["server"] == "online"
    assert st_json["database"] == "online"

    pg = client.get("/api/system/ping")
    assert pg.status_code == 200
    assert pg.json()["success"] is True

    # auth-check: 401 without x-api-key, 200 with valid x-api-key
    ac_fail = client.get("/api/system/auth-check")
    assert ac_fail.status_code == 401
    assert ac_fail.json()["success"] is False
    assert ac_fail.json()["message"]

    ac_ok = client.get("/api/system/auth-check", headers={"x-api-key": "test-api-key-1234567890"})
    assert ac_ok.status_code == 200
    assert ac_ok.json()["success"] is True

    # /api/settings/public requires x-api-key and exposes strictly branding fields
    pub = client.get("/api/settings/public", headers={"x-api-key": "test-api-key-1234567890"})
    assert pub.status_code == 200
    assert set(pub.json()["data"].keys()) == {"nama_toko", "logo_toko"}

    # Standardized { success: false, message } error envelopes for 400, 401, 403, 404
    kasir_tok = login_token(client, "kasir1", "kasir123")
    admin_tok = login_token(client, "admin", "admin123")
    kasir_h = auth_headers(kasir_tok)
    admin_h = auth_headers(admin_tok)

    err_400 = client.post("/api/sales", headers=kasir_h, json={"customer_id": 999999})
    assert err_400.status_code == 400
    assert err_400.json()["success"] is False

    err_403 = client.post("/api/branches", headers=kasir_h, json={"code": "CAB3", "name": "Cabang 3"})
    assert err_403.status_code == 403
    assert err_403.json()["success"] is False

    err_404 = client.get("/api/sales/999999", headers=admin_h)
    assert err_404.status_code == 404
    assert err_404.json()["success"] is False


def test_barcode_sale_cancel_and_stock_restoration(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok, branch_id=1)

    # Create multi-unit product with barcode + stock=25
    create_prod = client.post(
        "/api/products/item-mahir",
        headers=headers,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Amplop Coklat", "kode_item": "BRG000555"},
            "satuanList": [
                {"nama_satuan": "PCS", "konversi": 1, "barcode": "899555001", "harga_pokok": 500, "is_default_unit": 1},
                {"nama_satuan": "BOX", "konversi": 10, "barcode": "899555010", "harga_pokok": 5000, "is_default_unit": 0},
            ],
            "skemaHarga": {
                "tipeHarga": "Berdasarkan Satuan",
                "hargaJualList": [
                    {"unit_name": "PCS", "harga_jual": 1000},
                    {"unit_name": "BOX", "harga_jual": 9500},
                ],
            },
        },
    )
    assert create_prod.status_code == 200

    products = client.get("/api/products", headers=headers).json()["data"]
    prod = next(p for p in products if p["kode_item"] == "BRG000555")
    prod_id = prod["id"]
    assert len(prod["item_units"]) == 2
    assert len(prod["item_prices"]) == 2
    assert any(u["barcode"] == "899555010" for u in prod["item_units"])

    adj = client.post(
        "/api/stock-opnames/adjust",
        headers=headers,
        json={"product_id": prod_id, "unit_name": "PCS", "qty": 25, "tipe_penyesuaian": "MASUK"},
    )
    assert adj.status_code == 200
    assert adj.json()["saldo_stok"] == 25

    # Sell 1 BOX (= 10 PCS) with numeric decimal pricing
    sale_res = client.post(
        "/api/sales",
        headers=headers,
        json={
            "subtotal": 9500.50,
            "diskon": 0.50,
            "total_bayar": 9500.00,
            "jumlah_uang": 10000.00,
            "kembalian": 500.00,
            "metode_pembayaran": "Tunai",
            "status_pembayaran": "Lunas",
            "items": [
                {"product_id": prod_id, "qty": 1, "satuan": "BOX", "harga_satuan": 9500.50, "subtotal": 9500.50}
            ],
        },
    )
    assert sale_res.status_code == 200
    sale_id = sale_res.json()["saleId"]
    assert sale_res.json()["no_faktur"].startswith("KSR-")

    # Verify stock deducted to 15 and single sale + detail contract match
    prod_after_sale = next(p for p in client.get("/api/products", headers=headers).json()["data"] if p["id"] == prod_id)
    assert prod_after_sale["stok"] == 15

    single_sale = client.get(f"/api/sales/{sale_id}", headers=headers)
    assert single_sale.status_code == 200
    assert float(single_sale.json()["data"]["total_bayar"]) == 9500.0

    sale_details = client.get(f"/api/sales/{sale_id}/details", headers=headers)
    assert sale_details.status_code == 200
    assert len(sale_details.json()["data"]) == 1
    assert sale_details.json()["data"][0]["satuan"] == "BOX"

    # Void/cancel sale -> stock must restore back to 25 and stock_cards must retain ledger history
    del_res = client.delete(f"/api/sales/{sale_id}", headers=headers)
    assert del_res.status_code == 200
    prod_after_void = next(p for p in client.get("/api/products", headers=headers).json()["data"] if p["id"] == prod_id)
    assert prod_after_void["stok"] == 25

    cards = client.get(f"/api/stock-opnames/cards/{prod_id}", headers=headers).json()["data"]
    assert len(cards) >= 3

    audits = client.get("/api/audit-logs?limit=20", headers=headers)
    assert audits.status_code == 200
    assert len(audits.json()["data"]) >= 1


def test_routes_filtering_reports_and_printers_precedence(client):
    admin_tok = login_token(client, "admin", "admin123")
    kasir_tok = login_token(client, "kasir1", "kasir123")
    admin_h = auth_headers(admin_tok, branch_id=1)
    kasir_h = auth_headers(kasir_tok)

    # Static /sales/* routes must NOT be hijacked by /{sale_id}
    assert client.get("/api/sales/next-invoice", headers=admin_h).status_code == 200
    assert client.get("/api/sales/pending", headers=admin_h).status_code == 200
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert client.get(f"/api/sales/report?startDate={today}&endDate={today}&period=daily", headers=admin_h).status_code == 200
    printers_res = client.get("/api/sales/printers", headers=admin_h)
    assert printers_res.status_code == 200
    assert "printers" in printers_res.json()

    # Sales filtering by date & status
    filtered = client.get(f"/api/sales?startDate={today}&endDate={today}&status=Lunas", headers=admin_h)
    assert filtered.status_code == 200
    assert isinstance(filtered.json()["data"], list)

    # Branch CRUD & Kasir visibility
    b_list_kasir = client.get("/api/branches", headers=kasir_h)
    assert b_list_kasir.status_code == 200
    assert len(b_list_kasir.json()["data"]) == 1

    b_create = client.post(
        "/api/branches",
        headers=admin_h,
        json={"code": "CAB_TIMUR", "name": "Cabang Timur", "address": "Jl. Timur 1", "phone": "08111"},
    )
    assert b_create.status_code == 200
    new_branch_id = b_create.json()["data"]["id"]
    assert new_branch_id > 2

    b_upd = client.put(f"/api/branches/{new_branch_id}", headers=admin_h, json={"name": "Cabang Timur Baru"})
    assert b_upd.status_code == 200
    assert b_upd.json()["data"]["name"] == "Cabang Timur Baru"

    assert client.delete(f"/api/branches/{new_branch_id}", headers=admin_h).status_code == 200
    assert client.delete("/api/branches/1", headers=admin_h).status_code == 400


def test_build_thermal_receipt_bytes_formats_full_escpos(db_session):
    from app.modules.printers.service import build_thermal_receipt_bytes

    raw = build_thermal_receipt_bytes(
        db_session,
        mode="thermal",
        transaction_data={
            "no_faktur": "KSR-26120001",
            "tanggal": "2026-12-04",
            "metode_pembayaran": "Tunai",
            "subtotal": 20000,
            "diskon": 2000,
            "total_bayar": 18000,
            "jumlah_uang": 20000,
            "kembalian": 2000,
            "user": {"name": "Kasir Uji"},
            "customer": {"nama": "Budi"},
            "items": [
                {"nama": "Kertas HVS A4", "qty": 2, "satuan": "Rim", "harga_satuan": 10000, "subtotal": 20000}
            ],
        },
        template={"paperWidth": "80"},
        open_drawer=True,
    )
    assert raw.startswith(b"\x1b\x70\x00")
    assert b"\x1b\x40\x1b\x74\x00" in raw
    assert b"TOKO V2 TEST" in raw
    assert b"\x1d\x21\x11" not in raw  # default storeNameFontSize=13 -> double height only
    assert b"\x1b\x45\x01\x1d\x21\x01" in raw  # store name & TOTAL double height bold
    assert b"KSR-26120001" in raw
    assert b"Kertas HVS A4" in raw
    assert b"2 Rim x 10.000" in raw
    assert b"Rp 20.000" in raw
    assert b"18.000" in raw
    assert b"*** TERIMA KASIH ***" in raw
    assert raw.endswith(b"\x1d\x56\x42\x00")


def test_build_thermal_receipt_bytes_wysiwyg_raster_and_large_title(db_session):
    from app.modules.printers.service import build_thermal_receipt_bytes

    raster_band = "1d76300001000200ff81"
    wysiwyg_raw = build_thermal_receipt_bytes(
        db_session,
        mode="thermal",
        transaction_data={"no_faktur": "KSR-999"},
        template={"feedLines": 2, "autoCut": True},
        open_drawer=False,
        receipt_raster_hex=raster_band,
    )
    assert wysiwyg_raw.startswith(b"\x1b\x40\x1b\x74\x00\x1b\x33\x00\x1b\x61\x01")
    assert bytes.fromhex(raster_band) in wysiwyg_raw
    assert b"\x1b\x32\x1b\x61\x00\n\n\x1d\x56\x42\x00" in wysiwyg_raw

    big_text_raw = build_thermal_receipt_bytes(
        db_session,
        mode="thermal",
        transaction_data={"no_faktur": "KSR-888", "total_bayar": 25000, "items": []},
        template={"paperWidth": "80", "storeNameFontSize": 16, "totalFontSize": 18, "autoCut": True},
    )
    assert b"\x1d\x21\x11" in big_text_raw

