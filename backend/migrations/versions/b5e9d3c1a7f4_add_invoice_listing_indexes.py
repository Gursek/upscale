"""Add indexes for invoice listing and item loading.

Revision ID: b5e9d3c1a7f4
Revises: a4d6e8f0b2c3
Create Date: 2026-12-06

Additive only: two plain B-tree indexes, no data changes. Safe to roll back.
"""

from alembic import op


revision = "b5e9d3c1a7f4"
down_revision = "a4d6e8f0b2c3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_invoices_org_branch_date_time",
        "invoices",
        ["organization_id", "branch_id", "date_time"],
    )
    op.create_index(
        "ix_invoice_items_invoice_id",
        "invoice_items",
        ["invoice_id"],
    )


def downgrade():
    op.drop_index("ix_invoice_items_invoice_id", table_name="invoice_items")
    op.drop_index("ix_invoices_org_branch_date_time", table_name="invoices")
