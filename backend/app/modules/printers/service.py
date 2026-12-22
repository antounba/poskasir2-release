"""Windows printer discovery, ESC/POS cash drawer pulse, thermal receipt, and Fonnte WhatsApp sender."""

import base64
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
import unicodedata

from fastapi import HTTPException, status
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.core_models import Setting
from app.models.integration_models import NotaTemplate

THERMAL_HINT_RE = re.compile(
    r"pos|kasir|thermal|58|80|bp-?lite|epson\s*tm|xprinter|xp-|rp-|vsc|eppos|panda|blueprint|codesoft|zj-|mpt-|bluetooth|bt",
    re.IGNORECASE,
)

RAW_PRINTER_CSHARP = """
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

public static class PosRawPrinter {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DOC_INFO_1 {
        public string pDocName;
        public string pOutputFile;
        public string pDatatype;
    }

    [DllImport("winspool.drv", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool OpenPrinter(string name, out IntPtr handle, IntPtr defaults);
    [DllImport("winspool.drv", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern int StartDocPrinter(IntPtr handle, int level, ref DOC_INFO_1 info);
    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool StartPagePrinter(IntPtr handle);
    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool WritePrinter(IntPtr handle, byte[] bytes, int count, out int written);
    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool EndPagePrinter(IntPtr handle);
    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool EndDocPrinter(IntPtr handle);
    [DllImport("winspool.drv", SetLastError = true)]
    private static extern bool ClosePrinter(IntPtr handle);

    public static void Send(string name, byte[] bytes, string docName) {
        IntPtr handle;
        if (!OpenPrinter(name, out handle, IntPtr.Zero))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        bool documentStarted = false;
        bool pageStarted = false;
        try {
            DOC_INFO_1 info = new DOC_INFO_1 { pDocName = docName ?? "POS Thermal Job", pDatatype = "RAW" };
            if (StartDocPrinter(handle, 1, ref info) == 0)
                throw new Win32Exception(Marshal.GetLastWin32Error());
            documentStarted = true;
            if (!StartPagePrinter(handle))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            pageStarted = true;
            int written;
            if (!WritePrinter(handle, bytes, bytes.Length, out written) || written != bytes.Length)
                throw new Win32Exception(Marshal.GetLastWin32Error());
        } finally {
            if (pageStarted) EndPagePrinter(handle);
            if (documentStarted) EndDocPrinter(handle);
            ClosePrinter(handle);
        }
    }
}
""".strip()


def get_system_printers() -> dict[str, Any]:
    """List Windows printers when running on Windows; return clean empty metadata on Linux."""
    if sys.platform != "win32":
        return {
            "platform": sys.platform,
            "printers": [],
            "printerDetails": [],
            "defaultPrinter": "",
            "preferredThermalPrinter": "",
        }

    default_printer = ""
    printers: list[str] = []
    try:
        ps_cmd = "Get-Printer | Select-Object Name, Default, PrinterStatus, PortName | ConvertTo-Json -Compress"
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout.strip())
            items = raw if isinstance(raw, list) else [raw]
            details = []
            for item in items:
                name = str(item.get("Name") or "").strip()
                if not name or "(redirected" in name.lower():
                    continue
                is_def = bool(item.get("Default"))
                if is_def and not default_printer:
                    default_printer = name
                printers.append(name)
                details.append(
                    {
                        "name": name,
                        "isDefault": is_def,
                        "offline": str(item.get("PrinterStatus") or "").lower() == "offline",
                        "port": str(item.get("PortName") or ""),
                        "isRedirected": False,
                    }
                )
            preferred = next((p for p in printers if THERMAL_HINT_RE.search(p)), default_printer or (printers[0] if printers else ""))
            return {
                "platform": "win32",
                "printers": printers,
                "printerDetails": details,
                "defaultPrinter": default_printer,
                "preferredThermalPrinter": preferred,
            }
    except Exception:
        pass

    return {
        "platform": "win32",
        "printers": printers,
        "printerDetails": [],
        "defaultPrinter": default_printer,
        "preferredThermalPrinter": "",
    }


def resolve_target_printer(requested_printer: str | None = None) -> str:
    """Resolve requested printer name against installed OS printers or fallback to thermal/default."""
    clean_req = (requested_printer or "").strip()
    info = get_system_printers()
    printers: list[str] = info.get("printers") or []

    def _norm(val: str) -> str:
        return re.sub(r"[\s\-_]+", "", val or "").lower()

    if clean_req:
        exact = next((p for p in printers if p.lower() == clean_req.lower()), None)
        if exact:
            return exact
        norm_match = next((p for p in printers if _norm(p) == _norm(clean_req)), None)
        if norm_match:
            return norm_match
        base = re.sub(r"\s*\(redirected.*\)$", "", clean_req, flags=re.IGNORECASE).strip().lower()
        partial = next((p for p in printers if p.lower().startswith(base) or _norm(p).startswith(_norm(base))), None)
        if partial:
            return partial
        return clean_req

    return info.get("preferredThermalPrinter") or info.get("defaultPrinter") or (printers[0] if printers else "")


def set_default_printer(printer_name: str) -> str:
    clean = (printer_name or "").strip()
    if not clean:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "printerName wajib diisi."})
    if sys.platform != "win32":
        return clean
    subprocess.run(
        ["rundll32.exe", "printui.dll,PrintUIEntry", "/y", "/n", clean],
        capture_output=True,
        timeout=5,
        check=False,
    )
    return clean


def build_cash_drawer_hex(payload: dict[str, Any]) -> str:
    """Build ESC/POS cash drawer pulse hex sequence matching frontend settings."""
    if payload.get("commandHex"):
        return str(payload["commandHex"]).strip()
    settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else payload
    mode = str(settings.get("commandMode") or "rj11_4pin").lower()
    if mode == "custom_hex" and settings.get("customHex"):
        return str(settings["customHex"]).strip()
    on_ms = max(1, min(255, int(settings.get("pulseOnMs") or 120) // 2))
    off_ms = max(1, min(255, int(settings.get("pulseOffMs") or 240) // 2))
    if mode == "star":
        pin = int(settings.get("pulsePin") or 0)
        return f"1B07{pin:02X}{on_ms:02X}{off_ms:02X}"
    if mode in {"rj11_4pin", "both"}:
        return f"1B7000{on_ms:02X}{off_ms:02X}1B7001{on_ms:02X}{off_ms:02X}"
    pin = int(settings.get("pulsePin") or 0)
    return f"1B70{pin:02X}{on_ms:02X}{off_ms:02X}"


def _b64_json_utf8(value: Any) -> str:
    return base64.b64encode(json.dumps(value, ensure_ascii=False).encode("utf-8")).decode("ascii")


def send_raw_bytes_windows(printer_name: str, raw_bytes: bytes, doc_name: str = "POS Thermal Receipt") -> None:
    """Send raw ESC/POS bytes via winspool.drv on Windows using a temporary UTF-8 .ps1 script."""
    if sys.platform != "win32":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"success": False, "message": "Direct server printing hanya tersedia di host Windows; gunakan pos-print-agent di klien."},
        )
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Data ESC/POS printer kosong."})

    with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as tmp_bin:
        tmp_bin.write(raw_bytes)
        tmp_bin_path = tmp_bin.name

    cs_b64 = base64.b64encode(RAW_PRINTER_CSHARP.encode("utf-8")).decode("ascii")
    printer_b64 = _b64_json_utf8(printer_name)
    doc_b64 = _b64_json_utf8(doc_name or "POS Thermal Receipt")
    bin_b64 = _b64_json_utf8(tmp_bin_path)

    ps_lines = [
        '$ErrorActionPreference = "Stop"',
        f"$csCode = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{cs_b64}'))",
        "Add-Type -TypeDefinition $csCode",
        f"$printerName = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{printer_b64}')) | ConvertFrom-Json",
        f"$docName = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{doc_b64}')) | ConvertFrom-Json",
        f"$binPath = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{bin_b64}')) | ConvertFrom-Json",
        "$bytes = [System.IO.File]::ReadAllBytes([string]$binPath)",
        "[PosRawPrinter]::Send([string]$printerName, [byte[]]$bytes, [string]$docName)",
    ]

    with tempfile.NamedTemporaryFile(delete=False, suffix=".ps1", mode="wb") as tmp_ps1:
        tmp_ps1.write(b"\xef\xbb\xbf" + "\n".join(ps_lines).encode("utf-8"))
        tmp_ps1_path = tmp_ps1.name

    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", tmp_ps1_path],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if res.returncode != 0:
            err_detail = (res.stderr or res.stdout or "Unknown spooler error").strip()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"success": False, "message": f"Gagal mengirim RAW print ke printer '{printer_name}': {err_detail}"},
            )
    finally:
        Path(tmp_bin_path).unlink(missing_ok=True)
        Path(tmp_ps1_path).unlink(missing_ok=True)


def _sanitize_ascii(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value if value is not None else ""))
    stripped = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^\x20-\x7E]", " ", stripped)


def _format_rp(num: Any) -> str:
    try:
        val = int(round(float(num or 0)))
    except Exception:
        val = 0
    return f"{val:,}".replace(",", ".")


def _format_tanggal_id(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return datetime.now().strftime("%d/%m/%Y")
    m_ymd = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
    if m_ymd:
        return f"{m_ymd.group(3)}/{m_ymd.group(2)}/{m_ymd.group(1)}"
    m_dmy = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", raw)
    if m_dmy:
        return f"{int(m_dmy.group(1)):02d}/{int(m_dmy.group(2)):02d}/{m_dmy.group(3)}"
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.strftime("%d/%m/%Y")
    except Exception:
        return raw


def _wrap_text(text: Any, max_cols: int) -> list[str]:
    clean = _sanitize_ascii(text).strip()
    if not clean:
        return []
    lines: list[str] = []
    current = ""
    for word in clean.split():
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= max_cols:
            current += f" {word}"
        else:
            lines.append(current)
            current = word
        while len(current) > max_cols:
            lines.append(current[:max_cols])
            current = current[max_cols:]
    if current:
        lines.append(current)
    return lines


def _pair_line(left: Any, right: Any, max_cols: int) -> str:
    l_txt = _sanitize_ascii(left)
    r_txt = _sanitize_ascii(right)
    if len(l_txt) + 1 + len(r_txt) > max_cols:
        avail = max(4, max_cols - len(r_txt) - 1)
        return f"{l_txt[:avail]} {r_txt}"
    spaces = max(1, max_cols - len(l_txt) - len(r_txt))
    return f"{l_txt}{' ' * spaces}{r_txt}"


def _esc_align(align: str | None = "center") -> int:
    a = str(align or "center").strip().lower()
    if a == "left":
        return 0x00
    if a == "right":
        return 0x02
    return 0x01


def _hex_bytes_safe(hex_str: Any) -> bytes:
    clean = re.sub(r"[^0-9a-fA-F]", "", str(hex_str or ""))
    if not clean or len(clean) % 2 != 0:
        return b""
    try:
        return bytes.fromhex(clean)
    except ValueError:
        return b""


def build_thermal_receipt_bytes(
    db: Session | None,
    *,
    mode: str = "thermal",
    transaction_data: dict[str, Any] | None = None,
    template: dict[str, Any] | None = None,
    open_drawer: bool = False,
    drawer_settings: dict[str, Any] | None = None,
    receipt_raster_hex: str = "",
    logo_raster_hex: str = "",
    qr_raster_hex: str = "",
    barcode_raster_hex: str = "",
) -> bytes:
    """Build complete ESC/POS thermal receipt matching frontend/print-agent formatting."""
    tx = dict(transaction_data or {})
    merged_template: dict[str, Any] = {}

    if db is not None:
        nt_row = db.scalar(select(NotaTemplate).where(NotaTemplate.template_type == "thermal").limit(1))
        if nt_row is not None:
            raw_json = nt_row.settings_json
            if isinstance(raw_json, str):
                try:
                    raw_json = json.loads(raw_json)
                except Exception:
                    raw_json = {}
            if isinstance(raw_json, dict):
                merged_template.update(raw_json)
            if nt_row.paper_width:
                merged_template["paperWidth"] = nt_row.paper_width

    if isinstance(template, dict):
        merged_template.update(template)

    store_info = dict(tx.get("storeInfo") or {})
    if db is not None and (not store_info.get("nama_toko") or not store_info.get("alamat_toko")):
        setting_row = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
        if setting_row is not None:
            db_store = {
                "nama_toko": setting_row.nama_toko,
                "alamat_toko": setting_row.alamat_toko,
                "telepon_toko": setting_row.telepon_toko,
                "header_struk": setting_row.header_struk,
                "footer_struk": setting_row.footer_struk,
                "paper_size": setting_row.paper_size,
            }
            for k, v in store_info.items():
                if v not in (None, ""):
                    db_store[k] = v
            store_info = db_store

    paper_width_raw = merged_template.get("paperWidth") or store_info.get("paper_size") or 58
    paper_width_match = re.search(r"\d+", str(paper_width_raw))
    paper_width_mm = int(paper_width_match.group(0)) if paper_width_match else 58
    cols = 48 if paper_width_mm >= 80 else 32
    divider = "-" * cols
    double_divider = "=" * cols

    customer = tx.get("customer") if isinstance(tx.get("customer"), dict) else {}
    user = tx.get("user") if isinstance(tx.get("user"), dict) else {}
    items = tx.get("items") if isinstance(tx.get("items"), list) else []

    nama_toko = merged_template.get("storeName") or store_info.get("nama_toko") or "TOKO POS KASIR"
    alamat_toko = store_info.get("alamat_toko") or ""
    telepon_toko = store_info.get("telepon_toko") or ""
    header_struk = merged_template.get("headerText") or store_info.get("header_struk") or ""
    footer_struk = merged_template.get("footerText") or store_info.get("footer_struk") or "Barang yang sudah dibeli tidak dapat ditukar/dikembalikan"
    no_faktur = tx.get("no_faktur") or "KSR-0000"
    tanggal = _format_tanggal_id(tx.get("tanggal") or tx.get("created_at"))
    kasir_nama = user.get("name") or user.get("nama") or tx.get("nama_kasir") or "Kasir"
    pelanggan_nama = customer.get("nama") or tx.get("nama_pelanggan") or "Umum"
    metode_pembayaran = tx.get("metode_pembayaran") or "Tunai"
    status_pembayaran = str(tx.get("status_pembayaran") or "")
    is_cashbon = status_pembayaran.lower() == "cashbon" or "cashbon" in str(metode_pembayaran).lower()

    subtotal = float(tx.get("subtotal") or 0)
    diskon = float(tx.get("diskon") or 0)
    total_bayar = float(tx.get("total_bayar") or 0)
    jumlah_uang = float(tx.get("jumlah_uang") or 0)
    kembalian = float(tx.get("kembalian") or 0)

    chunks: list[bytes] = []

    def push_text(line: str = "") -> None:
        chunks.append((_sanitize_ascii(line) + "\n").encode("ascii", errors="replace"))

    feed_count = max(1, min(8, int(merged_template.get("feedLines") or 3)))

    if open_drawer:
        drawer_hex = build_cash_drawer_hex(drawer_settings or {})
        drawer_bytes = _hex_bytes_safe(drawer_hex)
        if drawer_bytes:
            chunks.append(drawer_bytes)

    chunks.append(b"\x1b\x40\x1b\x74\x00")

    receipt_raster_bytes = _hex_bytes_safe(receipt_raster_hex or merged_template.get("receiptRasterHex"))
    if receipt_raster_bytes:
        chunks.append(b"\x1b\x33\x00\x1b\x61\x01")
        chunks.append(receipt_raster_bytes)
        chunks.append(b"\x1b\x32\x1b\x61\x00")
        for _ in range(feed_count):
            push_text("")
        if merged_template.get("autoCut") is not False:
            chunks.append(b"\x1d\x56\x42\x00")
        return b"".join(chunks)

    def _emit_qr() -> None:
        qr_bytes = _hex_bytes_safe(qr_raster_hex or merged_template.get("qrRasterHex"))
        if merged_template.get("showQr") and qr_bytes:
            chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("qrAlign"))]))
            chunks.append(qr_bytes)
            chunks.append(b"\x0a\x1b\x61\x00")

    def _emit_barcode() -> None:
        barcode_bytes = _hex_bytes_safe(barcode_raster_hex or merged_template.get("barcodeRasterHex"))
        if merged_template.get("showBarcode") and barcode_bytes:
            chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("barcodeAlign"))]))
            chunks.append(barcode_bytes)
            chunks.append(b"\x0a\x1b\x61\x00")

    is_duplicate = bool(tx.get("isDuplicate")) or mode in {"duplicate_thermal", "duplicate"}
    if is_duplicate:
        chunks.append(b"\x1b\x61\x01\x1b\x45\x01")
        push_text("*** DUPLICATE ***")
        chunks.append(b"\x1b\x45\x00\x1b\x61\x00")

    logo_bytes = _hex_bytes_safe(logo_raster_hex or merged_template.get("logoRasterHex"))
    if merged_template.get("showLogo") is not False and logo_bytes:
        chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("logoPosition"))]))
        chunks.append(logo_bytes)
        chunks.append(b"\x0a\x1b\x61\x00")

    store_size = float(merged_template.get("storeNameFontSize") or 13)
    store_double_wh = store_size >= 14
    store_cols = max(12, cols // 2) if store_double_wh else cols
    store_bold = 0x01 if merged_template.get("storeNameBold") is not False else 0x00
    chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("storeNameAlign")), 0x1B, 0x45, store_bold, 0x1D, 0x21, 0x11 if store_double_wh else 0x01]))
    for line in _wrap_text(str(nama_toko).upper(), store_cols):
        push_text(line)
    chunks.append(b"\x1d\x21\x00\x1b\x45\x00")

    if merged_template.get("showStoreDetails") is not False:
        chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("storeDetailsAlign"))]))
        if alamat_toko:
            for line in _wrap_text(alamat_toko, cols):
                push_text(line)
        if telepon_toko:
            push_text(f"Telp: {_sanitize_ascii(telepon_toko)}")

    if merged_template.get("showHeader") is not False and header_struk:
        chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("headerAlign"))]))
        for line in _wrap_text(header_struk, cols):
            push_text(line)

    chunks.append(b"\x1b\x61\x00")
    push_text(divider)

    if merged_template.get("qrPosition") == "top":
        _emit_qr()

    if merged_template.get("showTransactionInfo") is not False:
        push_text(_pair_line(f"No: {no_faktur}", tanggal, cols))
    if merged_template.get("showCashier") is not False or merged_template.get("showCustomerInfo") is not False:
        left_meta = f"Kasir: {kasir_nama}" if merged_template.get("showCashier") is not False else ""
        right_meta = f"Plg: {pelanggan_nama}" if merged_template.get("showCustomerInfo") is not False else ""
        push_text(_pair_line(left_meta, right_meta, cols))
    if merged_template.get("showCustomerInfo") is not False and (is_cashbon or customer.get("alamat") or customer.get("telepon")):
        if customer.get("alamat") or is_cashbon:
            for line in _wrap_text(f"Alamat: {customer.get('alamat') or '-'}", cols):
                push_text(line)
        if customer.get("telepon") or is_cashbon:
            push_text(f"Telp: {_sanitize_ascii(customer.get('telepon') or '-')}")
    if merged_template.get("showPayment") is not False and metode_pembayaran:
        push_text(f"Metode: {_sanitize_ascii(metode_pembayaran)}")
    push_text(divider)

    for item in items:
        if not isinstance(item, dict):
            continue
        item_name = item.get("nama") or item.get("nama_barang") or "Barang"
        qty = float(item.get("qty") if item.get("qty") is not None else (item.get("jumlah") or 1))
        qty_str = str(int(qty)) if qty.is_integer() else f"{qty:g}"
        unit_label = f" {item.get('satuan') or 'PCS'}" if merged_template.get("showItemUnit") is not False else ""
        harga = float(item.get("harga_satuan") if item.get("harga_satuan") is not None else (item.get("harga") or 0))
        sub = float(item.get("subtotal") if item.get("subtotal") is not None else (item.get("total") or (qty * harga)))
        code_val = item.get("barcode") or item.get("kode_barang") or ""
        item_code = f"[{code_val}] " if merged_template.get("showItemCode") and code_val else ""
        chunks.append(b"\x1b\x45\x01")
        for line in _wrap_text(f"{item_code}{item_name}", cols):
            push_text(line)
        chunks.append(b"\x1b\x45\x00")
        push_text(_pair_line(f"  {qty_str}{unit_label} x {_format_rp(harga)}", f"Rp {_format_rp(sub)}", cols))

    push_text(divider)

    if merged_template.get("qrPosition") == "before_totals":
        _emit_qr()

    subtotal_label = tx.get("subtotal_label") or "Subtotal:"
    total_label = tx.get("total_label") or "TOTAL:"
    tender_label = tx.get("tender_label") or "Bayar:"
    change_label = tx.get("change_label") or "Kembali:"

    push_text(_pair_line(subtotal_label, f"Rp {_format_rp(subtotal)}", cols))
    if merged_template.get("showDiscount") is not False and diskon > 0:
        push_text(_pair_line("Diskon:", f"- Rp {_format_rp(diskon)}", cols))

    total_size = float(merged_template.get("totalFontSize") or 13)
    total_str = f"Rp {_format_rp(total_bayar)}"
    can_double_total_w = total_size >= 17 and len(f"{total_label} {total_str}") <= (cols // 2)
    total_size_byte = 0x11 if can_double_total_w else (0x01 if total_size >= 12 else 0x00)
    total_cols = max(12, cols // 2) if can_double_total_w else cols
    chunks.append(bytes([0x1B, 0x45, 0x01, 0x1D, 0x21, total_size_byte]))
    push_text(_pair_line(total_label, total_str, total_cols))
    chunks.append(b"\x1d\x21\x00\x1b\x45\x00")

    if merged_template.get("showTender") is not False:
        push_text(_pair_line(tender_label, f"Rp {_format_rp(jumlah_uang)}", cols))
        if not tx.get("hide_change"):
            push_text(_pair_line(change_label, f"Rp {_format_rp(kembalian)}", cols))

    if tx.get("keterangan"):
        push_text(divider)
        for line in _wrap_text(f"Ket: {tx['keterangan']}", cols):
            push_text(line)
    push_text(double_divider)

    if merged_template.get("qrPosition") == "before_footer":
        _emit_qr()
    if merged_template.get("barcodePosition") == "before_footer":
        _emit_barcode()

    if merged_template.get("showFooter") is not False:
        chunks.append(bytes([0x1B, 0x61, _esc_align(merged_template.get("footerAlign"))]))
        chunks.append(b"\x1b\x45\x01")
        push_text("*** TERIMA KASIH ***")
        chunks.append(b"\x1b\x45\x00")
        if footer_struk:
            for line in _wrap_text(footer_struk, cols):
                push_text(line)
        chunks.append(b"\x1b\x61\x00")

    if (merged_template.get("barcodePosition") or "bottom") == "bottom":
        _emit_barcode()
    if (merged_template.get("qrPosition") or "bottom") == "bottom":
        _emit_qr()

    if is_cashbon:
        chunks.append(b"\x1b\x61\x01\x1b\x45\x01")
        push_text("*** CASHBON ***")
        push_text("STATUS PEMBAYARAN: CASHBON")
        chunks.append(b"\x1b\x45\x00\x1b\x61\x00")

    for _ in range(feed_count):
        push_text("")
    if merged_template.get("autoCut") is not False:
        chunks.append(b"\x1d\x56\x42\x00")

    return b"".join(chunks)


async def send_whatsapp_fonnte(db: Session, *, target_phone: str, message: str, token_override: str | None = None) -> dict[str, Any]:
    from app.modules.whatsapp_bot.gateway_config import get_wa_gateway_config

    phone = re.sub(r"[^0-9+]", "", (target_phone or "").strip())
    if not phone or not (message or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Nomor WhatsApp dan pesan wajib diisi."})

    gw_cfg = get_wa_gateway_config()
    if gw_cfg.get("mode") == "local" and not (token_override or "").strip():
        local_url = gw_cfg.get("local_url", "http://127.0.0.1:5200").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{local_url}/send",
                    json={"target": phone, "message": message},
                )
                data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"raw": resp.text}
        except httpx.ConnectError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"success": False, "message": f"Server WhatsApp Lokal ({local_url}) belum berjalan. Jalankan pos-wa-gateway\\start-wa-gateway.bat terlebih dahulu."},
            )
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("ok") is False):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"success": False, "message": (data.get("message") if isinstance(data, dict) else None) or "Gagal mengirim pesan via Server WhatsApp Lokal."},
            )
        return data

    token = (token_override or "").strip()
    if not token:
        setting = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
        token = (setting.fonnte_token or "").strip() if setting else ""
    if not token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": "Token Fonnte belum dikonfigurasi."})

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.fonnte.com/send",
            headers={"Authorization": token},
            data={"target": phone, "message": message},
        )
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"raw": resp.text}
    if resp.status_code >= 400 or (isinstance(data, dict) and data.get("status") is False):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"success": False, "message": data.get("reason") or "Gagal mengirim pesan WhatsApp via Fonnte."})
    return data
