"""Supplementary sales documents: void slips and return (refund) slips.

Both are numbered per terminal in their own series and refer back to the
original invoice. Neither is valid for claiming input tax.
"""

import json
from datetime import datetime, timezone

from models.db import db


def utc_now_naive():
    """UTC without tzinfo, matching invoices.date_time for day bounds."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _tenant_fks(prefix):
    return (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name=f"fk_{prefix}_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name=f"fk_{prefix}_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["invoice_id", "organization_id"],
            ["invoices.id", "invoices.organization_id"],
            ondelete="RESTRICT",
            name=f"fk_{prefix}_invoice_org",
        ),
        db.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name=f"fk_{prefix}_created_by_org",
        ),
    )


class _DocumentMixin:
    @property
    def display_number(self) -> str:
        return f"{self.reset_counter or 0:02d}-{self.document_number}"

    @property
    def seller(self) -> dict:
        try:
            return json.loads(self.seller_snapshot_json or "{}")
        except ValueError:
            return {}


class VoidDocument(_DocumentMixin, db.Model):
    """The numbered slip issued when a sale is voided (one per invoice)."""

    __tablename__ = "void_documents"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer, db.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    branch_id = db.Column(db.Integer, nullable=False)
    # The terminal that issued the voided invoice; the slip uses its series.
    terminal_id = db.Column(db.Integer, nullable=False)
    invoice_id = db.Column(db.Integer, nullable=False, unique=True)
    created_by_membership_id = db.Column(db.Integer, nullable=True)

    document_number = db.Column(db.String(6), nullable=False)
    reset_counter = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    reason = db.Column(db.Text, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    voided_by = db.Column(db.String(150))
    seller_snapshot_json = db.Column(db.Text, nullable=False, default="{}")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    invoice = db.relationship(
        "Invoice", foreign_keys=[invoice_id],
        primaryjoin="VoidDocument.invoice_id == Invoice.id", viewonly=True,
    )

    __table_args__ = (
        *_tenant_fks("void_document"),
        db.UniqueConstraint(
            "terminal_id", "reset_counter", "document_number",
            name="uq_void_document_terminal_series",
        ),
        db.Index("ix_void_documents_terminal_created", "terminal_id", "created_at"),
    )


class ReturnDocument(_DocumentMixin, db.Model):
    """A numbered return slip: items taken back and cash refunded."""

    __tablename__ = "return_documents"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer, db.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    branch_id = db.Column(db.Integer, nullable=False)
    # The terminal handling the return (may differ from the sale's terminal).
    terminal_id = db.Column(db.Integer, nullable=False)
    invoice_id = db.Column(db.Integer, nullable=False)
    cashier_shift_id = db.Column(db.Integer, nullable=True)
    created_by_membership_id = db.Column(db.Integer, nullable=True)

    document_number = db.Column(db.String(6), nullable=False)
    reset_counter = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    reason = db.Column(db.Text, nullable=False)
    processed_by = db.Column(db.String(150))

    # Refund, and the share of the original invoice's tax lines it reverses.
    refund_amount = db.Column(db.Numeric(12, 2), nullable=False)
    gross_amount = db.Column(db.Numeric(12, 2), nullable=False)
    discount_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    vatable_sales = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    vat_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    vat_exempt_sales = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    zero_rated_sales = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    sspt_sales = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    percentage_tax_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)

    paid_from = db.Column(db.String(10), nullable=False)
    payment_method = db.Column(db.String(20), nullable=False, default="cash")
    seller_snapshot_json = db.Column(db.Text, nullable=False, default="{}")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    lines = db.relationship(
        "ReturnLine", backref="return_document", lazy="selectin",
        order_by="ReturnLine.id",
    )
    invoice = db.relationship(
        "Invoice", foreign_keys=[invoice_id],
        primaryjoin="ReturnDocument.invoice_id == Invoice.id", viewonly=True,
    )

    __table_args__ = (
        *_tenant_fks("return_document"),
        db.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id",
                "cashier_shifts.organization_id",
                "cashier_shifts.branch_id",
                "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT",
            name="fk_return_document_shift_tenant",
        ),
        db.UniqueConstraint(
            "terminal_id", "reset_counter", "document_number",
            name="uq_return_document_terminal_series",
        ),
        db.CheckConstraint(
            "paid_from IN ('drawer', 'separate')", name="ck_return_document_paid_from"
        ),
        db.CheckConstraint(
            "paid_from <> 'drawer' OR cashier_shift_id IS NOT NULL",
            name="ck_return_document_drawer_shift",
        ),
        db.CheckConstraint("refund_amount >= 0", name="ck_return_document_refund"),
        db.Index("ix_return_documents_terminal_created", "terminal_id", "created_at"),
        db.Index("ix_return_documents_invoice", "invoice_id"),
    )


class ReturnLine(db.Model):
    __tablename__ = "return_lines"

    id = db.Column(db.Integer, primary_key=True)
    return_document_id = db.Column(
        db.Integer, db.ForeignKey("return_documents.id", ondelete="RESTRICT"), nullable=False
    )
    invoice_item_id = db.Column(
        db.Integer, db.ForeignKey("invoice_items.id", ondelete="RESTRICT"), nullable=False
    )
    product_id = db.Column(db.Integer, nullable=True)
    description = db.Column(db.String(255), nullable=False)
    quantity = db.Column(db.Numeric(10, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(10, 2), nullable=False)
    gross_amount = db.Column(db.Numeric(12, 2), nullable=False)
    refund_amount = db.Column(db.Numeric(12, 2), nullable=False)
    tax_line_classification = db.Column(db.String(20), nullable=False)
    # False means written off (spoiled or damaged); stock is not increased.
    restocked = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        db.CheckConstraint("quantity > 0", name="ck_return_line_quantity"),
        db.Index("ix_return_lines_invoice_item", "invoice_item_id"),
    )
