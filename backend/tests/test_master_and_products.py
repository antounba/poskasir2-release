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

    # Active scheme default_price must use default unit (Pcs), not alphabetical Pak
    res_lvl_multi = client.post(
        "/api/products/item-mahir",
        headers=headers,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Kertas A4 Multi Level", "jenis": "ATK"},
            "satuanList": [
                {"nama_satuan": "Pcs", "konversi": 1, "barcode": "", "harga_pokok": 3000, "is_default_unit": 1},
                {"nama_satuan": "Pak", "konversi": 10, "barcode": "", "harga_pokok": 30000, "is_default_unit": 0},
            ],
            "skemaHarga": {
                "tipeHarga": "Level Harga",
                "levelHargaList": {
                    "Pcs": {"level_1": 5000, "level_2": 6000},
                    "Pak": {"level_1": 50000, "level_2": 58000},
                },
            },
        },
    )
    assert res_lvl_multi.status_code == 200
    all_prods_3 = client.get("/api/products", headers=headers).json()["data"]
    lvl_item = next(x for x in all_prods_3 if x["nama_item"] == "Kertas A4 Multi Level")
    assert lvl_item["tipe_harga"] == "Level Harga"
    assert lvl_item["harga_jual"] == "5000.00"

    # All 3 pricing schemes saved together; switching active scheme preserves others and changes active price
    all_three_payload = {
        "dataUmum": {"tipe_item": "Barang", "nama_item": "Kertas Multi Skema", "jenis": "ATK"},
        "satuanList": [
            {"nama_satuan": "Pcs", "konversi": 1, "barcode": "", "harga_pokok": 3000, "is_default_unit": 1},
            {"nama_satuan": "Pak", "konversi": 10, "barcode": "", "harga_pokok": 30000, "is_default_unit": 0},
        ],
        "skemaHarga": {
            "tipeHarga": "Berdasarkan Jumlah",
            "hargaJualList": [
                {"unit_name": "Pcs", "harga_jual": 6000},
                {"unit_name": "Pak", "harga_jual": 59000},
            ],
            "qtyTierList": [
                {"unit_name": "Pcs", "min_qty": 1, "max_qty": 10, "harga_jual": 5000},
                {"unit_name": "Pcs", "min_qty": 11, "max_qty": 0, "harga_jual": 4000},
            ],
            "levelHargaList": {
                "Pcs": {"level_1": 5500, "level_2": 6500},
            },
        },
    }
    res_all3 = client.post("/api/products/item-mahir", headers=headers, json=all_three_payload)
    assert res_all3.status_code == 200
    all_prods_4 = client.get("/api/products", headers=headers).json()["data"]
    multi_item = next(x for x in all_prods_4 if x["nama_item"] == "Kertas Multi Skema")
    assert multi_item["tipe_harga"] == "Berdasarkan Jumlah"
    assert multi_item["harga_jual"] == "5000.00"
    stored_types = {pr["tipe_harga"] for pr in multi_item["item_prices"]}
    assert "Berdasarkan Satuan" in stored_types
    assert "Berdasarkan Jumlah" in stored_types
    assert "Level Harga (level_1)" in stored_types
    assert "Level Harga (level_2)" in stored_types

    # Switch active scheme to Level Harga while keeping all 3 schemes stored
    all_three_payload["skemaHarga"]["tipeHarga"] = "Level Harga"
    res_sw1 = client.put(f"/api/products/item-mahir/{multi_item['id']}", headers=headers, json=all_three_payload)
    assert res_sw1.status_code == 200
    sw1_item = next(x for x in client.get("/api/products", headers=headers).json()["data"] if x["id"] == multi_item["id"])
    assert sw1_item["tipe_harga"] == "Level Harga"
    assert sw1_item["harga_jual"] == "5500.00"
    assert {"Berdasarkan Satuan", "Berdasarkan Jumlah", "Level Harga (level_1)", "Level Harga (level_2)"}.issubset(
        {pr["tipe_harga"] for pr in sw1_item["item_prices"]}
    )

    # Switch active scheme to Berdasarkan Satuan while keeping all 3 schemes stored
    all_three_payload["skemaHarga"]["tipeHarga"] = "Berdasarkan Satuan"
    res_sw2 = client.put(f"/api/products/item-mahir/{multi_item['id']}", headers=headers, json=all_three_payload)
    assert res_sw2.status_code == 200
    sw2_item = next(x for x in client.get("/api/products", headers=headers).json()["data"] if x["id"] == multi_item["id"])
    assert sw2_item["tipe_harga"] == "Berdasarkan Satuan"
    assert sw2_item["harga_jual"] == "6000.00"
    assert {"Berdasarkan Satuan", "Berdasarkan Jumlah", "Level Harga (level_1)", "Level Harga (level_2)"}.issubset(
        {pr["tipe_harga"] for pr in sw2_item["item_prices"]}
    )

    # Datasheet update supports all 3 schemes + active tipe_harga simultaneously without duplicating Level Harga rows
    res_ds_3 = client.put(
        f"/api/products/datasheet-row/{multi_item['id']}",
        headers=headers,
        json={
            "kode_item": sw2_item["kode_item"],
            "barcode": "",
            "nama_item": "Kertas Multi Skema DS",
            "tipe_item": "Barang",
            "tipe_harga": "Level Harga",
            "satuan": "Pcs",
            "harga_pokok": 3000,
            "harga_satuan": 6200,
            "harga_level_1": 5700,
            "harga_level_2": 6800,
            "qty_tiers": [
                {"unit_name": "Pcs", "min_qty": 1, "harga_jual": 5100},
                {"unit_name": "Pcs", "min_qty": 12, "harga_jual": 4200},
            ],
            "stok": 10,
            "stok_minimal": 5,
        },
    )
    assert res_ds_3.status_code == 200
    ds3_item = next(x for x in client.get("/api/products", headers=headers).json()["data"] if x["id"] == multi_item["id"])
    assert ds3_item["tipe_harga"] == "Level Harga"
    assert ds3_item["harga_jual"] == "5700.00"
    pcs_prices = [pr for pr in ds3_item["item_prices"] if pr["unit_name"] == "Pcs"]
    assert [pr["harga_jual"] for pr in pcs_prices if pr["tipe_harga"] == "Berdasarkan Satuan"] == ["6200.00"]
    assert [pr["harga_jual"] for pr in pcs_prices if pr["tipe_harga"] == "Level Harga (level_1)"] == ["5700.00"]
    assert [pr["harga_jual"] for pr in pcs_prices if pr["tipe_harga"] == "Level Harga (level_2)"] == ["6800.00"]
    assert [(pr["min_qty"], pr["harga_jual"]) for pr in pcs_prices if pr["tipe_harga"] == "Berdasarkan Jumlah"] == [
        (1, "5100.00"),
        (12, "4200.00"),
    ]
