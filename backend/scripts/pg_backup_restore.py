"""Portable PostgreSQL backup, checksum verify, and transactional restore CLI for POSKasir V2."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse, urlunparse
import uuid

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, create_engine, func, select, text  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402
from sqlalchemy.sql.sqltypes import JSON  # noqa: E402

import app.models  # noqa: E402, F401
from app.core.database import Base  # noqa: E402


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _resolve_database_url(cli_url: str | None = None, target_db: str | None = None) -> str:
    url = (cli_url or os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        env_map = _parse_env_file(BACKEND_DIR / ".env")
        url = env_map.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL tidak ditemukan di environment maupun backend/.env")
    if url.startswith("postgresql://") and "+psycopg" not in url:
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    if target_db:
        parsed = urlparse(url)
        url = urlunparse(parsed._replace(path=f"/{target_db}"))
    return url


def _safe_db_label(url: str) -> str:
    parsed = urlparse(url)
    return (parsed.path or "/poskasir_v2").lstrip("/") or "poskasir_v2"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _write_sha256_sidecar(backup_path: Path) -> Path:
    digest = _sha256_file(backup_path)
    sidecar = Path(f"{backup_path}.sha256")
    sidecar.write_text(f"{digest}  {backup_path.name}\n", encoding="utf-8")
    return sidecar


def _verify_sha256_sidecar(backup_path: Path) -> str:
    sidecar = Path(f"{backup_path}.sha256")
    if not sidecar.is_file():
        return "NO_SIDECAR"
    expected = sidecar.read_text(encoding="utf-8").strip().split()[0].lower()
    actual = _sha256_file(backup_path).lower()
    if actual != expected:
        raise RuntimeError(f"Checksum SHA-256 tidak cocok untuk {backup_path.name}")
    return "PASS"


def _serialize_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val


def _deserialize_value(val: Any, col_type: Any) -> Any:
    if val is None:
        return None
    if isinstance(col_type, (JSON, JSONB)):
        if isinstance(val, str):
            try:
                return json.loads(val)
            except Exception:
                return val
        return val
    if isinstance(col_type, DateTime):
        if isinstance(val, str):
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        return val
    if isinstance(col_type, Date):
        if isinstance(val, str):
            return date.fromisoformat(val[:10])
        return val
    if isinstance(col_type, Numeric):
        return Decimal(str(val))
    if isinstance(col_type, Boolean):
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in {"1", "true", "yes"}
    if isinstance(col_type, Integer):
        return int(val)
    return val


def _prune_old_backups(output_dir: Path, keep: int) -> None:
    if keep <= 0:
        return
    backups = sorted(
        [
            p
            for p in output_dir.iterdir()
            if p.is_file() and (p.name.endswith(".json.gz") or p.name.endswith(".dump"))
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in backups[keep:]:
        stale.unlink(missing_ok=True)
        Path(f"{stale}.sha256").unlink(missing_ok=True)


def _pg_dump_env_and_args(sa_url: str) -> tuple[dict[str, str], list[str]]:
    parsed = urlparse(sa_url.replace("postgresql+psycopg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.password:
        env["PGPASSWORD"] = parsed.password
    args = [
        "-h",
        parsed.hostname or "127.0.0.1",
        "-p",
        str(parsed.port or 5432),
        "-U",
        parsed.username or "postgres",
        "-d",
        _safe_db_label(sa_url),
    ]
    return env, args


def cmd_backup(args: argparse.Namespace) -> int:
    db_url = _resolve_database_url(args.database_url, args.target_db)
    db_name = _safe_db_label(db_url)
    output_dir = Path(args.output_dir)
    if not output_dir.is_absolute():
        output_dir = BACKEND_DIR / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    mode = args.mode
    if mode == "auto":
        mode = "pg_dump" if shutil.which("pg_dump") else "json"

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    if mode == "pg_dump":
        if not shutil.which("pg_dump"):
            raise RuntimeError("Binary pg_dump tidak tersedia di PATH; gunakan --mode json atau auto.")
        out_path = output_dir / f"pg-{db_name}-{stamp}.dump"
        pg_env, conn_args = _pg_dump_env_and_args(db_url)
        res = subprocess.run(
            ["pg_dump", *conn_args, "-Fc", "-f", str(out_path)],
            env=pg_env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"pg_dump gagal: {res.stderr.strip()}")
        _write_sha256_sidecar(out_path)
        _prune_old_backups(output_dir, args.keep)
        print(f"BACKUP_OK mode=pg_dump db={db_name} path={out_path}")
        return 0

    out_path = output_dir / f"pg-{db_name}-{stamp}.json.gz"
    engine = create_engine(db_url, pool_pre_ping=True)
    tables_payload: dict[str, list[dict[str, Any]]] = {}
    table_counts: dict[str, int] = {}
    total_rows = 0

    try:
        with engine.connect() as conn:
            for table in Base.metadata.sorted_tables:
                rows_iter = conn.execute(select(table)).mappings().all()
                serialized_rows = [{k: _serialize_value(v) for k, v in dict(row).items()} for row in rows_iter]
                tables_payload[table.name] = serialized_rows
                table_counts[table.name] = len(serialized_rows)
                total_rows += len(serialized_rows)
    finally:
        engine.dispose()

    snapshot = {
        "format": "poskasir-pg-json-v2",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "database": db_name,
        "table_order": [t.name for t in Base.metadata.sorted_tables],
        "table_counts": table_counts,
        "tables": tables_payload,
    }
    with gzip.open(out_path, "wt", encoding="utf-8") as gz:
        json.dump(snapshot, gz, ensure_ascii=False)

    _write_sha256_sidecar(out_path)
    _prune_old_backups(output_dir, args.keep)
    print(f"BACKUP_OK mode=json db={db_name} tables={len(table_counts)} total_rows={total_rows} path={out_path}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    backup_path = Path(args.backup_path)
    if not backup_path.is_file():
        raise FileNotFoundError(f"File backup tidak ditemukan: {backup_path}")

    checksum_status = _verify_sha256_sidecar(backup_path)

    if backup_path.name.endswith(".dump"):
        if not shutil.which("pg_restore"):
            raise RuntimeError("pg_restore tidak tersedia untuk memverifikasi file .dump")
        res = subprocess.run(["pg_restore", "--list", str(backup_path)], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Verifikasi pg_restore gagal: {res.stderr.strip()}")
        print(f"VERIFY_OK mode=pg_dump sha256={checksum_status} path={backup_path}")
        return 0

    with gzip.open(backup_path, "rt", encoding="utf-8") as gz:
        snapshot = json.load(gz)

    if snapshot.get("format") != "poskasir-pg-json-v2":
        raise RuntimeError("Format backup JSON tidak dikenali.")

    counts = snapshot.get("table_counts") or {}
    tables = snapshot.get("tables") or {}
    total_rows = 0
    for tbl_name, expected_cnt in counts.items():
        actual_rows = tables.get(tbl_name)
        if not isinstance(actual_rows, list) or len(actual_rows) != int(expected_cnt):
            raise RuntimeError(f"Jumlah baris tidak konsisten pada tabel {tbl_name}")
        total_rows += int(expected_cnt)

    print(f"VERIFY_OK mode=json tables={len(counts)} total_rows={total_rows} sha256={checksum_status} path={backup_path}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    if not args.confirm_restore:
        print("ERROR: --confirm-restore wajib disertakan untuk menjalankan restore destruktif.", file=sys.stderr)
        return 2

    backup_path = Path(args.backup_path)
    if not backup_path.is_file():
        raise FileNotFoundError(f"File backup tidak ditemukan: {backup_path}")

    checksum_status = _verify_sha256_sidecar(backup_path)
    db_url = _resolve_database_url(args.database_url, args.target_db)
    db_name = _safe_db_label(db_url)

    if backup_path.name.endswith(".dump"):
        if not shutil.which("pg_restore"):
            raise RuntimeError("pg_restore tidak tersedia untuk me-restore file .dump")
        pg_env, conn_args = _pg_dump_env_and_args(db_url)
        res = subprocess.run(
            ["pg_restore", *conn_args, "--clean", "--if-exists", "--no-owner", str(backup_path)],
            env=pg_env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"pg_restore gagal: {res.stderr.strip()}")
        print(f"RESTORE_OK mode=pg_dump db={db_name} sha256={checksum_status}")
        return 0

    with gzip.open(backup_path, "rt", encoding="utf-8") as gz:
        snapshot = json.load(gz)

    if snapshot.get("format") != "poskasir-pg-json-v2":
        raise RuntimeError("Format backup JSON tidak dikenali.")

    expected_counts: dict[str, int] = {k: int(v) for k, v in (snapshot.get("table_counts") or {}).items()}
    tables_data: dict[str, list[dict[str, Any]]] = snapshot.get("tables") or {}

    engine = create_engine(db_url, pool_pre_ping=True)
    restored_rows = 0
    try:
        with engine.begin() as conn:
            table_names_sql = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
            if table_names_sql:
                conn.execute(text(f"TRUNCATE TABLE {table_names_sql} RESTART IDENTITY CASCADE"))

            for table in Base.metadata.sorted_tables:
                raw_rows = tables_data.get(table.name) or []
                if not raw_rows:
                    continue
                col_types = {col.name: col.type for col in table.columns}
                parsed_rows = [
                    {col_name: _deserialize_value(val, col_types[col_name]) for col_name, val in row.items() if col_name in col_types}
                    for row in raw_rows
                ]
                batch_size = 1000
                for start in range(0, len(parsed_rows), batch_size):
                    conn.execute(table.insert(), parsed_rows[start : start + batch_size])
                restored_rows += len(parsed_rows)

                for pk_col in table.primary_key.columns:
                    if isinstance(pk_col.type, Integer):
                        conn.execute(
                            text(
                                f"SELECT setval(pg_get_serial_sequence(:tbl, :col), "
                                f"COALESCE((SELECT MAX(\"{pk_col.name}\") FROM \"{table.name}\"), 1), "
                                f"EXISTS (SELECT 1 FROM \"{table.name}\"))"
                            ),
                            {"tbl": table.name, "col": pk_col.name},
                        )

            for table in Base.metadata.sorted_tables:
                expected = expected_counts.get(table.name, 0)
                actual = int(conn.execute(select(func.count()).select_from(table)).scalar_one())
                if actual != expected:
                    raise RuntimeError(
                        f"Validasi pasca-restore gagal pada tabel {table.name}: expected={expected}, actual={actual}"
                    )
    finally:
        engine.dispose()

    print(
        f"RESTORE_OK mode=json db={db_name} tables={len(Base.metadata.sorted_tables)} "
        f"total_rows={restored_rows} sha256={checksum_status} matched=100%"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--database-url", default=None, help="Override DATABASE_URL")
    common.add_argument("--target-db", default=None, help="Override nama database target pada server PostgreSQL")

    parser = argparse.ArgumentParser(description="POSKasir V2 PostgreSQL Backup & Restore Tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bak = sub.add_parser("backup", parents=[common], help="Buat snapshot backup PostgreSQL terkompresi + checksum SHA-256")
    p_bak.add_argument("--output-dir", default="backups/pg", help="Direktori output backup (relatif terhadap backend/)")
    p_bak.add_argument("--keep", type=int, default=14, help="Jumlah file backup terbaru yang dipertahankan")
    p_bak.add_argument("--mode", choices=["auto", "pg_dump", "json"], default="auto")
    p_bak.set_defaults(func=cmd_backup)

    p_ver = sub.add_parser("verify", parents=[common], help="Verifikasi checksum & integritas file backup")
    p_ver.add_argument("backup_path", help="Path file .json.gz atau .dump")
    p_ver.set_defaults(func=cmd_verify)

    p_res = sub.add_parser("restore", parents=[common], help="Restore backup ke database PostgreSQL")
    p_res.add_argument("backup_path", help="Path file .json.gz atau .dump")
    p_res.add_argument("--confirm-restore", action="store_true", help="Konfirmasi eksplisit penimpaan data target DB")
    p_res.set_defaults(func=cmd_restore)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
