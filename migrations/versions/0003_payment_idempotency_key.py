"""Payments: record the idempotency key and creation time (Phase 3).

The key lets verify.py check invariant I5. The timestamp lets the worker find
payments that have been INITIATED for too long and settle them.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("idempotency_key", sa.Text(), nullable=True))
    op.add_column(
        "payments",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("payments", "created_at")
    op.drop_column("payments", "idempotency_key")
