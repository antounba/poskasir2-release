"""Tests for master data (customers, units, categories, brands, suppliers) and products."""

from tests.conftest import auth_headers, login_token


def test_master_lookups_and_default_customer_protection(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok)

    # Units, Categories, Brands, Suppliers
    assert client.post("/api/units", headers=headers, json={"nama_satuan": "Dus"}).status_code == 200
    assert client.post("/api/categories", headers=headers, json={"nama_kategori": "ATK", "keterangan": "Alat Tulis"}).status_code == 200
    assert client.post("/api/brands", headers=headers, json={"nama_merek": "Joyko"}).status_code == 200
    sup_res = client.post("/api/suppliers", headers=headers, json={"nama": "PT Sumber Jaya", "telepon": "08123"})
    assert sup_res.status_code == 200
    assert sup_res.json()["id"] > 0

    # Customer cust-001 protection & level_3 normalization
    cust_list = client.get("/api/customers", headers=headers).json()["data"]
    assert cust_list[0]["kode_pelanggan"] == "cust-001"
    assert client.delete(f"/api/customers/{cust_list[0]['id']}", headers=headers).status_code == 400

    c_new = client.post(
        "/api/customers",
        headers=headers,
        json={"nama": "Toko Budi", "level_harga": "level_3", "limit_cashbon": 500000},
    )
    assert c_new.status_code == 200
    custs = client.get("/api/customers", headers=headers).json()["data"]
    created = next(c for c in custs if c["id"] == c_new.json()["id"])
    assert created["level_harga"] == "level_2"


def test_item_mahir_datasheet_and_bulk_import(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok)

    # Next code
    nc = client.get("/api/products/next-code?tipe_item=Barang", headers=headers)
    assert nc.status_code == 200
    assert nc.json()["data"]["kode_item"] == "BRG000001"

    # Create Item Mahir multi-unit with level pricing
    mahir_payload = {
        "dataUmum": {
            "tipe_item": "Barang",
            "nama_item": "Pulpen Gel Hitam",
            "jenis": "ATK",
            "merek": "Joyko",
            "stok_minimal": 10,
        },
        "satuanList": [
            {"nama_satuan": "Pcs", "konversi": 1, "barcode": "8991001", "harga_pokok": 2000, "is_default_unit": 1},
            {"nama_satuan": "Pak", "konversi": 12, "barcode": "8991002", "harga_pokok": 24000, "is_default_unit": 0},
        ],
        "skemaHarga": {
            "tipeHarga": "Level Harga",
            "levelHargaList": {
                "Pcs": {"level_1": 3500, "level_2": 3000},
                "Pak": {"level_1": 38000, "level_2": 35000},
            },
        },
    }
    res_mahir = client.post("/api/products/item-mahir", headers=headers, json=mahir_payload)
    assert res_mahir.status_code == 200
    assert res_mahir.json()["kode_item"] == "BRG000001"

    products = client.get("/api/products", headers=headers).json()["data"]
    assert len(products) == 1
    p = products[0]
    assert p["tipe_harga"] == "Level Harga"
    assert len(p["item_units"]) == 2
    assert any(pr["tipe_harga"] == "Level Harga (level_2)" for pr in p["item_prices"])

    # Datasheet update including stock adjustment into stock_cards
    res_ds = client.put(
        f"/api/products/datasheet-row/{p['id']}",
        headers=headers,
        json={
            "kode_item": p["kode_item"],
            "barcode": "8991001",
            "nama_item": "Pulpen Gel Hitam Pro",
            "satuan": "Pcs",
            "harga_pokok": 2100,
            "harga_jual": 3600,
            "stok": 25,
            "stok_minimal": 8,
            "tipe_item": "Barang",
        },
    )
    assert res_ds.status_code == 200
    products_after = client.get("/api/products", headers=headers).json()["data"]
    assert products_after[0]["stok"] == 25
    assert products_after[0]["nama_item"] == "Pulpen Gel Hitam Pro"

    # Bulk import with auto-split HPP and opening stock in Pak
    res_imp = client.post(
        "/api/products/import",
        headers=headers,
        json={
            "items": [
                {
                    "nama_item": "Buku Tulis 38 Lbr",
                    "satuan_dasar": "Pcs",
                    "barcode_dasar": "8992001",
                    "harga_beli": 30000,
                    "harga_jual_dasar": 4000,
                    "satuan_2": "Pak",
                    "konversi_2": 10,
                    "barcode_2": "8992002",
                    "harga_jual_2": 38000,
                    "stok_awal": 3,
                    "satuan_stok_awal": "Pak",
                }
            ]
        },
    )
    assert res_imp.status_code == 201
    assert res_imp.json()["data"]["importedCount"] == 1
    all_prods = client.get("/api/products", headers=headers).json()["data"]
    imported = next(x for x in all_prods if x["nama_item"] == "Buku Tulis 38 Lbr")
    assert imported["stok"] == 30
    pcs_unit = next(u for u in imported["item_units"] if u["nama_satuan"] == "Pcs")
    assert pcs_unit["harga_pokok"] == "3000.00"

    # Product without barcode must keep barcode empty (must not fall back to kode_item)
    res_no_bc = client.post(
        "/api/products/item-mahir",
        headers=headers,
        json={
            "dataUmum": {
                "tipe_item": "Jasa",
                "nama_item": "Cetak Dokumen Warna",
                "jenis": "CTK",
            },
            "satuanList": [
                {"nama_satuan": "Lbr", "konversi": 1, "barcode": "", "harga_pokok": 0, "is_default_unit": 1},
            ],
            "skemaHarga": {
                "tipeHarga": "Berdasarkan Satuan",
                "hargaJualList": [{"unit_name": "Lbr", "harga_jual": 2000}],
            },
        },
    )
    assert res_no_bc.status_code == 200
    all_prods_2 = client.get("/api/products", headers=headers).json()["data"]
    no_bc_item = next(x for x in all_prods_2 if x["nama_item"] == "Cetak Dokumen Warna")
    assert no_bc_item["kode_item"].startswith("JS")
    assert no_bc_item["barcode"] == ""
    assert no_bc_item["item_units"][0]["barcode"] is None
