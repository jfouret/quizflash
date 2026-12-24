"""card images and multiple-choice questions

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-22 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEXT = sqlmodel.sql.sqltypes.AutoString()


def upgrade() -> None:
    op.add_column("card", sa.Column("choices", sa.JSON(), server_default=sa.text("'[]'")))
    for name in ("show_count", "shuffle", "teacher_off", "has_media"):
        op.add_column(
            "card", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false())
        )
    op.add_column("card", sa.Column("media_alt", TEXT, nullable=False, server_default=""))
    op.create_table(
        "cardmedia",
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("card.id"), primary_key=True),
        sa.Column("data", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("cardmedia")
    with op.batch_alter_table("card") as batch:
        for name in ("choices", "show_count", "shuffle", "teacher_off", "has_media", "media_alt"):
            batch.drop_column(name)
