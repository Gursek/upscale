"""Expenses (supplier deliveries) and supplier details.

Revision ID: d4b8f2a6c1e3
Revises: c7a1e5f3b9d2
Create Date: 2026-12-06

Additive: two new tables and three nullable supplier columns. The downgrade
refuses to run while any expense exists, so expense history is never dropped
by accident.
"""

from alembic import op
import sqlalchemy as sa


revision = "d4b8f2a6c1e3"
down_revision = "c7a1e5f3b9d2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("suppliers", sa.Column("address", sa.String(length=255), nullable=True))
    op.add_column("suppliers", sa.Column("tin", sa.String(length=20), nullable=True))
    op.add_column("suppliers", sa.Column("payment_terms", sa.String(length=100), nullable=True))

    op.create_table(
        "expenses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_by_membership_id", sa.Integer(), nullable=True),
        sa.Column("recorded_by", sa.String(length=150), nullable=True),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("supplier_id", sa.Integer(), nullable=True),
        sa.Column("reference_number", sa.String(length=100), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("paid_from", sa.String(length=20), nullable=False),
        sa.Column("payment_method", sa.String(length=20), nullable=False, server_default="cash"),
        sa.Column("terminal_id", sa.Integer(), nullable=True),
        sa.Column("cashier_shift_id", sa.Integer(), nullable=True),
        sa.Column("receipt_storage_path", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False, server_default="active"),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_by", sa.String(length=150), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            ondelete="RESTRICT", name="fk_expense_org",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_expense_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"], ["suppliers.id"],
            ondelete="RESTRICT", name="fk_expense_supplier",
        ),
        sa.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id",
                "cashier_shifts.organization_id",
                "cashier_shifts.branch_id",
                "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT", name="fk_expense_shift_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_expense_actor_org",
        ),
        sa.CheckConstraint("amount > 0", name="ck_expense_amount_positive"),
        sa.CheckConstraint(
            "category IN ('stock_purchase', 'delivery_fee', 'transport', 'supplies', "
            "'utilities', 'rent', 'repairs', 'other')",
            name="ck_expense_category",
        ),
        sa.CheckConstraint("paid_from IN ('drawer', 'separate')", name="ck_expense_paid_from"),
        sa.CheckConstraint(
            "paid_from <> 'drawer' OR (cashier_shift_id IS NOT NULL "
            "AND terminal_id IS NOT NULL AND payment_method = 'cash')",
            name="ck_expense_drawer_needs_shift",
        ),
        sa.CheckConstraint("status IN ('active', 'voided')", name="ck_expense_status"),
    )
    op.create_index(
        "ix_expenses_org_branch_date", "expenses",
        ["organization_id", "branch_id", "expense_date"],
    )
    op.create_index("ix_expenses_supplier", "expenses", ["supplier_id"])
    op.create_index("ix_expenses_shift", "expenses", ["cashier_shift_id"])

    op.create_table(
        "expense_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "expense_id", sa.Integer(),
            sa.ForeignKey("expenses.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("quantity", sa.Numeric(12, 3), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=True),
        sa.Column("restocked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("quantity > 0", name="ck_expense_item_quantity_positive"),
        sa.CheckConstraint(
            "unit_cost IS NULL OR unit_cost >= 0", name="ck_expense_item_unit_cost"
        ),
    )
    op.create_index("ix_expense_items_expense_id", "expense_items", ["expense_id"])


def downgrade():
    count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM expenses")).scalar()
    if count:
        raise RuntimeError("Cannot downgrade: expenses exist")
    op.drop_index("ix_expense_items_expense_id", table_name="expense_items")
    op.drop_table("expense_items")
    op.drop_index("ix_expenses_shift", table_name="expenses")
    op.drop_index("ix_expenses_supplier", table_name="expenses")
    op.drop_index("ix_expenses_org_branch_date", table_name="expenses")
    op.drop_table("expenses")
    op.drop_column("suppliers", "payment_terms")
    op.drop_column("suppliers", "tin")
    op.drop_column("suppliers", "address")
