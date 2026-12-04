"""Transactional models: stock ledger, opnames, sales, purchases, cashbon, deposits."""

from datetime import datetime
from decimal import Decimal
from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import utcnow


class StockCard(Base):
    """Branch-isolated immutable stock movement ledger."""

    __tablename__ = "stock_cards"
    __table_args__ = (
        Index("idx_stock_cards_branch_product_id", "branch_id", "product_id", "id"),
        Index("idx_stock_cards_ref", "referensi_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    product_id: Mapped[int] = mapped_column(ForeignKey("item_products.id", ondelete="CASCADE"), nullable=False)
    no_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tipe: Mapped[str | None] = mapped_column(String(50), nullable=True)
    unit_name: Mapped[str | None] = mapped_column(String(50), nullable=True, default="Pcs")
    tipe_transaksi: Mapped[str] = mapped_column(String(30), nullable=False)
    referensi_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    qty_masuk: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    qty_keluar: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    saldo_stok: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    keterangan: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class StockOpname(Base):
    """Physical stock count opname record linked to item_products and branch."""

    __tablename__ = "stock_opnames"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    product_id: Mapped[int] = mapped_column(ForeignKey("item_products.id", ondelete="CASCADE"), nullable=False)
    stok_sistem: Mapped[int] = mapped_column(Integer, nullable=False)
    stok_fisik: Mapped[int] = mapped_column(Integer, nullable=False)
    selisih: Mapped[int] = mapped_column(Integer, nullable=False)
    keterangan: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Sale(Base):
    """POS sale header with multi-branch and offline idempotency support."""

    __tablename__ = "sales"
    __table_args__ = (
        UniqueConstraint("branch_id", "no_faktur", name="uq_sales_branch_invoice"),
        Index("idx_sales_branch_created", "branch_id", "created_at"),
        Index("idx_sales_status", "status_pembayaran"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    client_transaction_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    no_faktur: Mapped[str] = mapped_column(String(50), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    diskon: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    total_bayar: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    jumlah_uang: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    kembalian: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    metode_pembayaran: Mapped[str] = mapped_column(String(50), nullable=False, default="Tunai")
    print_mode: Mapped[str] = mapped_column(String(50), nullable=False, default="thermal")
    status_pembayaran: Mapped[str] = mapped_column(String(50), nullable=False, default="Lunas")
    keterangan_antrian: Mapped[str | None] = mapped_column(String(255), nullable=True)
    keterangan: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    details: Mapped[list["SaleDetail"]] = relationship(
        back_populates="sale",
        cascade="all, delete-orphan",
        order_by="SaleDetail.id",
    )
    cashbon_payments: Mapped[list["CashbonPayment"]] = relationship(
        back_populates="sale",
        cascade="all, delete-orphan",
        order_by="CashbonPayment.id",
    )


class SaleDetail(Base):
    """POS sale line item including unit and historical COGS snapshot."""

    __tablename__ = "sale_details"
    __table_args__ = (Index("idx_sale_details_sale_product", "sale_id", "product_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("item_products.id", ondelete="RESTRICT"), nullable=False)
    unit_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    konversi: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    harga_pokok_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    harga_satuan: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    qty: Mapped[int] = mapped_column(Integer, nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    sale: Mapped["Sale"] = relationship(back_populates="details")


class Purchase(Base):
    """Supplier purchase header."""

    __tablename__ = "purchases"
    __table_args__ = (Index("idx_purchases_branch_created", "branch_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    invoice_no: Mapped[str] = mapped_column(String(50), nullable=False)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    details: Mapped[list["PurchaseDetail"]] = relationship(
        back_populates="purchase",
        cascade="all, delete-orphan",
        order_by="PurchaseDetail.id",
    )


class PurchaseDetail(Base):
    """Supplier purchase line item."""

    __tablename__ = "purchase_details"
    __table_args__ = (Index("idx_purchase_details_purchase", "purchase_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("item_products.id", ondelete="RESTRICT"), nullable=False)
    unit: Mapped[str] = mapped_column(String(50), nullable=False, default="Pcs")
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cost_price: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))

    purchase: Mapped["Purchase"] = relationship(back_populates="details")


class CashbonPayment(Base):
    """Customer installment / settlement payment on a credit (Cashbon) sale."""

    __tablename__ = "cashbon_payments"
    __table_args__ = (
        Index("idx_cashbon_payments_sale", "sale_id"),
        Index("idx_cashbon_payments_customer", "customer_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), nullable=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False)
    jumlah_bayar: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tanggal_bayar: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    keterangan: Mapped[str | None] = mapped_column(Text, nullable=True)

    sale: Mapped["Sale"] = relationship(back_populates="cashbon_payments")


class Deposit(Base):
    """Customer deposit ledger (TOPUP, POTONG_CASHBON, PENARIKAN)."""

    __tablename__ = "deposit"
    __table_args__ = (
        Index("idx_deposit_ref", "no_referensi"),
        Index("idx_deposit_customer", "customer_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    no_referensi: Mapped[str] = mapped_column(String(50), nullable=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False)
    kode_pelanggan: Mapped[str | None] = mapped_column(String(30), nullable=True)
    nama_pelanggan: Mapped[str] = mapped_column(String(120), nullable=False)
    tipe: Mapped[str] = mapped_column(String(30), nullable=False, default="TOPUP")
    nominal: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    metode: Mapped[str | None] = mapped_column(String(50), nullable=True, default="Tunai")
    tanggal: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    keterangan: Mapped[str | None] = mapped_column(Text, nullable=True)
    no_faktur_terkait: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
