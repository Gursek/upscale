"""Accredited supplier's branch code.

Revision ID: c6e8a0b2d4f7
Revises: b5d7f9a2c4e6
Create Date: 2026-12-06

RMO 24-2023 has the invoice show the accredited supplier's TIN with its
branch code. Adds the column only; users already has Row Level Security.
"""

from alembic import op
import sqlalchemy as sa


revision = "c6e8a0b2d4f7"
down_revision = "b5d7f9a2c4e6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users", sa.Column("accredited_supplier_branch_code", sa.String(5), nullable=True)
    )


def downgrade():
    op.drop_column("users", "accredited_supplier_branch_code")
