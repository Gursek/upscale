"""Statutory discounts on eligible lines only.

Revision ID: e8a0c2d4f6b9
Revises: d7f9b1c3e5a8
Create Date: 2026-12-07

SC/PWD/NAAC/Solo Parent discounts cover only qualifying items. Products get
an eligibility flag (default on, so nothing changes until an owner turns it
off), and each sale line freezes its eligibility and its share of the
deduction. Existing lines stay NULL: their discount was spread over the whole
invoice, and returns keep handling them that way. Columns only; every table
here already has Row Level Security.
"""

from alembic import op
import sqlalchemy as sa


revision = "e8a0c2d4f6b9"
down_revision = "d7f9b1c3e5a8"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "products",
        sa.Column(
            "statutory_discount_eligible", sa.Boolean(), nullable=False,
            server_default=sa.true(),
        ),
    )
    op.add_column("invoice_items", sa.Column("statutory_discount_eligible", sa.Boolean(), nullable=True))
    op.add_column("invoice_items", sa.Column("discount_deduction", sa.Numeric(10, 2), nullable=True))
    op.add_column("invoices", sa.Column("discount_base", sa.Numeric(10, 2), nullable=True))


def downgrade():
    op.drop_column("invoices", "discount_base")
    op.drop_column("invoice_items", "discount_deduction")
    op.drop_column("invoice_items", "statutory_discount_eligible")
    op.drop_column("products", "statutory_discount_eligible")
