from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class CashierShiftAdjustment(db.Model):
    """Append-only reconciliation applied after a cashier shift is closed."""

    __tablename__ = "cashier_shift_adjustments"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    terminal_id = db.Column(db.Integer, nullable=False)
    cashier_shift_id = db.Column(db.Integer, nullable=False)
    created_by_membership_id = db.Column(db.Integer, nullable=True)
    source_invoice_id = db.Column(db.Integer, nullable=False)

    adjustment_type = db.Column(db.String(30), nullable=False)
    source_event_key = db.Column(db.String(100), nullable=False)
    amount_delta = db.Column(db.Numeric(14, 2), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    occurred_at = db.Column(db.DateTime(timezone=True), nullable=False)
    recorded_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    snapshot_json = db.Column(db.Text, nullable=False, default="{}")

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_org",
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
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
        db.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_actor_org",
        ),
        db.ForeignKeyConstraint(
            ["source_invoice_id", "organization_id"],
            ["invoices.id", "invoices.organization_id"],
            ondelete="RESTRICT",
            name="fk_shift_adjustment_invoice_org",
        ),
        db.UniqueConstraint(
            "organization_id",
            "source_event_key",
            name="uq_shift_adjustment_org_event",
        ),
        db.CheckConstraint(
            "length(trim(adjustment_type)) > 0",
            name="ck_shift_adjustment_type_present",
        ),
        db.CheckConstraint(
            "length(trim(source_event_key)) > 0",
            name="ck_shift_adjustment_event_key_present",
        ),
        db.CheckConstraint(
            "length(trim(reason)) > 0",
            name="ck_shift_adjustment_reason_present",
        ),
        db.Index(
            "ix_shift_adjustment_shift_recorded",
            "cashier_shift_id",
            "recorded_at",
        ),
    )
