"""The server's reason when it refuses a queued sale outright.

Revision ID: d7f9b1c3e5a8
Revises: c6e8a0b2d4f7
Create Date: 2026-12-06

late_sales now also holds sales the server refused for reasons other than a
closed shift or day (refusal_code SALE_REFUSED: stock ran out, a product was
removed, a malformed TIN). refusal_detail keeps the server's own message for
the manager. Adds a nullable column only; the table already has RLS.
"""

from alembic import op
import sqlalchemy as sa


revision = "d7f9b1c3e5a8"
down_revision = "c6e8a0b2d4f7"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("late_sales", sa.Column("refusal_detail", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("late_sales", "refusal_detail")
