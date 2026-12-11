"""rate limit counters

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_hits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bucket", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rate_hits_bucket", "rate_hits", ["bucket"])


def downgrade() -> None:
    op.drop_index("ix_rate_hits_bucket", table_name="rate_hits")
    op.drop_table("rate_hits")
