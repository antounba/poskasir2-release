"""Product catalog, multi-unit conversions, pricing tiers, and legacy product schema."""

from datetime import datetime
from decimal import Decimal
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import utcnow


class ItemProduct(Base):
    """Primary product/service master table."""

    __tablename__ = "item_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tipe_item: Mapped[str] = mapped_column(String(20), nullable=False, default="Barang")
    kode_item: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    nama_item: Mapped[str] = mapped_column(String(150), nullable=False)
    jenis: Mapped[str | None] = mapped_column(String(50), nullable=True)
    merek: Mapped[str | None] = mapped_column(String(50), nullable=True)
    rak: Mapped[str | None] = mapped_column(String(50), nullable=True)
    hpp_system: Mapped[str] = mapped_column(String(10), nullable=False, default="FIFO")
    pajak_include: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    keterangan: Mapped[str | None] = mapped_column(Text, nullable=True)
    gambar: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status_jual: Mapped[str] = mapped_column(String(30), nullable=False, default="Masih dijual")
    tipe_harga: Mapped[str | None] = mapped_column(String(40), nullable=True, default="Berdasarkan Satuan")
    stok_minimal: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    is_serial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    units: Mapped[list["ItemUnit"]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="ItemUnit.id",
    )
    prices: Mapped[list["ItemPrice"]] = relationship(
        back_populates="product",
        cascade="all, delete-orphan",
        order_by="ItemPrice.id",
    )


class ItemUnit(Base):
    """Per-product measurement units, barcodes, conversions, and COGS."""

    __tablename__ = "item_units"
    __table_args__ = (
        Index("idx_item_units_product", "product_id"),
        Index("idx_item_units_barcode", "barcode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("item_products.id", ondelete="CASCADE"), nullable=False)
    nama_satuan: Mapped[str] = mapped_column(String(20), nullable=False)
    konversi: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    barcode: Mapped[str | None] = mapped_column(String(50), nullable=True)
    harga_pokok: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    is_default_unit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    product: Mapped["ItemProduct"] = relationship(back_populates="units")


class ItemPrice(Base):
    """Per-product pricing schemes (unit, qty tier, price level)."""

    __tablename__ = "item_prices"
    __table_args__ = (Index("idx_item_prices_product", "product_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("item_products.id", ondelete="CASCADE"), nullable=False)
    tipe_harga: Mapped[str] = mapped_column(String(50), nullable=False, default="Satu Harga")
    unit_name: Mapped[str | None] = mapped_column(String(20), nullable=True)
    harga_jual: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    margin_persen: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    min_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    product: Mapped["ItemProduct"] = relationship(back_populates="prices")


class LegacyProduct(Base):
    """Legacy single-unit product table preserved solely for ETL/schema parity."""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    barcode: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    nama_barang: Mapped[str] = mapped_column(String(150), nullable=False)
    jenis: Mapped[str] = mapped_column(String(20), nullable=False, default="barang")
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id", ondelete="SET NULL"), nullable=True)
    harga_beli: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    harga_jual: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    stok: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stok_minimal: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
