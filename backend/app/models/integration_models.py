"""Template, license, update, QRIS, and bot integration models."""

from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import JSONBType, utcnow


class BarcodeTemplate(Base):
    """53-column barcode/rack label designer template."""

    __tablename__ = "barcode_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    label_type: Mapped[str] = mapped_column(String(20), nullable=False, default="produk")
    width_mm: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("110.00"))
    height_mm: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("15.00"))
    columns_count: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    gap_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("2.00"))
    padding_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("1.00"))
    show_qr: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    qr_position: Mapped[str] = mapped_column(String(30), nullable=False, default="left")
    qr_size_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("8.00"))
    qr_offset_x_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    qr_offset_y_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    show_barcode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    barcode_position: Mapped[str] = mapped_column(String(30), nullable=False, default="center")
    barcode_width_mm: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("20.00"))
    barcode_height_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("7.00"))
    show_barcode_value: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    barcode_font_size_pt: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False, default=Decimal("5.0"))
    barcode_offset_x_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    barcode_offset_y_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    show_product_name: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    name_position: Mapped[str] = mapped_column(String(30), nullable=False, default="top-full")
    name_font_size_pt: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False, default=Decimal("6.0"))
    name_width_mm: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("0.00"))
    name_wrap: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    name_max_lines: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    show_name_unit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    name_offset_x_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    name_offset_y_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    show_price: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    price_position: Mapped[str] = mapped_column(String(30), nullable=False, default="bottom-full")
    price_font_size_pt: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False, default=Decimal("7.0"))
    price_width_mm: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("0.00"))
    show_price_unit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    show_price_currency: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    price_offset_x_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    price_offset_y_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    show_store_name: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    store_name_text: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    store_name_direction: Mapped[str] = mapped_column(String(30), nullable=False, default="bottom-to-top")
    store_name_font_size_pt: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False, default=Decimal("5.5"))
    store_name_offset_x_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    store_name_offset_y_mm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0.00"))
    font_family: Mapped[str] = mapped_column(String(120), nullable=False, default="Arial, Helvetica, sans-serif")
    store_name_font_family: Mapped[str] = mapped_column(String(120), nullable=False, default="Arial, Helvetica, sans-serif")
    name_font_family: Mapped[str] = mapped_column(String(120), nullable=False, default="Arial, Helvetica, sans-serif")
    price_font_family: Mapped[str] = mapped_column(String(120), nullable=False, default="Arial, Helvetica, sans-serif")
    barcode_font_family: Mapped[str] = mapped_column(String(120), nullable=False, default='"Courier New", Courier, monospace')
    printer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class NotaTemplate(Base):
    """Thermal and office receipt template configuration."""

    __tablename__ = "nota_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    template_type: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, default="thermal")
    paper_width: Mapped[str] = mapped_column(String(20), nullable=False, default="58")
    paper_size: Mapped[str] = mapped_column(String(20), nullable=False, default="A4")
    settings_json: Mapped[dict] = mapped_column(JSONBType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class AppLicense(Base):
    """Ed25519 / online license record."""

    __tablename__ = "app_license"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    license_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    serial_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    machine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    store_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    plan: Mapped[str] = mapped_column(String(50), nullable=False, default="trial")
    mode: Mapped[str] = mapped_column(String(30), nullable=False, default="hybrid")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="trial")
    trial_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_online_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload_json: Mapped[dict | None] = mapped_column(JSONBType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class AppUpdateConfig(Base):
    """Application auto-update repository and manifest configuration."""

    __tablename__ = "app_update_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    manifest_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    github_repo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    frontend_dist_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_migration: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class QrisAccount(Base):
    """QRIS merchant static/dynamic account configuration."""

    __tablename__ = "qris_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, default=1)
    nama: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(60), nullable=False, default="QRIS")
    image_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    qris_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_realtime: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    limit_tarik: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class QrisNotifSetting(Base):
    """QRIS real-time notification and DANA SNAP settings."""

    __tablename__ = "qris_notif_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    sound_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    trigger_mode: Mapped[str] = mapped_column(String(30), nullable=False, default="both")
    webhook_token: Mapped[str] = mapped_column(String(120), nullable=False)
    dana_public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    dana_partner_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    dana_auto_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class QrisDanaNotification(Base):
    """Idempotent DANA SNAP BI webhook notification log."""

    __tablename__ = "qris_dana_notifications"
    __table_args__ = (
        UniqueConstraint("original_reference_no", "latest_transaction_status", name="uniq_dana_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    original_reference_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    original_partner_reference_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    latest_transaction_status: Mapped[str] = mapped_column(String(10), nullable=False)
    transaction_status_desc: Mapped[str | None] = mapped_column(String(120), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="IDR")
    raw_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_signature: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class QrisTarikHistory(Base):
    """QRIS cash-out (Tarik Tunai) transaction ledger."""

    __tablename__ = "qris_tarik_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, default=1)
    kode_transaksi: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    qris_account_id: Mapped[int | None] = mapped_column(ForeignKey("qris_accounts.id", ondelete="SET NULL"), nullable=True)
    qris_nama: Mapped[str] = mapped_column(String(120), nullable=False, default="QRIS")
    qris_provider: Mapped[str] = mapped_column(String(60), nullable=False, default="QRIS")
    nominal: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    biaya_admin: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    total_terima: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0.00"))
    nama_pelanggan: Mapped[str | None] = mapped_column(String(120), nullable=True)
    no_wa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    catatan: Mapped[str | None] = mapped_column(Text, nullable=True)
    kasir_nama: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="SELESAI")
    wa_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class TelegramBotSetting(Base):
    """Telegram AI owner assistant settings."""

    __tablename__ = "telegram_bot_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bot_token: Mapped[str | None] = mapped_column(String(255), nullable=True)
    allowed_chat_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    gemini_api_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    webhook_secret: Mapped[str | None] = mapped_column(String(120), nullable=True)
    webhook_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    menus_json: Mapped[dict | list | None] = mapped_column(JSONBType, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class WhatsappBotSetting(Base):
    """WhatsApp Fonnte AI owner assistant settings."""

    __tablename__ = "whatsapp_bot_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fonnte_token: Mapped[str | None] = mapped_column(String(255), nullable=True)
    allowed_phones: Mapped[str | None] = mapped_column(Text, nullable=True)
    gemini_api_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    menus_json: Mapped[dict | list | None] = mapped_column(JSONBType, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
