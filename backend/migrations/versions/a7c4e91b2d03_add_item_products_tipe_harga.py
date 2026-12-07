"""add_item_products_tipe_harga

Revision ID: a7c4e91b2d03
Revises: f17f8949896f
Create Date: 2026-12-07 16:20:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "a7c4e91b2d03"
down_revision: Union[str, Sequence[str], None] = "f17f8949896f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "item_products" not in inspector.get_table_names():
        return

    cols = {col["name"] for col in inspector.get_columns("item_products")}
    if "tipe_harga" not in cols:
        op.add_column(
            "item_products",
            sa.Column("tipe_harga", sa.String(length=40), nullable=True),
        )

    # Backfill active pricing scheme from existing item_prices rows
    op.execute(
        sa.text(
            """
            UPDATE item_products p
            SET tipe_harga = CASE
                WHEN EXISTS (
                    SELECT 1 FROM item_prices pr
                    WHERE pr.product_id = p.id AND pr.tipe_harga = 'Berdasarkan Jumlah'
                ) THEN 'Berdasarkan Jumlah'
                WHEN EXISTS (
                    SELECT 1 FROM item_prices pr
                    WHERE pr.product_id = p.id AND pr.tipe_harga LIKE 'Level Harga%'
                ) THEN 'Level Harga'
                ELSE 'Berdasarkan Satuan'
            END
            WHERE p.tipe_harga IS NULL OR TRIM(p.tipe_harga) = ''
            """
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "item_products" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("item_products")}
    if "tipe_harga" in cols:
        op.drop_column("item_products", "tipe_harga")
