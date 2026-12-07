"""add_telegram_webhook_url

Revision ID: b8d5f20c4e11
Revises: a7c4e91b2d03
Create Date: 2026-12-07 19:46:00.000000
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "b8d5f20c4e11"
down_revision: Union[str, Sequence[str], None] = "a7c4e91b2d03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "telegram_bot_settings" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("telegram_bot_settings")}
    if "webhook_url" not in cols:
        op.add_column(
            "telegram_bot_settings",
            sa.Column("webhook_url", sa.String(length=500), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "telegram_bot_settings" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("telegram_bot_settings")}
    if "webhook_url" in cols:
        op.drop_column("telegram_bot_settings", "webhook_url")
