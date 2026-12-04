"""Idempotent initial database seeder for fresh POSKasir V2 deployments (aaPanel / VPS / PC).

Only inserts starter Branch, Setting, default 'Umum' Customer, and initial 'admin' User
when the corresponding tables are empty. Never overwrites existing or restored data.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.security import hash_secret
from app.models.core_models import Branch, Customer, Setting, User


def seed_initial_data(db: Session, admin_password: str = "admin123") -> dict[str, object]:
    """Ensure starter branch, setting, default customer, and admin account exist when empty."""
    created: dict[str, bool] = {
        "branch": False,
        "setting": False,
        "customer": False,
        "admin_user": False,
    }

    branch = db.scalar(select(Branch).order_by(Branch.id.asc()).limit(1))
    if branch is None:
        branch = Branch(
            code="PUSAT",
            name="Cabang Pusat",
            is_active=True,
            is_default=True,
        )
        db.add(branch)
        db.flush()
        created["branch"] = True

    setting = db.scalar(select(Setting).order_by(Setting.id.asc()).limit(1))
    if setting is None:
        db.add(
            Setting(
                branch_id=branch.id,
                nama_toko="POSKasir V2",
                paper_size="80mm",
            )
        )
        created["setting"] = True

    customer = db.scalar(select(Customer).order_by(Customer.id.asc()).limit(1))
    if customer is None:
        db.add(
            Customer(
                kode_pelanggan="UMUM",
                nama="Umum",
                level_harga="level_1",
            )
        )
        created["customer"] = True

    existing_user = db.scalar(select(User).order_by(User.id.asc()).limit(1))
    if existing_user is None:
        raw_pw = (admin_password or "admin123").strip() or "admin123"
        db.add(
            User(
                name="Administrator",
                username="admin",
                password=hash_secret(raw_pw),
                role="admin",
                branch_id=branch.id,
            )
        )
        created["admin_user"] = True

    db.commit()
    status = "SEEDED" if any(created.values()) else "ALREADY_INITIALIZED"
    return {"status": status, "created": created, "branch_id": branch.id}


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed initial POSKasir V2 data on empty DB.")
    parser.add_argument(
        "--password",
        default=os.environ.get("INITIAL_ADMIN_PASSWORD", "admin123"),
        help="Initial password for 'admin' when users table is empty (default: INITIAL_ADMIN_PASSWORD or 'admin123').",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        result = seed_initial_data(db, admin_password=args.password)
        print(json.dumps(result))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
