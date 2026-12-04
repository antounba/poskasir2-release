"""Branch-isolated stock ledger calculations and locked movement appends."""

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.database import apply_row_lock
from app.models.product_models import ItemProduct, ItemUnit
from app.models.transaction_models import StockCard


def get_latest_stock(db: Session, *, product_id: int, branch_id: int, for_update: bool = False) -> int:
    """Return latest running stock balance for (branch_id, product_id)."""
    stmt = (
        select(StockCard)
        .where(StockCard.branch_id == branch_id, StockCard.product_id == product_id)
        .order_by(desc(StockCard.id))
        .limit(1)
    )
    if for_update:
        stmt = apply_row_lock(stmt, db)
    row = db.scalar(stmt)
    return int(row.saldo_stok or 0) if row is not None else 0


def resolve_unit_conversion(
    db: Session,
    *,
    product_id: int,
    unit_name: str | None = None,
) -> tuple[str, int, ItemUnit | None]:
    """Resolve conversion multiplier for a product unit (defaults to base unit or 1)."""
    units = db.scalars(
        select(ItemUnit)
        .where(ItemUnit.product_id == product_id)
        .order_by(desc(ItemUnit.is_default_unit), ItemUnit.id.asc())
    ).all()
    if not units:
        return (unit_name or "Pcs").strip() or "Pcs", 1, None

    target = (unit_name or "").strip().lower()
    if target:
        for unit in units:
            if unit.nama_satuan.strip().lower() == target:
                return unit.nama_satuan, max(1, int(unit.konversi or 1)), unit

    default_unit = units[0]
    return default_unit.nama_satuan, max(1, int(default_unit.konversi or 1)), default_unit


def append_stock_movement(
    db: Session,
    *,
    branch_id: int,
    product_id: int,
    tipe_transaksi: str,
    qty_masuk: int = 0,
    qty_keluar: int = 0,
    unit_name: str = "Pcs",
    no_ref: str | None = None,
    referensi_no: str | None = None,
    tipe: str | None = None,
    keterangan: str | None = None,
) -> int:
    """Lock product/ledger and append a new immutable stock_cards row."""
    product = db.scalar(apply_row_lock(select(ItemProduct).where(ItemProduct.id == product_id), db))
    if product is not None and (product.tipe_item or "").strip().lower() == "jasa":
        return 0

    current_saldo = get_latest_stock(db, product_id=product_id, branch_id=branch_id, for_update=True)
    new_saldo = current_saldo + int(qty_masuk) - int(qty_keluar)

    entry = StockCard(
        branch_id=branch_id,
        product_id=product_id,
        no_ref=no_ref or referensi_no,
        tipe=tipe or tipe_transaksi,
        unit_name=unit_name or "Pcs",
        tipe_transaksi=tipe_transaksi,
        referensi_no=referensi_no or no_ref,
        qty_masuk=int(qty_masuk),
        qty_keluar=int(qty_keluar),
        saldo_stok=new_saldo,
        keterangan=keterangan,
    )
    db.add(entry)
    db.flush()
    return new_saldo
