"""Offline sales that arrived after their shift or terminal day closed.

Revision ID: b5d7f9a2c4e6
Revises: a4c6e8f1b3d5
Create Date: 2026-12-06

late_sales holds a queued sale the normal sync refused (its shift was
closed, or its terminal's day was closed by a Z-Reading) until a manager
records it late or discards it with a reason. Row Level Security on, like
every table (see f3b8d2a6c1e4).
"""

from alembic import op
import sqlalchemy as sa


revision = "b5d7f9a2c4e6"
down_revision = "a4c6e8f1b3d5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "late_sales",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("cashier_shift_id", sa.Integer(), nullable=False),
        sa.Column("created_by_membership_id", sa.Integer(), nullable=False),
        sa.Column("client_transaction_id", sa.String(36), nullable=False),
        sa.Column("client_captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("refusal_code", sa.String(40), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_by_membership_id", sa.Integer()),
        sa.Column("resolution_note", sa.Text()),
        sa.Column("invoice_id", sa.Integer()),
        sa.UniqueConstraint(
            "organization_id", "client_transaction_id", name="uq_late_sale_org_transaction"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT",
            name="fk_late_sale_org",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"], ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT", name="fk_late_sale_terminal_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id", "cashier_shifts.organization_id",
                "cashier_shifts.branch_id", "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT", name="fk_late_sale_shift_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_cashier_org",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_resolver_org",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id", "organization_id"], ["invoices.id", "invoices.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_invoice_org",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'recorded', 'discarded')", name="ck_late_sale_status"
        ),
        sa.CheckConstraint(
            "status <> 'recorded' OR invoice_id IS NOT NULL",
            name="ck_late_sale_recorded_invoice",
        ),
        sa.CheckConstraint(
            "status <> 'discarded' OR length(trim(coalesce(resolution_note, ''))) > 0",
            name="ck_late_sale_discard_reason",
        ),
    )
    op.create_index("ix_late_sales_org_status", "late_sales", ["organization_id", "status"])
    op.execute("ALTER TABLE late_sales ENABLE ROW LEVEL SECURITY")


def downgrade():
    bind = op.get_bind()
    waiting = bind.execute(sa.text("SELECT COUNT(*) FROM late_sales")).scalar()
    if waiting:
        raise RuntimeError(
            f"Cannot drop late_sales: it holds {waiting} late sale(s) and their outcomes."
        )
    op.drop_table("late_sales")
