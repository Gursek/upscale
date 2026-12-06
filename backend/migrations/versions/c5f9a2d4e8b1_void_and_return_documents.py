"""Numbered void slips and return (refund) slips.

Revision ID: c5f9a2d4e8b1
Revises: b3e8f1a5c7d2
Create Date: 2026-12-06

- void_documents: one numbered slip per voided invoice, in the issuing
  terminal's own void series.
- return_documents and return_lines: numbered return slips in the handling
  terminal's return series, with the refunded share of each tax line and,
  per line, whether the stock went back or was written off.
- terminals gains the two new series counters; x_readings and z_readings
  gain void and return totals and number ranges.

Invoices voided before this revision keep their status and reason but get
no slip (there was no numbered document then). The downgrade refuses while
any void or return slip exists.
"""

from alembic import op
import sqlalchemy as sa


revision = "c5f9a2d4e8b1"
down_revision = "b3e8f1a5c7d2"
branch_labels = None
depends_on = None


def _zero_int(name):
    return sa.Column(name, sa.Integer(), nullable=False, server_default="0")


def _money(name, default=True):
    return sa.Column(
        name, sa.Numeric(12, 2), nullable=False,
        **({"server_default": "0"} if default else {}),
    )


def _tenant_fks(prefix):
    return [
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT",
            name=f"{prefix}_organization_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"], ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name=f"fk_{prefix}_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT", name=f"fk_{prefix}_terminal_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id", "organization_id"], ["invoices.id", "invoices.organization_id"],
            ondelete="RESTRICT", name=f"fk_{prefix}_invoice_org",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name=f"fk_{prefix}_created_by_org",
        ),
    ]


def upgrade():
    for name in ("last_void_number", "void_reset_counter",
                 "last_return_number", "return_reset_counter"):
        op.add_column("terminals", _zero_int(name))

    for table in ("x_readings", "z_readings"):
        op.add_column(table, sa.Column(
            "void_amount", sa.Numeric(14, 2), nullable=False, server_default="0"))
        op.add_column(table, sa.Column("starting_void_no", sa.String(9)))
        op.add_column(table, sa.Column("ending_void_no", sa.String(9)))
        op.add_column(table, _zero_int("return_count"))
        op.add_column(table, sa.Column(
            "return_amount", sa.Numeric(14, 2), nullable=False, server_default="0"))
        op.add_column(table, sa.Column("starting_return_no", sa.String(9)))
        op.add_column(table, sa.Column("ending_return_no", sa.String(9)))

    op.create_table(
        "void_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("created_by_membership_id", sa.Integer()),
        sa.Column("document_number", sa.String(6), nullable=False),
        _zero_int("reset_counter"),
        sa.Column("reason", sa.Text(), nullable=False),
        _money("amount", default=False),
        sa.Column("voided_by", sa.String(150)),
        sa.Column("seller_snapshot_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.text("(now() AT TIME ZONE 'utc')")),
        *_tenant_fks("void_document"),
        sa.UniqueConstraint("terminal_id", "reset_counter", "document_number",
                            name="uq_void_document_terminal_series"),
    )
    op.create_index("ix_void_documents_terminal_created", "void_documents",
                    ["terminal_id", "created_at"])

    op.create_table(
        "return_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("cashier_shift_id", sa.Integer()),
        sa.Column("created_by_membership_id", sa.Integer()),
        sa.Column("document_number", sa.String(6), nullable=False),
        _zero_int("reset_counter"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("processed_by", sa.String(150)),
        _money("refund_amount", default=False),
        _money("gross_amount", default=False),
        _money("discount_amount"),
        _money("vatable_sales"),
        _money("vat_amount"),
        _money("vat_exempt_sales"),
        _money("zero_rated_sales"),
        _money("sspt_sales"),
        _money("percentage_tax_amount"),
        sa.Column("paid_from", sa.String(10), nullable=False),
        sa.Column("payment_method", sa.String(20), nullable=False, server_default="cash"),
        sa.Column("seller_snapshot_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.text("(now() AT TIME ZONE 'utc')")),
        *_tenant_fks("return_document"),
        sa.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            ["cashier_shifts.id", "cashier_shifts.organization_id",
             "cashier_shifts.branch_id", "cashier_shifts.terminal_id"],
            ondelete="RESTRICT", name="fk_return_document_shift_tenant",
        ),
        sa.UniqueConstraint("terminal_id", "reset_counter", "document_number",
                            name="uq_return_document_terminal_series"),
        sa.CheckConstraint("paid_from IN ('drawer', 'separate')",
                           name="ck_return_document_paid_from"),
        sa.CheckConstraint("paid_from <> 'drawer' OR cashier_shift_id IS NOT NULL",
                           name="ck_return_document_drawer_shift"),
        sa.CheckConstraint("refund_amount >= 0", name="ck_return_document_refund"),
    )
    op.create_index("ix_return_documents_terminal_created", "return_documents",
                    ["terminal_id", "created_at"])
    op.create_index("ix_return_documents_invoice", "return_documents", ["invoice_id"])

    op.create_table(
        "return_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("return_document_id", sa.Integer(), nullable=False),
        sa.Column("invoice_item_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer()),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("quantity", sa.Numeric(10, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(10, 2), nullable=False),
        _money("gross_amount", default=False),
        _money("refund_amount", default=False),
        sa.Column("tax_line_classification", sa.String(20), nullable=False),
        sa.Column("restocked", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.ForeignKeyConstraint(["return_document_id"], ["return_documents.id"],
                                ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["invoice_item_id"], ["invoice_items.id"],
                                ondelete="RESTRICT"),
        sa.CheckConstraint("quantity > 0", name="ck_return_line_quantity"),
    )
    op.create_index("ix_return_lines_invoice_item", "return_lines", ["invoice_item_id"])


def downgrade():
    bind = op.get_bind()
    count = bind.execute(sa.text(
        "SELECT (SELECT COUNT(*) FROM void_documents) + (SELECT COUNT(*) FROM return_documents)"
    )).scalar()
    if count:
        raise RuntimeError(
            f"Cannot drop void and return slips: {count} have been issued."
        )
    op.drop_table("return_lines")
    op.drop_table("return_documents")
    op.drop_table("void_documents")
    for table in ("x_readings", "z_readings"):
        for name in ("ending_return_no", "starting_return_no", "return_amount",
                     "return_count", "ending_void_no", "starting_void_no", "void_amount"):
            op.drop_column(table, name)
    for name in ("return_reset_counter", "last_return_number",
                 "void_reset_counter", "last_void_number"):
        op.drop_column("terminals", name)
