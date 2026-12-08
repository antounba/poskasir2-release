"""add_categories_warna

Revision ID: c9e6a31d5f22
Revises: b8d5f20c4e11
Create Date: 2026-12-08 12:20:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "c9e6a31d5f22"
down_revision: Union[str, Sequence[str], None] = "b8d5f20c4e11"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "categories" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("categories")}
    if "warna" not in cols:
        op.add_column(
            "categories",
            sa.Column("warna", sa.String(length=30), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "categories" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("categories")}
    if "warna" in cols:
        op.drop_column("categories", "warna")
