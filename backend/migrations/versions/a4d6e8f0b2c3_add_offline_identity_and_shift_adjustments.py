"""Add offline submission identity and immutable shift adjustments.

Revision ID: a4d6e8f0b2c3
Revises: f2c4e6a8b0d1
Create Date: 2026-08-19
"""

from datetime import datetime, timezone
from decimal import Decimal
import json

from alembic import op
import sqlalchemy as sa


revision = "a4d6e8f0b2c3"
down_revision = "f2c4e6a8b0d1"
branch_labels = None
depends_on = None


def _as_datetime(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _backfill_post_close_void_adjustments(bind):
    adjustments = sa.table(
        "cashier_shift_adjustments",
        sa.column("organization_id", sa.Integer()),
        sa.column("branch_id", sa.Integer()),
        sa.column("terminal_id", sa.Integer()),
        sa.column("cashier_shift_id", sa.Integer()),
        sa.column("created_by_membership_id", sa.Integer()),
        sa.column("source_invoice_id", sa.Integer()),
        sa.column("adjustment_type", sa.String(length=30)),
        sa.column("source_event_key", sa.String(length=100)),
        sa.column("amount_delta", sa.Numeric(14, 2)),
        sa.column("reason", sa.Text()),
        sa.column("occurred_at", sa.DateTime(timezone=True)),
        sa.column("recorded_at", sa.DateTime(timezone=True)),
        sa.column("snapshot_json", sa.Text()),
    )
    rows = bind.execute(sa.text("""
        SELECT
            i.id AS invoice_id,
            i.organization_id,
            i.branch_id,
            i.terminal_id,
            i.cashier_shift_id,
            i.created_by_membership_id,
            i.payment_mode,
            i.total_amount,
            i.voided_at,
            i.voided_reason,
            s.expected_cash,
            s.counted_cash,
            s.cash_variance,
            s.closed_at
        FROM invoices AS i
        JOIN cashier_shifts AS s
          ON s.id = i.cashier_shift_id
         AND s.organization_id = i.organization_id
         AND s.branch_id = i.branch_id
         AND s.terminal_id = i.terminal_id
        LEFT JOIN cashier_shift_adjustments AS a
          ON a.organization_id = i.organization_id
         AND a.source_event_key = ('invoice:void:' || CAST(i.id AS VARCHAR))
        WHERE i.status = 'voided'
          AND i.voided_at IS NOT NULL
          AND s.status = 'closed'
          AND s.closed_at IS NOT NULL
          AND i.voided_at > s.closed_at
          AND a.id IS NULL
        ORDER BY i.id
    """)).mappings().all()

    recorded_at = datetime.now(timezone.utc)
    for row in rows:
        total_amount = Decimal(str(row["total_amount"] or 0))
        amount_delta = -total_amount if row["payment_mode"] == "cash" else Decimal("0")
        snapshot = {
            "backfilled": True,
            "source_invoice_id": row["invoice_id"],
            "source_status": "voided",
            "expected_cash_at_close": str(row["expected_cash"] or 0),
            "counted_cash_at_close": str(row["counted_cash"] or 0),
            "variance_at_close": str(row["cash_variance"] or 0),
            "amount_delta": str(amount_delta),
        }
        bind.execute(adjustments.insert(), {
            "organization_id": row["organization_id"],
            "branch_id": row["branch_id"],
            "terminal_id": row["terminal_id"],
            "cashier_shift_id": row["cashier_shift_id"],
            "created_by_membership_id": row["created_by_membership_id"],
            "source_invoice_id": row["invoice_id"],
            "adjustment_type": "void",
            "source_event_key": f"invoice:void:{row['invoice_id']}",
            "amount_delta": amount_delta,
            "reason": row["voided_reason"] or "Historical post-close void",
            "occurred_at": _as_datetime(row["voided_at"]),
            "recorded_at": recorded_at,
            "snapshot_json": json.dumps(snapshot, sort_keys=True),
        })


def upgrade():
    op.add_column(
        "invoices",
        sa.Column("client_transaction_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "invoices",
        sa.Column("client_captured_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "invoices",
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
    )
    op.create_unique_constraint(
        "uq_invoice_id_org",
        "invoices",
        ["id", "organization_id"],
    )
    op.create_index(
        "uq_invoice_org_client_transaction",
        "invoices",
        ["organization_id", "client_transaction_id"],
        unique=True,
        postgresql_where=sa.text("client_transaction_id IS NOT NULL"),
        sqlite_where=sa.text("client_transaction_id IS NOT NULL"),
    )

    op.create_table(
        "cashier_shift_adjustments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("cashier_shift_id", sa.Integer(), nullable=False),
        sa.Column("created_by_membership_id", sa.Integer(), nullable=True),
        sa.Column("source_invoice_id", sa.Integer(), nullable=False),
        sa.Column("adjustment_type", sa.String(length=30), nullable=False),
        sa.Column("source_event_key", sa.String(length=100), nullable=False),
        sa.Column("amount_delta", sa.Numeric(14, 2), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(trim(adjustment_type)) > 0",
            name="ck_shift_adjustment_type_present",
        ),
        sa.CheckConstraint(
            "length(trim(source_event_key)) > 0",
            name="ck_shift_adjustment_event_key_present",
        ),
        sa.CheckConstraint(
            "length(trim(reason)) > 0",
            name="ck_shift_adjustment_reason_present",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_org",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_terminal_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id",
                "cashier_shifts.organization_id",
                "cashier_shifts.branch_id",
                "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_shift_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_actor_org",
        ),
        sa.ForeignKeyConstraint(
            ["source_invoice_id", "organization_id"],
            ["invoices.id", "invoices.organization_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_invoice_org",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "source_event_key",
            name="uq_shift_adjustment_org_event",
        ),
    )
    op.create_index(
        "ix_shift_adjustment_shift_recorded",
        "cashier_shift_adjustments",
        ["cashier_shift_id", "recorded_at"],
        unique=False,
    )

    _backfill_post_close_void_adjustments(op.get_bind())


def downgrade():
    op.drop_index(
        "ix_shift_adjustment_shift_recorded",
        table_name="cashier_shift_adjustments",
    )
    op.drop_table("cashier_shift_adjustments")
    op.drop_index(
        "uq_invoice_org_client_transaction",
        table_name="invoices",
    )
    op.drop_constraint("uq_invoice_id_org", "invoices", type_="unique")
    op.drop_column("invoices", "request_fingerprint")
    op.drop_column("invoices", "client_captured_at")
    op.drop_column("invoices", "client_transaction_id")
