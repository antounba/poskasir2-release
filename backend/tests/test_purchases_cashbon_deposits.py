"""Tests for purchases (ledger reversal), stock opnames, cashbon FIFO (excluding Pending), deposits, and audit logs."""

from tests.conftest import auth_headers, login_token


def test_purchase_create_update_delete_preserves_stock_ledger(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok, branch_id=1)

    sup_id = client.post("/api/suppliers", headers=headers, json={"nama": "Supplier Utama"}).json()["id"]
    client.post(
        "/api/products/item-mahir",
        headers=headers,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Amplop Putih", "kode_item": "BRG000500"},
            "satuanList": [{"nama_satuan": "Pak", "konversi": 1, "barcode": "8995001", "harga_pokok": 10000, "is_default_unit": 1}],
            "skemaHarga": {"tipeHarga": "Berdasarkan Satuan", "hargaJualList": [{"unit_name": "Pak", "harga_jual": 15000}]},
        },
    )
    prod_id = client.get("/api/products", headers=headers).json()["data"][0]["id"]

    # Create purchase (+10 Pak, updateMasterPrices=True -> HPP=12000)
    p_res = client.post(
        "/api/purchases",
        headers=headers,
        json={
            "supplier_id": sup_id,
            "total_amount": 120000,
            "updateMasterPrices": True,
            "items": [{"product_id": prod_id, "unit": "Pak", "qty": 10, "cost_price": 12000, "subtotal": 120000}],
        },
    )
    assert p_res.status_code == 200
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 10
    assert client.get("/api/products", headers=headers).json()["data"][0]["item_units"][0]["harga_pokok"] == "12000.00"

    purchase_id = client.get("/api/purchases", headers=headers).json()["data"][0]["id"]

    # Delete purchase must append reversal movement (keeping ledger intact) and restore stok to 0
    assert client.delete(f"/api/purchases/{purchase_id}", headers=headers).status_code == 200
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 0
    cards = client.get(f"/api/stock-opnames/cards/{prod_id}", headers=headers).json()["data"]
    assert len(cards) == 2
    assert cards[0]["tipe"] == "PEMBELIAN_REVERT"


def test_cashbon_pay_all_excludes_pending_and_deposits_crud(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok, branch_id=1)

    cust_id = client.post("/api/customers", headers=headers, json={"nama": "Pelanggan Kredit", "limit_cashbon": 1000000}).json()["id"]
    client.post(
        "/api/products/item-mahir",
        headers=headers,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Lakban Bening", "kode_item": "BRG000600"},
            "satuanList": [{"nama_satuan": "Pcs", "konversi": 1, "barcode": "8996001", "harga_pokok": 5000, "is_default_unit": 1}],
            "skemaHarga": {"tipeHarga": "Berdasarkan Satuan", "hargaJualList": [{"unit_name": "Pcs", "harga_jual": 8000}]},
        },
    )
    prod_id = client.get("/api/products", headers=headers).json()["data"][0]["id"]
    client.post("/api/stock-opnames/adjust", headers=headers, json={"product_id": prod_id, "qty": 50, "tipe_penyesuaian": "MASUK"})

    # 1. Create actual Cashbon sale (total 80,000, DP 20,000 -> sisa 60,000)
    cb_sale = client.post(
        "/api/sales",
        headers=headers,
        json={
            "customer_id": cust_id,
            "subtotal": 80000,
            "total_bayar": 80000,
            "jumlah_uang": 20000,
            "metode_pembayaran": "Cashbon",
            "status_pembayaran": "Cashbon",
            "items": [{"product_id": prod_id, "qty": 10, "satuan": "Pcs", "harga_satuan": 8000, "subtotal": 80000}],
        },
    ).json()["saleId"]

    # 2. Create Pending queue order for SAME customer (must NOT be touched by pay-all!)
    pend_sale = client.post(
        "/api/sales",
        headers=headers,
        json={
            "customer_id": cust_id,
            "subtotal": 40000,
            "total_bayar": 40000,
            "jumlah_uang": 0,
            "metode_pembayaran": "Cashbon",
            "status_pembayaran": "Pending",
            "items": [{"product_id": prod_id, "qty": 5, "satuan": "Pcs", "harga_satuan": 8000, "subtotal": 40000}],
        },
    ).json()["saleId"]

    summary = client.get("/api/cashbon/customers", headers=headers).json()["data"]
    assert len(summary) == 1
    assert summary[0]["sisa_cashbon"] == 60000

    # Pay all cashbon for customer
    pay_all = client.post("/api/cashbon/pay-all", headers=headers, json={"customer_id": cust_id, "jumlah_bayar": 60000})
    assert pay_all.status_code == 200
    settled = pay_all.json()["data"]["settled_sales"]
    assert len(settled) == 1
    assert settled[0]["sale_id"] == cb_sale
    assert settled[0]["is_lunas"] is True

    # Pending order MUST still be Pending
    pend_status = client.get(f"/api/sales/{pend_sale}", headers=headers).json()["data"]["status_pembayaran"]
    assert pend_status == "Pending"

    # Deposit CRUD
    dep_res = client.post(
        "/api/deposits",
        headers=headers,
        json={"customer_id": cust_id, "tipe": "TOPUP", "nominal": 100000, "metode": "Transfer"},
    )
    assert dep_res.status_code == 200
    assert dep_res.json()["data"]["nominal"] == 100000

    # Audit log contains recorded events
    audits = client.get("/api/audit-logs", headers=headers).json()["data"]
    actions = {a["action"] for a in audits}
    assert "PAY_ALL_CASHBON" in actions
    assert "CREATE_DEPOSIT" in actions
