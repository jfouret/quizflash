"""cards answered by a click on a response image

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-26 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEXT = sqlmodel.sql.sqltypes.AutoString()


def upgrade() -> None:
    op.add_column("card", sa.Column("target_classes", sa.JSON(), server_default=sa.text("'[]'")))
    op.add_column(
        "card", sa.Column("has_target", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column("card", sa.Column("target_alt", TEXT, nullable=False, server_default=""))
    op.create_table(
        "cardtarget",
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("card.id"), primary_key=True),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("mask", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("cardtarget")
    with op.batch_alter_table("card") as batch:
        for name in ("target_classes", "has_target", "target_alt"):
            batch.drop_column(name)
