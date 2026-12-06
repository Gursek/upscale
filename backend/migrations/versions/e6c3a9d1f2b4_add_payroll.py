"""Payroll: employees, pay columns, vale and pay runs.

Revision ID: e6c3a9d1f2b4
Revises: d4b8f2a6c1e3
Create Date: 2026-12-06

Additive: five new tables. The downgrade refuses to run while any employee
exists, so payroll history is never dropped by accident.
"""

from alembic import op
import sqlalchemy as sa


revision = "e6c3a9d1f2b4"
down_revision = "d4b8f2a6c1e3"
branch_labels = None
depends_on = None


def _now():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def _org_fk(name):
    return sa.ForeignKeyConstraint(
        ["organization_id"], ["organizations.id"], ondelete="RESTRICT", name=name
    )


def _branch_fk(name):
    return sa.ForeignKeyConstraint(
        ["branch_id", "organization_id"],
        ["branches.id", "branches.organization_id"],
        ondelete="RESTRICT", name=name,
    )


def _shift_fk(name):
    return sa.ForeignKeyConstraint(
        ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
        [
            "cashier_shifts.id",
            "cashier_shifts.organization_id",
            "cashier_shifts.branch_id",
            "cashier_shifts.terminal_id",
        ],
        ondelete="RESTRICT", name=name,
    )


def _drawer_check(name):
    return sa.CheckConstraint(
        "paid_from IS NULL OR paid_from <> 'drawer' OR (cashier_shift_id IS NOT NULL "
        "AND terminal_id IS NOT NULL AND payment_method = 'cash')",
        name=name,
    )


def upgrade():
    op.create_table(
        "employees",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("membership_id", sa.Integer(), nullable=True),
        sa.Column("full_name", sa.String(150), nullable=False),
        sa.Column("position", sa.String(100)),
        sa.Column("daily_rate", sa.Numeric(12, 2), nullable=False),
        sa.Column("hours_per_day", sa.Numeric(4, 2), nullable=False, server_default="8"),
        sa.Column("start_date", sa.Date()),
        sa.Column("tin", sa.String(20)),
        sa.Column("sss_number", sa.String(20)),
        sa.Column("philhealth_number", sa.String(20)),
        sa.Column("pagibig_number", sa.String(20)),
        sa.Column("excluded_components", sa.Text()),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        _now(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        _org_fk("fk_employee_org"),
        _branch_fk("fk_employee_branch_org"),
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_employee_membership_org",
        ),
        sa.CheckConstraint("daily_rate >= 0", name="ck_employee_daily_rate"),
        sa.CheckConstraint(
            "hours_per_day > 0 AND hours_per_day <= 24", name="ck_employee_hours_per_day"
        ),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_employee_status"),
    )
    op.create_index("ix_employees_org_branch", "employees", ["organization_id", "branch_id"])

    op.create_table(
        "payroll_components",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("base", sa.String(10), nullable=False, server_default="gross"),
        sa.Column("basis_period", sa.String(10), nullable=False, server_default="run"),
        sa.Column("schedule", sa.String(15), nullable=False, server_default="every_run"),
        sa.Column("rate", sa.Numeric(9, 4)),
        sa.Column("amount", sa.Numeric(12, 2)),
        sa.Column("min_base", sa.Numeric(12, 2)),
        sa.Column("max_base", sa.Numeric(12, 2)),
        sa.Column("round_base_to", sa.Numeric(12, 2)),
        sa.Column("brackets", sa.Text()),
        sa.Column("pre_tax", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _now(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        _org_fk("fk_payroll_component_org"),
        sa.CheckConstraint("kind IN ('earning', 'deduction')", name="ck_payroll_component_kind"),
        sa.CheckConstraint(
            "method IN ('fixed', 'percent', 'bracket', 'manual')",
            name="ck_payroll_component_method",
        ),
        sa.CheckConstraint(
            "base IN ('basic', 'gross', 'taxable')", name="ck_payroll_component_base"
        ),
        sa.CheckConstraint(
            "basis_period IN ('run', 'monthly')", name="ck_payroll_component_period"
        ),
        sa.CheckConstraint(
            "schedule IN ('every_run', 'first_cutoff', 'second_cutoff')",
            name="ck_payroll_component_schedule",
        ),
    )
    op.create_index("ix_payroll_components_org", "payroll_components", ["organization_id"])

    op.create_table(
        "cash_advances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "employee_id", sa.Integer(),
            sa.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("created_by_membership_id", sa.Integer()),
        sa.Column("recorded_by", sa.String(150)),
        sa.Column("advance_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("paid_from", sa.String(20), nullable=False),
        sa.Column("payment_method", sa.String(20), nullable=False, server_default="cash"),
        sa.Column("terminal_id", sa.Integer()),
        sa.Column("cashier_shift_id", sa.Integer()),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        sa.Column("voided_at", sa.DateTime(timezone=True)),
        sa.Column("voided_by", sa.String(150)),
        sa.Column("void_reason", sa.Text()),
        _now(),
        _org_fk("fk_cash_advance_org"),
        _branch_fk("fk_cash_advance_branch_org"),
        _shift_fk("fk_cash_advance_shift_tenant"),
        sa.CheckConstraint("amount > 0", name="ck_cash_advance_amount_positive"),
        sa.CheckConstraint(
            "paid_from IN ('drawer', 'separate')", name="ck_cash_advance_paid_from"
        ),
        _drawer_check("ck_cash_advance_drawer_needs_shift"),
        sa.CheckConstraint("status IN ('active', 'voided')", name="ck_cash_advance_status"),
    )
    op.create_index("ix_cash_advances_employee", "cash_advances", ["employee_id"])
    op.create_index("ix_cash_advances_shift", "cash_advances", ["cashier_shift_id"])

    op.create_table(
        "pay_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_by_membership_id", sa.Integer()),
        sa.Column("created_by", sa.String(150)),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("cutoff", sa.Integer(), nullable=False),
        sa.Column("pay_date", sa.Date()),
        sa.Column("overtime_rate", sa.Numeric(5, 2), nullable=False, server_default="1.25"),
        sa.Column("notes", sa.Text()),
        sa.Column("status", sa.String(10), nullable=False, server_default="draft"),
        sa.Column("component_snapshot", sa.Text()),
        sa.Column("total_gross", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("total_deductions", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("total_net", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("finalized_at", sa.DateTime(timezone=True)),
        sa.Column("finalized_by", sa.String(150)),
        sa.Column("voided_at", sa.DateTime(timezone=True)),
        sa.Column("voided_by", sa.String(150)),
        sa.Column("void_reason", sa.Text()),
        _now(),
        _org_fk("fk_pay_run_org"),
        _branch_fk("fk_pay_run_branch_org"),
        sa.CheckConstraint("period_end >= period_start", name="ck_pay_run_period"),
        sa.CheckConstraint("cutoff IN (1, 2)", name="ck_pay_run_cutoff"),
        sa.CheckConstraint("overtime_rate >= 1", name="ck_pay_run_overtime_rate"),
        sa.CheckConstraint(
            "status IN ('draft', 'finalized', 'voided')", name="ck_pay_run_status"
        ),
    )
    op.create_index(
        "ix_pay_runs_org_branch_period", "pay_runs",
        ["organization_id", "branch_id", "period_start"],
    )

    op.create_table(
        "pay_run_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "pay_run_id", sa.Integer(),
            sa.ForeignKey("pay_runs.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column(
            "employee_id", sa.Integer(),
            sa.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("employee_name", sa.String(150), nullable=False),
        sa.Column("position", sa.String(100)),
        sa.Column("daily_rate", sa.Numeric(12, 2), nullable=False),
        sa.Column("hours_per_day", sa.Numeric(4, 2), nullable=False, server_default="8"),
        sa.Column("days_worked", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("overtime_hours", sa.Numeric(7, 2), nullable=False, server_default="0"),
        sa.Column("other_earnings", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("other_earnings_note", sa.String(150)),
        sa.Column("other_deductions", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("other_deductions_note", sa.String(150)),
        sa.Column("advance_deduction", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column(
            "advance_overridden", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("overrides", sa.Text()),
        sa.Column("basic_pay", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("overtime_pay", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("gross_pay", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("taxable_income", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("total_deductions", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("net_pay", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("components", sa.Text()),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("paid_by", sa.String(150)),
        sa.Column("paid_from", sa.String(20)),
        sa.Column("payment_method", sa.String(20)),
        sa.Column("terminal_id", sa.Integer()),
        sa.Column("cashier_shift_id", sa.Integer()),
        _shift_fk("fk_pay_run_line_shift_tenant"),
        sa.CheckConstraint("days_worked >= 0", name="ck_pay_run_line_days"),
        sa.CheckConstraint("overtime_hours >= 0", name="ck_pay_run_line_overtime"),
        sa.CheckConstraint("other_earnings >= 0", name="ck_pay_run_line_other_earnings"),
        sa.CheckConstraint("other_deductions >= 0", name="ck_pay_run_line_other_deductions"),
        sa.CheckConstraint("advance_deduction >= 0", name="ck_pay_run_line_advance"),
        sa.CheckConstraint(
            "paid_from IS NULL OR paid_from IN ('drawer', 'separate')",
            name="ck_pay_run_line_paid_from",
        ),
        _drawer_check("ck_pay_run_line_drawer_needs_shift"),
        sa.UniqueConstraint("pay_run_id", "employee_id", name="uq_pay_run_line_employee"),
    )
    op.create_index("ix_pay_run_lines_run", "pay_run_lines", ["pay_run_id"])
    op.create_index("ix_pay_run_lines_employee", "pay_run_lines", ["employee_id"])
    op.create_index("ix_pay_run_lines_shift", "pay_run_lines", ["cashier_shift_id"])


def downgrade():
    count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM employees")).scalar()
    if count:
        raise RuntimeError("Cannot downgrade: payroll employees exist")
    for index, table in (
        ("ix_pay_run_lines_shift", "pay_run_lines"),
        ("ix_pay_run_lines_employee", "pay_run_lines"),
        ("ix_pay_run_lines_run", "pay_run_lines"),
    ):
        op.drop_index(index, table_name=table)
    op.drop_table("pay_run_lines")
    op.drop_index("ix_pay_runs_org_branch_period", table_name="pay_runs")
    op.drop_table("pay_runs")
    op.drop_index("ix_cash_advances_shift", table_name="cash_advances")
    op.drop_index("ix_cash_advances_employee", table_name="cash_advances")
    op.drop_table("cash_advances")
    op.drop_index("ix_payroll_components_org", table_name="payroll_components")
    op.drop_table("payroll_components")
    op.drop_index("ix_employees_org_branch", table_name="employees")
    op.drop_table("employees")
