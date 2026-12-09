"""Tests for sales, multi-branch isolation, Pending->Lunas stock deduction, COGS snapshot, and offline idempotency."""

from datetime import datetime, timezone
import uuid

from tests.conftest import auth_headers, login_token


def _seed_product_with_stock(client, admin_tok: str, branch_id: int, qty_pcs: int) -> int:
    headers = auth_headers(admin_tok, branch_id=branch_id)
    res = client.post(
        "/api/products/item-mahir",
        headers=headers,
        json={
            "dataUmum": {"tipe_item": "Barang", "nama_item": "Kertas A4 70gr", "kode_item": "BRG000777"},
            "satuanList": [
                {"nama_satuan": "Rim", "konversi": 1, "barcode": "8997771", "harga_pokok": 40000, "is_default_unit": 1},
                {"nama_satuan": "Dus", "konversi": 5, "barcode": "8997775", "harga_pokok": 200000, "is_default_unit": 0},
            ],
            "skemaHarga": {
                "tipeHarga": "Berdasarkan Satuan",
                "hargaJualList": [
                    {"unit_name": "Rim", "harga_jual": 50000},
                    {"unit_name": "Dus", "harga_jual": 240000},
                ],
            },
        },
    )
    assert res.status_code == 200
    prod_id = client.get("/api/products", headers=headers).json()["data"][0]["id"]
    adj = client.post(
        "/api/stock-opnames/adjust",
        headers=headers,
        json={"product_id": prod_id, "unit_name": "Rim", "qty": qty_pcs, "tipe_penyesuaian": "MASUK"},
    )
    assert adj.status_code == 200
    return prod_id


def test_multibranch_stock_and_access_isolation(client):
    admin_tok = login_token(client, "admin", "admin123")
    kasir1_tok = login_token(client, "kasir1", "kasir123")
    kasir2_tok = login_token(client, "kasir2", "kasir234")

    prod_id = _seed_product_with_stock(client, admin_tok, branch_id=1, qty_pcs=20)
    # Give branch 2 separate stock = 5
    client.post(
        "/api/stock-opnames/adjust",
        headers=auth_headers(admin_tok, branch_id=2),
        json={"product_id": prod_id, "unit_name": "Rim", "qty": 5, "tipe_penyesuaian": "MASUK"},
    )

    # Kasir 1 trying to access branch 2 must get 403
    forbidden = client.get("/api/products", headers=auth_headers(kasir1_tok, branch_id=2))
    assert forbidden.status_code == 403

    # Sale of 1 Dus (=5 Rim) in branch 1 should NOT touch branch 2 stock
    sale_res = client.post(
        "/api/sales",
        headers=auth_headers(kasir1_tok),
        json={
            "subtotal": 240000,
            "diskon": 0,
            "total_bayar": 240000,
            "jumlah_uang": 250000,
            "kembalian": 10000,
            "metode_pembayaran": "Tunai",
            "status_pembayaran": "Lunas",
            "items": [{"product_id": prod_id, "qty": 1, "satuan": "Dus", "harga_satuan": 240000, "subtotal": 240000}],
        },
    )
    assert sale_res.status_code == 200

    b1_stock = client.get("/api/products", headers=auth_headers(kasir1_tok)).json()["data"][0]["stok"]
    b2_stock = client.get("/api/products", headers=auth_headers(kasir2_tok)).json()["data"][0]["stok"]
    assert b1_stock == 15
    assert b2_stock == 5

    # Kasir 2 cannot view Kasir 1's branch 1 sale history
    b2_sales = client.get("/api/sales", headers=auth_headers(kasir2_tok)).json()["data"]
    assert len(b2_sales) == 0


def test_pending_to_lunas_deducts_stock_and_report_uses_historical_hpp(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok, branch_id=1)
    prod_id = _seed_product_with_stock(client, admin_tok, branch_id=1, qty_pcs=10)

    # Create Pending order -> stock stays 10
    pend_res = client.post(
        "/api/sales",
        headers=headers,
        json={
            "subtotal": 240000,
            "total_bayar": 240000,
            "jumlah_uang": 0,
            "status_pembayaran": "Pending",
            "items": [{"product_id": prod_id, "qty": 1, "satuan": "Dus", "harga_satuan": 240000, "subtotal": 240000}],
        },
    )
    assert pend_res.status_code == 200
    sale_id = pend_res.json()["saleId"]
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 10

    # Transition Pending -> Lunas MUST deduct 5 Rim
    upd = client.put(
        f"/api/sales/{sale_id}/payment-status",
        headers=headers,
        json={"status_pembayaran": "Lunas", "jumlah_uang": 240000},
    )
    assert upd.status_code == 200
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 5

    # Change master HPP after sale -> report must retain 200,000 Dus COGS snapshot!
    client.put(
        f"/api/products/quick-price/{prod_id}",
        headers=headers,
        json={"unit_name": "Dus", "harga_pokok": 300000},
    )
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rep = client.get(f"/api/sales/report?startDate={today}&endDate={today}&period=daily", headers=headers)
    assert rep.status_code == 200
    summary = rep.json()["data"]["summary"]
    assert summary["sales_total"] == 240000.0
    assert summary["estimated_cost"] == 200000.0
    assert summary["estimated_gross_profit"] == 40000.0

    # Delete/void sale restores 5 Rim back to 10
    assert client.delete(f"/api/sales/{sale_id}", headers=headers).status_code == 200
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 10


def test_offline_sync_idempotency_prevents_double_sale(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok, branch_id=1)
    prod_id = _seed_product_with_stock(client, admin_tok, branch_id=1, qty_pcs=10)

    cid = str(uuid.uuid4())
    tx_payload = {
        "subtotal": 50000,
        "total_bayar": 50000,
        "jumlah_uang": 50000,
        "kembalian": 0,
        "metode_pembayaran": "Tunai",
        "status_pembayaran": "Lunas",
        "items": [{"product_id": prod_id, "qty": 2, "satuan": "Rim", "harga_satuan": 25000, "subtotal": 50000}],
    }

    # First push
    res1 = client.post(
        "/api/offline-sync/push",
        headers=headers,
        json={"transactions": [{"client_transaction_id": cid, "entity_type": "sale", "payload": tx_payload}]},
    )
    assert res1.status_code == 200
    assert res1.json()["data"]["synced"] == 1
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 8

    # Replay same client_transaction_id -> must count as DUPLICATE and NOT deduct stock again
    res2 = client.post(
        "/api/offline-sync/push",
        headers=headers,
        json={"transactions": [{"client_transaction_id": cid, "entity_type": "sale", "payload": tx_payload}]},
    )
    assert res2.status_code == 200
    assert res2.json()["data"]["duplicates"] == 1
    assert res2.json()["data"]["synced"] == 0
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 8


def test_offline_sync_stock_adjustment_and_batch_idempotent(client):
    admin_tok = login_token(client, "admin", "admin123")
    headers = auth_headers(admin_tok, branch_id=1)
    prod_id = _seed_product_with_stock(client, admin_tok, branch_id=1, qty_pcs=10)

    cid_batch = str(uuid.uuid4())
    batch_payload = {
        "tipe_penyesuaian": "MASUK",
        "items": [{"product_id": prod_id, "unit_name": "Rim", "qty": 5}],
        "keterangan": "Tambah stok offline batch",
    }
    res1 = client.post(
        "/api/offline-sync/push",
        headers=headers,
        json={"transactions": [{"client_transaction_id": cid_batch, "entity_type": "stock_adjustment_batch", "payload": batch_payload}]},
    )
    assert res1.status_code == 200
    assert res1.json()["data"]["synced"] == 1
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 15

    # Replay same batch id -> DUPLICATE, stock stays 15
    res2 = client.post(
        "/api/offline-sync/push",
        headers=headers,
        json={"transactions": [{"client_transaction_id": cid_batch, "entity_type": "stock_adjustment_batch", "payload": batch_payload}]},
    )
    assert res2.status_code == 200
    assert res2.json()["data"]["duplicates"] == 1
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 15

    # Single OPNAME offline adjustment -> sets stock to 22
    cid_opname = str(uuid.uuid4())
    opname_payload = {
        "product_id": prod_id,
        "unit_name": "Rim",
        "qty": 22,
        "tipe_penyesuaian": "OPNAME",
        "keterangan": "Opname fisik offline",
    }
    res3 = client.post(
        "/api/offline-sync/push",
        headers=headers,
        json={"transactions": [{"client_transaction_id": cid_opname, "entity_type": "stock_adjustment", "payload": opname_payload}]},
    )
    assert res3.status_code == 200
    assert res3.json()["data"]["synced"] == 1
    assert client.get("/api/products", headers=headers).json()["data"][0]["stok"] == 22
