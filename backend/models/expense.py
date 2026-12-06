"""Business expenses, mainly supplier deliveries.

Expenses never touch sales, invoices, X/Z readings or the accumulated grand
total. A cash expense paid from the register drawer is linked to the open
cashier shift so the drawer's expected cash still reconciles at close.
"""

from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


EXPENSE_CATEGORIES = (
    "stock_purchase",
    "delivery_fee",
    "transport",
    "supplies",
    "utilities",
    "rent",
    "repairs",
    "other",
)
PAYMENT_SOURCES = ("drawer", "separate")
PAYMENT_METHODS = ("cash", "gcash", "bank_transfer", "check", "card", "other")


class Expense(db.Model):
    __tablename__ = "expenses"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    # Business account the record belongs to (see organizations.account_user_id).
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_by_membership_id = db.Column(db.Integer, nullable=True)
    recorded_by = db.Column(db.String(150))

    expense_date = db.Column(db.Date, nullable=False)
    category = db.Column(db.String(30), nullable=False)
    supplier_id = db.Column(db.Integer, nullable=True)
    reference_number = db.Column(db.String(100))
    description = db.Column(db.Text)
    amount = db.Column(db.Numeric(14, 2), nullable=False)

    paid_from = db.Column(db.String(20), nullable=False)
    payment_method = db.Column(db.String(20), nullable=False, default="cash")
    terminal_id = db.Column(db.Integer, nullable=True)
    cashier_shift_id = db.Column(db.Integer, nullable=True)

    receipt_storage_path = db.Column(db.String(500))

    status = db.Column(db.String(10), nullable=False, default="active")
    voided_at = db.Column(db.DateTime(timezone=True))
    voided_by = db.Column(db.String(150))
    void_reason = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    items = db.relationship(
        "ExpenseItem",
        backref="expense",
        lazy="selectin",
        order_by="ExpenseItem.id",
    )

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            ondelete="RESTRICT", name="fk_expense_org",
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_expense_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["supplier_id"], ["suppliers.id"],
            ondelete="RESTRICT", name="fk_expense_supplier",
        ),
        db.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id",
                "cashier_shifts.organization_id",
                "cashier_shifts.branch_id",
                "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT", name="fk_expense_shift_tenant",
        ),
        db.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_expense_actor_org",
        ),
        db.CheckConstraint("amount > 0", name="ck_expense_amount_positive"),
        db.CheckConstraint(
            "category IN ('stock_purchase', 'delivery_fee', 'transport', 'supplies', "
            "'utilities', 'rent', 'repairs', 'other')",
            name="ck_expense_category",
        ),
        db.CheckConstraint(
            "paid_from IN ('drawer', 'separate')", name="ck_expense_paid_from"
        ),
        db.CheckConstraint(
            "paid_from <> 'drawer' OR (cashier_shift_id IS NOT NULL "
            "AND terminal_id IS NOT NULL AND payment_method = 'cash')",
            name="ck_expense_drawer_needs_shift",
        ),
        db.CheckConstraint(
            "status IN ('active', 'voided')", name="ck_expense_status"
        ),
        db.Index(
            "ix_expenses_org_branch_date", "organization_id", "branch_id", "expense_date"
        ),
        db.Index("ix_expenses_supplier", "supplier_id"),
        db.Index("ix_expenses_shift", "cashier_shift_id"),
    )


class ExpenseItem(db.Model):
    """A line received in a delivery; optionally restocks a product."""

    __tablename__ = "expense_items"

    id = db.Column(db.Integer, primary_key=True)
    expense_id = db.Column(
        db.Integer,
        db.ForeignKey("expenses.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=True)
    description = db.Column(db.String(255), nullable=False)
    quantity = db.Column(db.Numeric(12, 3), nullable=False)
    unit = db.Column(db.String(20))
    unit_cost = db.Column(db.Numeric(12, 2))
    restocked = db.Column(db.Boolean, nullable=False, default=False)

    __table_args__ = (
        db.CheckConstraint("quantity > 0", name="ck_expense_item_quantity_positive"),
        db.CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0", name="ck_expense_item_unit_cost"
        ),
    )
