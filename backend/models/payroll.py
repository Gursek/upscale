"""Payroll: employees, editable pay columns, cash advances (vale) and pay runs.

Payroll never touches sales, invoices, X/Z readings or the grand total.
Cash that leaves the register drawer (a vale or a salary paid from the
drawer) is tied to the open cashier shift so the drawer still reconciles.

A finalized pay run is locked: its lines keep the amounts and a snapshot of
the columns used, so later edits to rates or columns never change it.
"""

import json
from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


EMPLOYEE_STATUSES = ("active", "inactive")
COMPONENT_KINDS = ("earning", "deduction")
COMPONENT_METHODS = ("fixed", "percent", "bracket", "manual")
COMPONENT_BASES = ("basic", "gross", "taxable")
COMPONENT_PERIODS = ("run", "monthly")
COMPONENT_SCHEDULES = ("every_run", "first_cutoff", "second_cutoff")
PAY_RUN_STATUSES = ("draft", "finalized", "voided")
PAYMENT_SOURCES = ("drawer", "separate")
PAYMENT_METHODS = ("cash", "gcash", "bank_transfer", "check", "other")


def _drawer_constraint(name):
    return db.CheckConstraint(
        "paid_from IS NULL OR paid_from <> 'drawer' OR (cashier_shift_id IS NOT NULL "
        "AND terminal_id IS NOT NULL AND payment_method = 'cash')",
        name=name,
    )


def _shift_fk(name):
    return db.ForeignKeyConstraint(
        ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
        [
            "cashier_shifts.id",
            "cashier_shifts.organization_id",
            "cashier_shifts.branch_id",
            "cashier_shifts.terminal_id",
        ],
        ondelete="RESTRICT",
        name=name,
    )


class Employee(db.Model):
    __tablename__ = "employees"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    membership_id = db.Column(db.Integer, nullable=True)

    full_name = db.Column(db.String(150), nullable=False)
    position = db.Column(db.String(100))
    daily_rate = db.Column(db.Numeric(12, 2), nullable=False)
    hours_per_day = db.Column(db.Numeric(4, 2), nullable=False, default=8)
    start_date = db.Column(db.Date)
    tin = db.Column(db.String(20))
    sss_number = db.Column(db.String(20))
    philhealth_number = db.Column(db.String(20))
    pagibig_number = db.Column(db.String(20))
    # JSON list of payroll_components ids this person is not subject to.
    excluded_components = db.Column(db.Text)
    status = db.Column(db.String(10), nullable=False, default="active")

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT", name="fk_employee_org",
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_employee_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT", name="fk_employee_membership_org",
        ),
        db.CheckConstraint("daily_rate >= 0", name="ck_employee_daily_rate"),
        db.CheckConstraint("hours_per_day > 0 AND hours_per_day <= 24", name="ck_employee_hours_per_day"),
        db.CheckConstraint("status IN ('active', 'inactive')", name="ck_employee_status"),
        db.Index("ix_employees_org_branch", "organization_id", "branch_id"),
    )

    @property
    def excluded_component_ids(self):
        try:
            return {int(i) for i in json.loads(self.excluded_components or "[]")}
        except (TypeError, ValueError):
            return set()


class PayrollComponent(db.Model):
    """A column on the payslip the owner can add, edit or remove."""

    __tablename__ = "payroll_components"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    name = db.Column(db.String(80), nullable=False)
    kind = db.Column(db.String(10), nullable=False)
    method = db.Column(db.String(10), nullable=False)
    base = db.Column(db.String(10), nullable=False, default="gross")
    basis_period = db.Column(db.String(10), nullable=False, default="run")
    schedule = db.Column(db.String(15), nullable=False, default="every_run")
    rate = db.Column(db.Numeric(9, 4))          # percent, e.g. 5.0000 = 5%
    amount = db.Column(db.Numeric(12, 2))       # fixed amount
    min_base = db.Column(db.Numeric(12, 2))
    max_base = db.Column(db.Numeric(12, 2))
    round_base_to = db.Column(db.Numeric(12, 2))
    brackets = db.Column(db.Text)               # JSON [{"over", "fixed", "rate"}]
    # Earning: not taxable. Deduction: taken off before withholding tax.
    pre_tax = db.Column(db.Boolean, nullable=False, default=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT", name="fk_payroll_component_org",
        ),
        db.CheckConstraint("kind IN ('earning', 'deduction')", name="ck_payroll_component_kind"),
        db.CheckConstraint(
            "method IN ('fixed', 'percent', 'bracket', 'manual')", name="ck_payroll_component_method"
        ),
        db.CheckConstraint("base IN ('basic', 'gross', 'taxable')", name="ck_payroll_component_base"),
        db.CheckConstraint("basis_period IN ('run', 'monthly')", name="ck_payroll_component_period"),
        db.CheckConstraint(
            "schedule IN ('every_run', 'first_cutoff', 'second_cutoff')",
            name="ck_payroll_component_schedule",
        ),
        db.Index("ix_payroll_components_org", "organization_id"),
    )

    @property
    def bracket_rows(self):
        try:
            return json.loads(self.brackets or "[]")
        except (TypeError, ValueError):
            return []


class CashAdvance(db.Model):
    """A vale. Deducted from later pay runs until fully repaid."""

    __tablename__ = "cash_advances"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False)
    created_by_membership_id = db.Column(db.Integer, nullable=True)
    recorded_by = db.Column(db.String(150))

    advance_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    notes = db.Column(db.Text)
    paid_from = db.Column(db.String(20), nullable=False)
    payment_method = db.Column(db.String(20), nullable=False, default="cash")
    terminal_id = db.Column(db.Integer, nullable=True)
    cashier_shift_id = db.Column(db.Integer, nullable=True)

    status = db.Column(db.String(10), nullable=False, default="active")
    voided_at = db.Column(db.DateTime(timezone=True))
    voided_by = db.Column(db.String(150))
    void_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    employee = db.relationship("Employee", lazy="joined")

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT", name="fk_cash_advance_org",
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_cash_advance_branch_org",
        ),
        _shift_fk("fk_cash_advance_shift_tenant"),
        db.CheckConstraint("amount > 0", name="ck_cash_advance_amount_positive"),
        db.CheckConstraint("paid_from IN ('drawer', 'separate')", name="ck_cash_advance_paid_from"),
        _drawer_constraint("ck_cash_advance_drawer_needs_shift"),
        db.CheckConstraint("status IN ('active', 'voided')", name="ck_cash_advance_status"),
        db.Index("ix_cash_advances_employee", "employee_id"),
        db.Index("ix_cash_advances_shift", "cashier_shift_id"),
    )


class PayRun(db.Model):
    __tablename__ = "pay_runs"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_by_membership_id = db.Column(db.Integer, nullable=True)
    created_by = db.Column(db.String(150))

    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    cutoff = db.Column(db.Integer, nullable=False)   # 1 = 1st-15th, 2 = 16th-end
    pay_date = db.Column(db.Date)
    overtime_rate = db.Column(db.Numeric(5, 2), nullable=False, default=1.25)
    notes = db.Column(db.Text)

    status = db.Column(db.String(10), nullable=False, default="draft")
    component_snapshot = db.Column(db.Text)          # JSON, set at finalize
    total_gross = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    total_deductions = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    total_net = db.Column(db.Numeric(14, 2), nullable=False, default=0)

    finalized_at = db.Column(db.DateTime(timezone=True))
    finalized_by = db.Column(db.String(150))
    voided_at = db.Column(db.DateTime(timezone=True))
    voided_by = db.Column(db.String(150))
    void_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    lines = db.relationship(
        "PayRunLine", backref="pay_run", lazy="selectin", order_by="PayRunLine.employee_name",
    )

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT", name="fk_pay_run_org",
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_pay_run_branch_org",
        ),
        db.CheckConstraint("period_end >= period_start", name="ck_pay_run_period"),
        db.CheckConstraint("cutoff IN (1, 2)", name="ck_pay_run_cutoff"),
        db.CheckConstraint("overtime_rate >= 1", name="ck_pay_run_overtime_rate"),
        db.CheckConstraint("status IN ('draft', 'finalized', 'voided')", name="ck_pay_run_status"),
        db.Index("ix_pay_runs_org_branch_period", "organization_id", "branch_id", "period_start"),
    )


class PayRunLine(db.Model):
    """One employee's payslip in a pay run."""

    __tablename__ = "pay_run_lines"

    id = db.Column(db.Integer, primary_key=True)
    pay_run_id = db.Column(db.Integer, db.ForeignKey("pay_runs.id", ondelete="RESTRICT"), nullable=False)
    organization_id = db.Column(db.Integer, nullable=False)
    branch_id = db.Column(db.Integer, nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False)
    employee_name = db.Column(db.String(150), nullable=False)
    position = db.Column(db.String(100))
    daily_rate = db.Column(db.Numeric(12, 2), nullable=False)
    hours_per_day = db.Column(db.Numeric(4, 2), nullable=False, default=8)

    # Owner inputs
    days_worked = db.Column(db.Numeric(6, 2), nullable=False, default=0)
    overtime_hours = db.Column(db.Numeric(7, 2), nullable=False, default=0)
    other_earnings = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    other_earnings_note = db.Column(db.String(150))
    other_deductions = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    other_deductions_note = db.Column(db.String(150))
    advance_deduction = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    advance_overridden = db.Column(db.Boolean, nullable=False, default=False)
    overrides = db.Column(db.Text)                   # JSON {component_id: amount}

    # Results
    basic_pay = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    overtime_pay = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    gross_pay = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    taxable_income = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    total_deductions = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    net_pay = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    components = db.Column(db.Text)                  # JSON results per column

    # Payment
    paid_at = db.Column(db.DateTime(timezone=True))
    paid_by = db.Column(db.String(150))
    paid_from = db.Column(db.String(20))
    payment_method = db.Column(db.String(20))
    terminal_id = db.Column(db.Integer, nullable=True)
    cashier_shift_id = db.Column(db.Integer, nullable=True)

    __table_args__ = (
        _shift_fk("fk_pay_run_line_shift_tenant"),
        db.CheckConstraint("days_worked >= 0", name="ck_pay_run_line_days"),
        db.CheckConstraint("overtime_hours >= 0", name="ck_pay_run_line_overtime"),
        db.CheckConstraint("other_earnings >= 0", name="ck_pay_run_line_other_earnings"),
        db.CheckConstraint("other_deductions >= 0", name="ck_pay_run_line_other_deductions"),
        db.CheckConstraint("advance_deduction >= 0", name="ck_pay_run_line_advance"),
        db.CheckConstraint(
            "paid_from IS NULL OR paid_from IN ('drawer', 'separate')", name="ck_pay_run_line_paid_from"
        ),
        _drawer_constraint("ck_pay_run_line_drawer_needs_shift"),
        db.UniqueConstraint("pay_run_id", "employee_id", name="uq_pay_run_line_employee"),
        db.Index("ix_pay_run_lines_run", "pay_run_id"),
        db.Index("ix_pay_run_lines_employee", "employee_id"),
        db.Index("ix_pay_run_lines_shift", "cashier_shift_id"),
    )

    @property
    def override_map(self):
        try:
            return {int(k): v for k, v in json.loads(self.overrides or "{}").items()}
        except (TypeError, ValueError, AttributeError):
            return {}

    @property
    def component_results(self):
        try:
            return json.loads(self.components or "[]")
        except (TypeError, ValueError):
            return []
