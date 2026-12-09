"""Stock opname adjustments, batch adjustments, stock card history, and threshold updates."""

from datetime import datetime, timezone
from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.dependencies import AuthenticatedPrincipal
from app.models.product_models import ItemProduct, ItemUnit
from app.models.transaction_models import StockCard, StockOpname
from app.modules.audit_logs.service import record_audit
from app.modules.stock_movements.service import append_stock_movement, get_latest_stock, resolve_unit_conversion


def adjust_single_stock(
    db: Session,
    payload: dict,
    branch_id: int,
    actor: AuthenticatedPrincipal,
    *,
    commit: bool = True,
) -> int:
    product_id = int(payload["product_id"])
    mode = (payload.get("tipe_penyesuaian") or "MASUK").strip().upper()
    if mode not in {"MASUK", "KELUAR", "OPNAME"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "tipe_penyesuaian harus MASUK, KELUAR, atau OPNAME."})

    qty = int(payload.get("qty") or 0)
    if mode == "OPNAME" and qty < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Stok fisik opname tidak boleh negatif."})
    if mode in {"MASUK", "KELUAR"} and qty <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Qty penyesuaian harus lebih dari 0."})

    product = db.get(ItemProduct, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})

    unit_name, konversi, _ = resolve_unit_conversion(db, product_id=product_id, unit_name=payload.get("unit_name"))
    base_qty = qty * konversi
    current_saldo = get_latest_stock(db, product_id=product_id, branch_id=branch_id, for_update=True)
    ref_no = f"OPN-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    notes = (payload.get("keterangan") or f"Penyesuaian Stok ({mode})").strip()

    if mode == "OPNAME":
        selisih = base_qty - current_saldo
        db.add(
            StockOpname(
                branch_id=branch_id,
                product_id=product_id,
                stok_sistem=current_saldo,
                stok_fisik=base_qty,
                selisih=selisih,
                keterangan=notes,
                user_id=actor.id,
            )
        )
        if selisih == 0:
            if commit:
                db.commit()
            else:
                db.flush()
            return current_saldo
        qty_masuk = selisih if selisih > 0 else 0
        qty_keluar = abs(selisih) if selisih < 0 else 0
        tipe_tx = "ADJUSTMENT_MASUK" if selisih > 0 else "ADJUSTMENT_KELUAR"
    elif mode == "MASUK":
        qty_masuk, qty_keluar, tipe_tx = base_qty, 0, "ADJUSTMENT_MASUK"
    else:
        qty_masuk, qty_keluar, tipe_tx = 0, base_qty, "ADJUSTMENT_KELUAR"

    new_saldo = append_stock_movement(
        db,
        branch_id=branch_id,
        product_id=product_id,
        tipe_transaksi=tipe_tx,
        qty_masuk=qty_masuk,
        qty_keluar=qty_keluar,
        unit_name=unit_name,
        no_ref=ref_no,
        referensi_no=ref_no,
        tipe=mode,
        keterangan=notes,
    )
    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="STOCK_ADJUST",
        entity_type="stock_cards",
        entity_id=product_id,
        old_values={"saldo_stok": current_saldo},
        new_values={"saldo_stok": new_saldo, "mode": mode, "unit": unit_name, "qty": qty},
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return new_saldo


def adjust_batch_stock(
    db: Session,
    payload: dict,
    branch_id: int,
    actor: AuthenticatedPrincipal,
    *,
    commit: bool = True,
) -> list[dict]:
    mode = (payload.get("tipe_penyesuaian") or "").strip().upper()
    if mode not in {"MASUK", "KELUAR"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "tipe_penyesuaian batch harus MASUK atau KELUAR."})

    items = payload.get("items") or []
    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Daftar item penyesuaian wajib diisi."})

    ref_no = f"BATCH-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    notes = (payload.get("keterangan") or f"Penyesuaian Batch ({mode})").strip()
    results: list[dict] = []

    for item in items:
        pid = int(item["product_id"])
        qty = int(item.get("qty") or 0)
        if qty <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": f"Qty item #{pid} harus > 0."})
        product = db.get(ItemProduct, pid)
        if product is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": f"Produk #{pid} tidak ditemukan."})

        req_unit = (item.get("unit_name") or "").strip()
        if req_unit:
            matched = db.scalar(
                select(ItemUnit).where(ItemUnit.product_id == pid, ItemUnit.nama_satuan.ilike(req_unit))
            )
            if matched is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"success": False, "message": f"Satuan '{req_unit}' tidak terdaftar pada produk #{pid}."},
                )
            unit_name, konversi = matched.nama_satuan, max(1, int(matched.konversi or 1))
        else:
            unit_name, konversi, _ = resolve_unit_conversion(db, product_id=pid)

        base_qty = qty * konversi
        new_saldo = append_stock_movement(
            db,
            branch_id=branch_id,
            product_id=pid,
            tipe_transaksi="ADJUSTMENT_MASUK" if mode == "MASUK" else "ADJUSTMENT_KELUAR",
            qty_masuk=base_qty if mode == "MASUK" else 0,
            qty_keluar=base_qty if mode == "KELUAR" else 0,
            unit_name=unit_name,
            no_ref=ref_no,
            referensi_no=ref_no,
            tipe=f"BATCH_{mode}",
            keterangan=notes,
        )
        results.append({"product_id": pid, "unit_name": unit_name, "qty": qty, "saldo_stok": new_saldo})

    record_audit(
        db,
        user_id=actor.id,
        branch_id=branch_id,
        action="STOCK_ADJUST_BATCH",
        entity_type="stock_cards",
        entity_id=ref_no,
        new_values={"mode": mode, "count": len(results)},
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return results


def get_stock_card_history(db: Session, product_id: int, branch_id: int) -> list[dict]:
    if product_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "productId tidak valid."})
    rows = db.scalars(
        select(StockCard)
        .where(StockCard.branch_id == branch_id, StockCard.product_id == product_id)
        .order_by(desc(StockCard.id))
        .limit(200)
    ).all()
    return [
        {
            "id": r.id,
            "branch_id": r.branch_id,
            "product_id": r.product_id,
            "no_ref": r.no_ref,
            "tipe": r.tipe,
            "unit_name": r.unit_name,
            "tipe_transaksi": r.tipe_transaksi,
            "referensi_no": r.referensi_no,
            "qty_masuk": r.qty_masuk,
            "qty_keluar": r.qty_keluar,
            "saldo_stok": r.saldo_stok,
            "keterangan": r.keterangan,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def update_product_min_stock(db: Session, product_id: int, stok_minimal: int) -> int:
    if product_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "productId tidak valid."})
    product = db.get(ItemProduct, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"success": False, "message": "Produk tidak ditemukan."})
    clamped = max(0, int(stok_minimal))
    product.stok_minimal = clamped
    db.commit()
    return clamped
