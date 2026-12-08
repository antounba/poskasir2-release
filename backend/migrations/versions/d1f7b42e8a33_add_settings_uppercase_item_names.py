"""add_settings_uppercase_item_names

Revision ID: d1f7b42e8a33
Revises: c9e6a31d5f22
Create Date: 2026-12-08 13:10:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "d1f7b42e8a33"
down_revision: Union[str, Sequence[str], None] = "c9e6a31d5f22"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "settings" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("settings")}
    if "uppercase_nama_jasa" not in cols:
        op.add_column(
            "settings",
            sa.Column(
                "uppercase_nama_jasa",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
        )
    if "uppercase_nama_barang" not in cols:
        op.add_column(
            "settings",
            sa.Column(
                "uppercase_nama_barang",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "settings" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("settings")}
    if "uppercase_nama_barang" in cols:
        op.drop_column("settings", "uppercase_nama_barang")
    if "uppercase_nama_jasa" in cols:
        op.drop_column("settings", "uppercase_nama_jasa")
