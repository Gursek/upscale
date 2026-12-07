import json
from datetime import datetime
from models.db import db

class Invoice(db.Model):
    __tablename__ = "invoices"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    branch_id = db.Column(db.Integer, nullable=True)
    terminal_id = db.Column(db.Integer, nullable=True)
    cashier_shift_id = db.Column(db.Integer, nullable=True)
    created_by_membership_id = db.Column(db.Integer, nullable=True)

    # Client-supplied submission identity. Historical invoices intentionally
    # remain null; new checkout requests populate all three fields.
    client_transaction_id = db.Column(db.String(36), nullable=True)
    client_captured_at = db.Column(db.DateTime(timezone=True), nullable=True)
    request_fingerprint = db.Column(db.String(64), nullable=True)

    invoice_number = db.Column(db.String(6), nullable=False)
    # Which pass of the terminal's 000001–999999 series this number is from.
    reset_counter = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    invoice_type = db.Column(db.String(10), default="cash")  # 'cash' or 'charge'
    date_time = db.Column(db.DateTime, default=datetime.utcnow)
    cashier_name = db.Column(db.String(150))
    payment_mode = db.Column(db.String(20), default="cash")
    cash_tendered = db.Column(db.Numeric(12, 2), default=0)
    change_amount = db.Column(db.Numeric(12, 2), default=0)

    buyer_name = db.Column(db.String(150))
    buyer_address = db.Column(db.String(255))
    buyer_tin = db.Column(db.String(20))
    buyer_business_style = db.Column(db.String(150))

    # Preserve the registered seller/machine identity exactly as it was at sale time.
    seller_snapshot_json = db.Column(db.Text, nullable=False, default="{}")

    # Full sales breakdown — populated based on user's vat_status at time of sale
    vatable_sales = db.Column(db.Numeric(10, 2), default=0)      # VAT-registered: 12% VAT applies
    vat_amount = db.Column(db.Numeric(10, 2), default=0)          # 12% of vatable_sales
    vat_exempt_sales = db.Column(db.Numeric(10, 2), default=0)    # exempt goods (e.g. meat) regardless of seller's VAT status
    zero_rated_sales = db.Column(db.Numeric(10, 2), default=0)    # rare for retail/meatshop, but kept for completeness

    sspt_sales = db.Column(db.Numeric(10, 2), default=0)          # Non-VAT seller: subject to 3% percentage tax
    percentage_tax_amount = db.Column(db.Numeric(10, 2), default=0)

    subtotal = db.Column(db.Numeric(10, 2), nullable=False)
    total_amount = db.Column(db.Numeric(10, 2), nullable=False)

    discount_type = db.Column(db.String(20))
    discount_id_no = db.Column(db.String(50))
    discount_beneficiary_name = db.Column(db.String(150))
    discount_beneficiary_tin = db.Column(db.String(20))
    discount_amount = db.Column(db.Numeric(10, 2), default=0)
    # Gross of the lines the statutory discount applied to (NULL before
    # per-line discounts: the whole subtotal).
    discount_base = db.Column(db.Numeric(10, 2))
    vat_deduction = db.Column(db.Numeric(10, 2), default=0)

    status = db.Column(db.String(10), default="active")
    voided_at = db.Column(db.DateTime)
    voided_reason = db.Column(db.Text)
    voided_by = db.Column(db.String(150))

    # Reserved for Supabase sync — not yet implemented.
    synced = db.Column(db.Boolean, default=False)
    reprint_count = db.Column(db.Integer, default=0)
    last_reprinted_at = db.Column(db.DateTime)

    items = db.relationship("InvoiceItem", backref="invoice", lazy=True)

    @property
    def display_number(self) -> str:
        """Printed number: reset counter, then the six-digit serial."""
        return f"{self.reset_counter or 0:02d}-{self.invoice_number}"

    @property
    def register_label(self) -> str:
        """Number with its terminal, for registers that mix terminals."""
        try:
            code = json.loads(self.seller_snapshot_json or "{}").get("terminal_code")
        except ValueError:
            code = None
        return f"{code} {self.display_number}" if code else self.display_number

    __table_args__ = (
        # One series per terminal. Invoices issued before terminals existed
        # keep the old per-account uniqueness through the partial index.
        db.UniqueConstraint(
            "terminal_id", "reset_counter", "invoice_number",
            name="uq_invoice_terminal_series",
        ),
        db.Index(
            "uq_invoice_legacy_user_number",
            "user_id",
            "reset_counter",
            "invoice_number",
            unique=True,
            postgresql_where=db.text("terminal_id IS NULL"),
            sqlite_where=db.text("terminal_id IS NULL"),
        ),
        db.UniqueConstraint("id", "organization_id", name="uq_invoice_id_org"),
        db.Index(
            "ix_invoices_org_branch_date_time",
            "organization_id",
            "branch_id",
            "date_time",
        ),
        db.Index(
            "uq_invoice_org_client_transaction",
            "organization_id",
            "client_transaction_id",
            unique=True,
            postgresql_where=db.text("client_transaction_id IS NOT NULL"),
            sqlite_where=db.text("client_transaction_id IS NOT NULL"),
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_invoice_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_invoice_terminal_tenant",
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
            name="fk_invoice_cashier_shift_tenant",
        ),
        db.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_invoice_created_by_org",
        ),
    )


class InvoiceItem(db.Model):
    __tablename__ = "invoice_items"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(
        db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True
    )
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"))

    description = db.Column(db.String(255), nullable=False)
    quantity = db.Column(db.Numeric(10, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(10, 2), nullable=False)
    line_total = db.Column(db.Numeric(10, 2), nullable=False)

    # Resolved at time of sale based on product.tax_classification + seller's vat_status
    tax_line_classification = db.Column(db.String(15), nullable=False)
    # Frozen at sale time. NULL on lines sold before per-line discounts, whose
    # invoice discount was spread over the whole sale.
    statutory_discount_eligible = db.Column(db.Boolean)
    # This line's share of the invoice's discount plus VAT deduction.
    discount_deduction = db.Column(db.Numeric(10, 2))
    # possible values: 'vatable', 'vat_exempt', 'zero_rated', 'sspt'
