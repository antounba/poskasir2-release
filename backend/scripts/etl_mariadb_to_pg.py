"""Idempotent ETL migration from MariaDB (poskasir_dev) to PostgreSQL (poskasir_v2).

Stages:
1. EXTRACT (read-only session on MariaDB)
2. TRANSFORM (type normalization, timezone Asia/Jakarta, JSONB, branch_id=1, orphan check)
3. LOAD (single PostgreSQL transaction preserving legacy IDs + resetting sequences)
4. VALIDATE (row counts, monetary totals, invoice set, per-product stock balances, sequences)
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import urllib.parse
from typing import Any

import psycopg
import pymysql
from pymysql.cursors import DictCursor
from sqlalchemy import Boolean, Date, DateTime, Integer, JSON, Numeric, delete, select, text
from sqlalchemy.dialects.postgresql import JSONB

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import Base, create_db_engine  # noqa: E402
import app.models  # noqa: F401,E402

WIB_TZ = timezone(timedelta(hours=7))

SOURCE_TABLES = [
    "app_license",
    "app_update_config",
    "barcode_templates",
    "brands",
    "cashbon_payments",
    "categories",
    "customers",
    "deposit",
    "item_prices",
    "item_products",
    "item_units",
    "nota_template",
    "products",
    "purchase_details",
    "purchases",
    "qris_accounts",
    "qris_dana_notifications",
    "qris_notif_settings",
    "qris_tarik_history",
    "sale_details",
    "sales",
    "settings",
    "stock_cards",
    "stock_opnames",
    "suppliers",
    "telegram_bot_settings",
    "units",
    "users",
    "whatsapp_bot_settings",
]

BRANCH_SCOPED_TABLES = {
    "users",
    "settings",
    "stock_cards",
    "stock_opnames",
    "sales",
    "purchases",
    "cashbon_payments",
    "deposit",
    "qris_accounts",
    "qris_tarik_history",
}

DEFAULT_NOT_NULL: dict[tuple[str, str], Any] = {
    ("users", "role"): "kasir",
    ("settings", "nama_toko"): "POS Cashbon System",
    ("settings", "auto_print_struk"): True,
    ("settings", "auto_backup"): False,
    ("settings", "min_profit_percent"): Decimal("2.00"),
    ("settings", "google_drive_auto_backup"): False,
    ("customers", "level_harga"): "level_1",
    ("customers", "limit_cashbon"): Decimal("0.00"),
    ("item_products", "tipe_item"): "Barang",
    ("item_products", "hpp_system"): "FIFO",
    ("item_products", "pajak_include"): 0,
    ("item_products", "status_jual"): "Masih dijual",
    ("item_products", "stok_minimal"): 5,
    ("item_products", "is_serial"): False,
    ("item_units", "konversi"): 1,
    ("item_units", "harga_pokok"): Decimal("0.00"),
    ("item_units", "is_default_unit"): 0,
    ("item_prices", "tipe_harga"): "Satu Harga",
    ("item_prices", "margin_persen"): Decimal("0.00"),
    ("item_prices", "min_qty"): 1,
    ("products", "jenis"): "barang",
    ("products", "harga_beli"): Decimal("0.00"),
    ("products", "stok"): 0,
    ("products", "stok_minimal"): 5,
    ("stock_cards", "qty_masuk"): 0,
    ("stock_cards", "qty_keluar"): 0,
    ("stock_cards", "saldo_stok"): 0,
    ("sales", "subtotal"): Decimal("0.00"),
    ("sales", "diskon"): Decimal("0.00"),
    ("sales", "total_bayar"): Decimal("0.00"),
    ("sales", "jumlah_uang"): Decimal("0.00"),
    ("sales", "kembalian"): Decimal("0.00"),
    ("sales", "metode_pembayaran"): "Tunai",
    ("sales", "print_mode"): "thermal",
    ("sales", "status_pembayaran"): "Lunas",
    ("sale_details", "harga_satuan"): Decimal("0.00"),
    ("sale_details", "konversi"): 1,
    ("purchase_details", "unit"): "Pcs",
    ("deposit", "tipe"): "TOPUP",
    ("deposit", "nominal"): Decimal("0.00"),
    ("qris_tarik_history", "wa_sent"): False,
    ("qris_dana_notifications", "verified_signature"): False,
}


def parse_env_file(path: Path) -> dict[str, str]:
    """Read key=value pairs from a .env file without logging values."""
    if not path.exists():
        raise FileNotFoundError(f"Env file tidak ditemukan: {path}")
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        result[k.strip()] = v.strip().strip('"').strip("'")
    return result


def open_mariadb_readonly(
    source_env: Path,
    *,
    allow_production_source: bool = False,
    confirm_production_etl: bool = False,
) -> tuple[pymysql.Connection, str]:
    """Open strictly read-only MariaDB connection (defaults to poskasir_dev unless double-confirmed)."""
    env = parse_env_file(source_env)
    db_name = env.get("DB_NAME", "")
    if db_name != "poskasir_dev":
        if not (allow_production_source and confirm_production_etl):
            raise RuntimeError(
                f"Keamanan: sumber DB bukan 'poskasir_dev' ('{db_name}'). "
                "Untuk migrasi sumber production, wajib menyertakan --allow-production-source DAN --confirm-production-etl."
            )
    conn = pymysql.connect(
        host=env.get("DB_HOST") or "127.0.0.1",
        port=int(env.get("DB_PORT") or 3306),
        user=env["DB_USER"],
        password=env["DB_PASSWORD"],
        database=db_name,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
    )
    with conn.cursor() as cur:
        cur.execute("SET SESSION TRANSACTION READ ONLY")
    return conn, db_name


def extract_mariadb_data(conn: pymysql.Connection, menu_access_path: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Extract all 29 source tables and menu-access.json."""
    extracted: dict[str, list[dict[str, Any]]] = {}
    with conn.cursor() as cur:
        for table in SOURCE_TABLES:
            cur.execute(f"SELECT * FROM `{table}`")
            extracted[table] = list(cur.fetchall())

    menu_access: dict[str, Any] = {}
    if menu_access_path.exists():
        menu_access = json.loads(menu_access_path.read_text(encoding="utf-8"))
    return extracted, menu_access


def _coerce_value(table_name: str, col, raw: Any) -> Any:
    if raw is None:
        return DEFAULT_NOT_NULL.get((table_name, col.name))

    col_type = col.type
    if isinstance(col_type, Boolean):
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float, Decimal)):
            return bool(int(raw))
        return str(raw).strip().lower() in {"1", "true", "yes"}

    if isinstance(col_type, Numeric):
        return Decimal(str(raw))

    if isinstance(col_type, Integer):
        return int(raw)

    if isinstance(col_type, DateTime):
        if isinstance(raw, datetime):
            if raw.year <= 1:
                return None
            return raw if raw.tzinfo else raw.replace(tzinfo=WIB_TZ)
        if isinstance(raw, date):
            return datetime.combine(raw, datetime.min.time(), tzinfo=WIB_TZ)
        text_val = str(raw).strip()
        if not text_val or text_val.startswith("0000-00-00"):
            return None
        dt = datetime.fromisoformat(text_val.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=WIB_TZ)

    if isinstance(col_type, Date):
        if isinstance(raw, datetime):
            return raw.date()
        if isinstance(raw, date):
            return raw
        text_val = str(raw).strip()
        if not text_val or text_val.startswith("0000-00-00"):
            return None
        return date.fromisoformat(text_val[:10])

    if isinstance(col_type, (JSON, JSONB)) or hasattr(col_type, "impl"):
        if isinstance(raw, (dict, list)):
            return raw
        if isinstance(raw, str):
            val: Any = raw.strip()
            if not val:
                return {} if col.name == "settings_json" else []
            try:
                while isinstance(val, str):
                    val = json.loads(val)
                return val
            except json.JSONDecodeError:
                return {"raw": raw}
        return raw

    return raw


def _detect_orphans(transformed: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Check referential integrity across extracted rows before PostgreSQL insert."""
    id_sets = {
        tbl: {r["id"] for r in rows if "id" in r}
        for tbl, rows in transformed.items()
    }
    checks = [
        ("users", "branch_id", "branches"),
        ("item_units", "product_id", "item_products"),
        ("item_prices", "product_id", "item_products"),
        ("stock_cards", "product_id", "item_products"),
        ("stock_opnames", "product_id", "item_products"),
        ("stock_opnames", "user_id", "users"),
        ("sales", "user_id", "users"),
        ("sales", "customer_id", "customers"),
        ("sale_details", "sale_id", "sales"),
        ("sale_details", "product_id", "item_products"),
        ("purchases", "supplier_id", "suppliers"),
        ("purchase_details", "purchase_id", "purchases"),
        ("purchase_details", "product_id", "item_products"),
        ("cashbon_payments", "sale_id", "sales"),
        ("cashbon_payments", "customer_id", "customers"),
        ("deposit", "customer_id", "customers"),
        ("qris_tarik_history", "qris_account_id", "qris_accounts"),
    ]
    issues: list[str] = []
    for child, fk_col, parent in checks:
        valid_parents = id_sets.get(parent, set())
        for row in transformed.get(child, []):
            fk_val = row.get(fk_col)
            if fk_val is not None and fk_val not in valid_parents:
                issues.append(f"{child}.id={row.get('id')} has orphan {fk_col}={fk_val} -> {parent}")
    return issues


def transform_data(
    extracted: dict[str, list[dict[str, Any]]],
    menu_access: dict[str, Any],
) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Transform MariaDB rows into PostgreSQL ORM-compatible dictionaries."""
    now = datetime.now(WIB_TZ)
    table_map = {t.name: t for t in Base.metadata.sorted_tables}
    transformed: dict[str, list[dict[str, Any]]] = {
        "branches": [
            {
                "id": 1,
                "code": "PUSAT",
                "name": "Cabang Pusat",
                "address": None,
                "phone": None,
                "is_active": True,
                "is_default": True,
                "created_at": now,
                "updated_at": now,
            }
        ],
        "menu_access": [
            {
                "menu_key": str(k),
                "enabled": bool((v or {}).get("enabled", True)),
                "require_admin_password": bool((v or {}).get("requireAdminPassword", False)),
                "updated_at": now,
            }
            for k, v in menu_access.items()
        ],
        "audit_logs": [],
        "offline_sync_logs": [],
    }

    for tbl_name, rows in extracted.items():
        sqla_tbl = table_map.get(tbl_name)
        if sqla_tbl is None:
            continue
        col_map = {c.name: c for c in sqla_tbl.columns}
        out_rows: list[dict[str, Any]] = []
        for raw_row in rows:
            item: dict[str, Any] = {}
            for col_name, col in col_map.items():
                if col_name == "branch_id" and tbl_name in BRANCH_SCOPED_TABLES and col_name not in raw_row:
                    item[col_name] = 1
                elif col_name in raw_row:
                    val = _coerce_value(tbl_name, col, raw_row[col_name])
                    if val is None and not col.nullable and col_name in {"created_at", "updated_at", "tanggal", "tanggal_bayar"}:
                        val = now
                    item[col_name] = val
                elif not col.nullable:
                    if col_name in {"created_at", "updated_at"}:
                        item[col_name] = now
                    elif (tbl_name, col_name) in DEFAULT_NOT_NULL:
                        item[col_name] = DEFAULT_NOT_NULL[(tbl_name, col_name)]
            if tbl_name == "sale_details":
                item.setdefault("konversi", 1)
            out_rows.append(item)
        transformed[tbl_name] = out_rows

    orphans = _detect_orphans(transformed)
    return transformed, orphans


def load_into_postgresql(pg_url: str, transformed: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Load transformed rows transactionally into PostgreSQL, preserving legacy IDs and resetting sequences."""
    engine = create_db_engine(pg_url)
    reset_tables: list[str] = []
    with engine.begin() as conn:
        for tbl in reversed(Base.metadata.sorted_tables):
            conn.execute(delete(tbl))

        for tbl in Base.metadata.sorted_tables:
            rows = transformed.get(tbl.name) or []
            if rows:
                conn.execute(tbl.insert(), rows)
            if "id" in tbl.c:
                conn.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{tbl.name}', 'id'), COALESCE((SELECT MAX(id) FROM {tbl.name}), 1), true)"
                    )
                )
                reset_tables.append(tbl.name)
    engine.dispose()
    return reset_tables


def _pg_psycopg_params(pg_url: str) -> dict[str, Any]:
    parsed = urllib.parse.urlparse(pg_url.replace("postgresql+psycopg://", "postgresql://"))
    return {
        "host": parsed.hostname or "127.0.0.1",
        "port": parsed.port or 5432,
        "user": parsed.username or "postgres",
        "password": parsed.password or "",
        "dbname": (parsed.path or "/poskasir_v2").lstrip("/"),
    }


def validate_migration(
    maria_conn: pymysql.Connection,
    pg_url: str,
    menu_access_count: int,
) -> tuple[bool, dict[str, Any]]:
    """Cross-check counts, monetary totals, invoices, stock balances, branch_id, and sequences."""
    pg_params = _pg_psycopg_params(pg_url)
    checks: list[dict[str, Any]] = []
    table_counts: list[dict[str, Any]] = []

    with maria_conn.cursor() as mcur, psycopg.connect(**pg_params) as pconn:
        # 1. Row counts per table
        for tbl in SOURCE_TABLES:
            mcur.execute(f"SELECT COUNT(*) AS c FROM `{tbl}`")
            mc = int(mcur.fetchone()["c"])
            pc = int(pconn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
            table_counts.append({"table": tbl, "mariadb": mc, "postgresql": pc, "match": mc == pc})

        br_cnt = int(pconn.execute("SELECT COUNT(*) FROM branches").fetchone()[0])
        ma_cnt = int(pconn.execute("SELECT COUNT(*) FROM menu_access").fetchone()[0])
        table_counts.append({"table": "branches", "mariadb": 1, "postgresql": br_cnt, "match": br_cnt == 1})
        table_counts.append({"table": "menu_access", "mariadb": menu_access_count, "postgresql": ma_cnt, "match": ma_cnt == menu_access_count})
        checks.append({"name": "Row Counts (31 Tables)", "passed": all(r["match"] for r in table_counts)})

        # 2. Sales totals & invoice set
        mcur.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(subtotal),0) AS sub, COALESCE(SUM(diskon),0) AS disc, "
            "COALESCE(SUM(total_bayar),0) AS tot, COALESCE(SUM(jumlah_uang),0) AS paid FROM sales"
        )
        ms = mcur.fetchone()
        ps = pconn.execute(
            "SELECT COUNT(*), COALESCE(SUM(subtotal),0), COALESCE(SUM(diskon),0), "
            "COALESCE(SUM(total_bayar),0), COALESCE(SUM(jumlah_uang),0) FROM sales"
        ).fetchone()
        sales_match = (
            int(ms["cnt"]) == int(ps[0])
            and Decimal(str(ms["sub"])) == Decimal(str(ps[1]))
            and Decimal(str(ms["disc"])) == Decimal(str(ps[2]))
            and Decimal(str(ms["tot"])) == Decimal(str(ps[3]))
            and Decimal(str(ms["paid"])) == Decimal(str(ps[4]))
        )
        checks.append(
            {
                "name": "Sales Totals & Payment Sums",
                "passed": sales_match,
                "detail": f"cnt={ps[0]}, total_bayar={ps[3]}, jumlah_uang={ps[4]}",
            }
        )

        # 3. Exact invoice number set
        mcur.execute("SELECT no_faktur FROM sales ORDER BY id")
        m_inv = {r["no_faktur"] for r in mcur.fetchall()}
        p_inv = {r[0] for r in pconn.execute("SELECT no_faktur FROM sales").fetchall()}
        checks.append({"name": "Invoice Numbers Exact Match", "passed": m_inv == p_inv, "detail": f"{len(p_inv)} invoices"})

        # 4. Cashbon & Deposit totals
        mcur.execute("SELECT COALESCE(SUM(jumlah_bayar),0) AS s FROM cashbon_payments")
        m_cb = Decimal(str(mcur.fetchone()["s"]))
        p_cb = Decimal(str(pconn.execute("SELECT COALESCE(SUM(jumlah_bayar),0) FROM cashbon_payments").fetchone()[0]))
        mcur.execute("SELECT COALESCE(SUM(nominal),0) AS s FROM deposit")
        m_dep = Decimal(str(mcur.fetchone()["s"]))
        p_dep = Decimal(str(pconn.execute("SELECT COALESCE(SUM(nominal),0) FROM deposit").fetchone()[0]))
        checks.append({"name": "Cashbon & Deposit Totals", "passed": (m_cb == p_cb and m_dep == p_dep), "detail": f"cashbon={p_cb}, deposit={p_dep}"})

        # 5. Per-product latest stock balance exact match
        mcur.execute(
            "SELECT sc.product_id, sc.saldo_stok FROM stock_cards sc "
            "INNER JOIN (SELECT product_id, MAX(id) AS max_id FROM stock_cards GROUP BY product_id) latest "
            "ON sc.id = latest.max_id"
        )
        m_stock = {int(r["product_id"]): int(r["saldo_stok"] or 0) for r in mcur.fetchall()}
        p_stock_rows = pconn.execute(
            "SELECT sc.product_id, sc.saldo_stok FROM stock_cards sc "
            "INNER JOIN (SELECT product_id, MAX(id) AS max_id FROM stock_cards GROUP BY product_id) latest "
            "ON sc.id = latest.max_id"
        ).fetchall()
        p_stock = {int(pid): int(saldo or 0) for pid, saldo in p_stock_rows}
        checks.append(
            {
                "name": "Per-Product Stock Balances Exact Match",
                "passed": m_stock == p_stock,
                "detail": f"{len(p_stock)} products with stock ledger",
            }
        )

        # 6. Branch scoping check (all branch_id == 1)
        branch_ok = True
        for btbl in sorted(BRANCH_SCOPED_TABLES):
            bad = int(pconn.execute(f"SELECT COUNT(*) FROM {btbl} WHERE branch_id IS NULL OR branch_id <> 1").fetchone()[0])
            if bad > 0:
                branch_ok = False
        checks.append({"name": "Multi-Branch Default Scoping (branch_id=1)", "passed": branch_ok, "detail": f"{len(BRANCH_SCOPED_TABLES)} tables"})

        # 7. Sequence alignment check
        seq_ok = True
        for tbl in Base.metadata.sorted_tables:
            if "id" not in tbl.c:
                continue
            max_id = pconn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {tbl.name}").fetchone()[0]
            seq_val = pconn.execute(f"SELECT last_value FROM {tbl.name}_id_seq").fetchone()[0]
            if int(seq_val) < int(max_id):
                seq_ok = False
        checks.append({"name": "PostgreSQL Identity Sequences >= MAX(id)", "passed": seq_ok, "detail": "All id sequences synchronized"})

    all_passed = all(c["passed"] for c in checks)
    return all_passed, {"table_counts": table_counts, "checks": checks}


def write_validation_report(
    report_path: Path,
    summary: dict[str, Any],
    orphans: list[str],
    all_passed: bool,
    *,
    source_db_name: str = "poskasir_dev",
    target_db_name: str = "poskasir_v2",
) -> None:
    """Write secret-free ETL validation Markdown report."""
    now_str = datetime.now(WIB_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")
    lines = [
        f"# Laporan Validasi Migrasi ETL — MariaDB (`{source_db_name}`) → PostgreSQL (`{target_db_name}`)",
        "",
        f"- **Waktu Eksekusi:** {now_str}",
        f"- **Sumber MariaDB (Read-Only):** `{source_db_name}`",
        f"- **Target PostgreSQL:** `{target_db_name}`",
        f"- **Status Keseluruhan:** {'PASS (100% COCOK)' if all_passed else 'FAILED'}",
        f"- **Orphan Foreign Key Terdeteksi:** {len(orphans)}",
        "",
        "## 1. Hasil Pemeriksaan Integritas & Saldo",
        "",
        "| Pemeriksaan | Status | Detail |",
        "|---|---|---|",
    ]
    for chk in summary["checks"]:
        status_txt = "PASS" if chk["passed"] else "FAIL"
        lines.append(f"| {chk['name']} | {status_txt} | {chk.get('detail', '-')} |")

    lines.extend(
        [
            "",
            "## 2. Perbandingan Jumlah Baris per Tabel",
            "",
            f"| No | Nama Tabel | MariaDB (`{source_db_name}`) | PostgreSQL (`{target_db_name}`) | Status |",
            "|---|---|---|---|---|",
        ]
    )
    for idx, row in enumerate(summary["table_counts"], start=1):
        st = "MATCH" if row["match"] else "MISMATCH"
        lines.append(f"| {idx} | `{row['table']}` | {row['mariadb']} | {row['postgresql']} | {st} |")

    if orphans:
        lines.extend(["", "## 3. Peringatan Orphan Foreign Key", ""])
        lines.extend(f"- {issue}" for issue in orphans)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="ETL MariaDB poskasir_dev -> PostgreSQL poskasir_v2")
    parser.add_argument("--source-env", type=Path, default=Path(r"D:\laragon\www\poskasir_dev\pos-backend\.env"))
    parser.add_argument("--target-env", type=Path, default=BACKEND_DIR / ".env")
    parser.add_argument("--report", type=Path, default=REPO_ROOT / "docs" / "ETL_VALIDATION_REPORT.md")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument(
        "--allow-production-source",
        action="store_true",
        help="Izinkan sumber DB selain poskasir_dev (wajib dipasangkan dengan --confirm-production-etl).",
    )
    parser.add_argument(
        "--confirm-production-etl",
        action="store_true",
        help="Konfirmasi eksplisit eksekusi ETL terhadap database production (tetap read-only pada MariaDB).",
    )
    args = parser.parse_args()

    target_env = parse_env_file(args.target_env)
    pg_url = target_env["DATABASE_URL"]
    target_db_name = urllib.parse.urlparse(pg_url).path.lstrip("/") or "poskasir_v2"
    menu_access_path = args.source_env.parent / "data" / "menu-access.json"

    maria_conn, db_name = open_mariadb_readonly(
        args.source_env,
        allow_production_source=args.allow_production_source,
        confirm_production_etl=args.confirm_production_etl,
    )
    try:
        extracted, menu_access = extract_mariadb_data(maria_conn, menu_access_path)
        transformed, orphans = transform_data(extracted, menu_access)
        if orphans:
            print(f"ORPHAN_FK_COUNT={len(orphans)}")
            for issue in orphans:
                print("ORPHAN:", issue)
            return 2

        if args.dry_run:
            total_rows = sum(len(v) for v in transformed.values())
            print(f"DRY_RUN_OK source={db_name} tables={len(transformed)} total_rows={total_rows}")
            return 0

        if not args.validate_only:
            load_into_postgresql(pg_url, transformed)

        all_passed, summary = validate_migration(maria_conn, pg_url, len(menu_access))
        write_validation_report(
            args.report,
            summary,
            orphans,
            all_passed,
            source_db_name=db_name,
            target_db_name=target_db_name,
        )
        for chk in summary["checks"]:
            print(f"CHECK [{ 'PASS' if chk['passed'] else 'FAIL' }] {chk['name']}: {chk.get('detail', '')}")
        print(f"ETL_OVERALL={'PASS' if all_passed else 'FAIL'}")
        return 0 if all_passed else 1
    finally:
        maria_conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
