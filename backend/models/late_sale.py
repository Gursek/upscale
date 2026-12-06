from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class LateSale(db.Model):
    """An offline sale the normal sync refused for good.

    Either it arrived after its shift or its terminal's day closed, or the
    server refused the sale itself (stock ran out, a product was removed, a
    TIN is malformed). The device hands it over instead of keeping it stuck
    in local storage. A manager then records it (an invoice is issued now;
    a closed shift's drawer is reconciled) or discards it with a reason.
    """

    __tablename__ = "late_sales"

    STATUSES = ("pending", "recorded", "discarded")

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    # Where and when it was rung up.
    terminal_id = db.Column(db.Integer, nullable=False)
    cashier_shift_id = db.Column(db.Integer, nullable=False)
    created_by_membership_id = db.Column(db.Integer, nullable=False)
    client_transaction_id = db.Column(db.String(36), nullable=False)
    client_captured_at = db.Column(db.DateTime(timezone=True), nullable=False)
    request_fingerprint = db.Column(db.String(64), nullable=False)
    payload_json = db.Column(db.Text, nullable=False)
    # Why the normal sync refused it: CASHIER_SHIFT_CLOSED, TERMINAL_DAY_CLOSED,
    # or SALE_REFUSED with the server's own message in refusal_detail.
    refusal_code = db.Column(db.String(40), nullable=False)
    refusal_detail = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    status = db.Column(db.String(20), nullable=False, default="pending")
    resolved_at = db.Column(db.DateTime(timezone=True))
    resolved_by_membership_id = db.Column(db.Integer)
    resolution_note = db.Column(db.Text)
    invoice_id = db.Column(db.Integer)

    __table_args__ = (
        db.UniqueConstraint(
            "organization_id", "client_transaction_id", name="uq_late_sale_org_transaction"
        ),
        db.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT",
            name="fk_late_sale_org",
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"], ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT", name="fk_late_sale_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id", "cashier_shifts.organization_id",
                "cashier_shifts.branch_id", "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT", name="fk_late_sale_shift_tenant",
        ),
        db.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_cashier_org",
        ),
        db.ForeignKeyConstraint(
            ["resolved_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_resolver_org",
        ),
        db.ForeignKeyConstraint(
            ["invoice_id", "organization_id"], ["invoices.id", "invoices.organization_id"],
            ondelete="RESTRICT", name="fk_late_sale_invoice_org",
        ),
        db.CheckConstraint(
            "status IN ('pending', 'recorded', 'discarded')", name="ck_late_sale_status"
        ),
        db.CheckConstraint(
            "status <> 'recorded' OR invoice_id IS NOT NULL", name="ck_late_sale_recorded_invoice"
        ),
        db.CheckConstraint(
            "status <> 'discarded' OR length(trim(coalesce(resolution_note, ''))) > 0",
            name="ck_late_sale_discard_reason",
        ),
        db.Index("ix_late_sales_org_status", "organization_id", "status"),
    )
