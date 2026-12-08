"""Core domain models: branches, users, settings, master lookups, audit, sync, menu access."""

from datetime import datetime
from decimal import Decimal
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import JSONBType, utcnow


class Branch(Base):
    """Store branch entity for multi-branch isolation."""

    __tablename__ = "branches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class User(Base):
    """Application user account."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    password: Mapped[str] = mapped_column(String(255), nullable=False)
    pin_code: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="kasir")
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Setting(Base):
    """Store profile, receipt, backup, and integration settings."""

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, default=1)
    nama_toko: Mapped[str] = mapped_column(String(150), nullable=False, default="POS Cashbon System")
    alamat_toko: Mapped[str | None] = mapped_column(Text, nullable=True)
    telepon_toko: Mapped[str | None] = mapped_column(String(50), nullable=True)
    header_struk: Mapped[str | None] = mapped_column(String(255), nullable=True)
    footer_struk: Mapped[str | None] = mapped_column(String(255), nullable=True)
    paper_size: Mapped[str | None] = mapped_column(String(20), nullable=True, default="58mm")
    auto_print_struk: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    logo_toko: Mapped[str | None] = mapped_column(Text, nullable=True)
    stempel_toko: Mapped[str | None] = mapped_column(Text, nullable=True)
    auto_backup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    min_profit_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("2.00"))
    uppercase_nama_jasa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    uppercase_nama_barang: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    google_drive_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    google_drive_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_drive_auto_backup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    google_drive_folder_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_drive_last_backup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fonnte_token: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_client_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    google_redirect_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    google_frontend_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    google_token_encryption_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class Unit(Base):
    """Master measurement unit."""

    __tablename__ = "units"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nama_satuan: Mapped[str] = mapped_column(String(20), nullable=False)


class Category(Base):
    """Master product category."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nama_kategori: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    keterangan: Mapped[str | None] = mapped_column(String(150), nullable=True)
    warna: Mapped[str | None] = mapped_column(String(30), nullable=True)


class Brand(Base):
    """Master product brand."""

    __tablename__ = "brands"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nama_merek: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)


class Customer(Base):
    """Master customer including cashbon limit and price tier."""

    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kode_pelanggan: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    nama: Mapped[str] = mapped_column(String(100), nullable=False)
    telepon: Mapped[str | None] = mapped_column(String(20), nullable=True)
    level_harga: Mapped[str] = mapped_column(String(20), nullable=False, default="level_1")
    alamat: Mapped[str | None] = mapped_column(Text, nullable=True)
    limit_cashbon: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Supplier(Base):
    """Master supplier."""

    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nama: Mapped[str] = mapped_column(String(100), nullable=False)
    telepon: Mapped[str | None] = mapped_column(String(20), nullable=True)
    alamat: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AuditLog(Base):
    """Immutable audit trail for sensitive mutations."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("idx_audit_entity", "entity_type", "entity_id"),
        Index("idx_audit_branch_created", "branch_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    old_values: Mapped[dict | None] = mapped_column(JSONBType, nullable=True)
    new_values: Mapped[dict | None] = mapped_column(JSONBType, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class OfflineSyncLog(Base):
    """Idempotency and replay log for offline transactions."""

    __tablename__ = "offline_sync_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_transaction_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, default="sale")
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="SYNCED")
    server_record_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class MenuAccess(Base):
    """Database-backed UI menu access rules replacing flat menu-access.json."""

    __tablename__ = "menu_access"

    menu_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    require_admin_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
