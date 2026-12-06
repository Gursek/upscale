"""Payroll calculations. Pure functions, no database access.

A payslip is computed in this order:

1. Basic pay = days worked x daily rate.
   Overtime pay = hours x (daily rate / hours per day) x overtime rate.
2. Earning columns are added: gross = basic + overtime + other earnings + earnings.
3. Deduction columns whose base is basic or gross are computed.
4. Taxable income = gross - non-taxable earnings - deductions marked pre-tax.
5. Deduction columns whose base is taxable income (e.g. withholding tax).
6. Vale (cash advance) and other deductions, then net pay.

Columns with a monthly basis (SSS, PhilHealth, Pag-IBIG are set per month)
estimate the month as twice this cutoff's pay. On the 2nd cutoff, when the
same person's 1st-cutoff payslip of that month is finalized, the real
monthly total is used and the 2nd cutoff deducts the balance.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0")


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def dec(value) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(value))


@dataclass
class ComponentSpec:
    id: int
    name: str
    kind: str
    method: str
    base: str = "gross"
    basis_period: str = "run"
    schedule: str = "every_run"
    rate: Decimal | None = None
    amount: Decimal | None = None
    min_base: Decimal | None = None
    max_base: Decimal | None = None
    round_base_to: Decimal | None = None
    brackets: list = field(default_factory=list)
    pre_tax: bool = False
    sort_order: int = 0

    @classmethod
    def from_model(cls, c):
        return cls(
            id=c.id, name=c.name, kind=c.kind, method=c.method, base=c.base,
            basis_period=c.basis_period, schedule=c.schedule,
            rate=dec(c.rate), amount=dec(c.amount), min_base=dec(c.min_base),
            max_base=dec(c.max_base), round_base_to=dec(c.round_base_to),
            brackets=c.bracket_rows, pre_tax=bool(c.pre_tax), sort_order=c.sort_order or 0,
        )

    @classmethod
    def from_dict(cls, d):
        return cls(
            id=d["id"], name=d["name"], kind=d["kind"], method=d["method"],
            base=d.get("base", "gross"), basis_period=d.get("basis_period", "run"),
            schedule=d.get("schedule", "every_run"), rate=dec(d.get("rate")),
            amount=dec(d.get("amount")), min_base=dec(d.get("min_base")),
            max_base=dec(d.get("max_base")), round_base_to=dec(d.get("round_base_to")),
            brackets=d.get("brackets") or [], pre_tax=bool(d.get("pre_tax")),
            sort_order=d.get("sort_order", 0),
        )


@dataclass
class LineInput:
    daily_rate: Decimal
    hours_per_day: Decimal = Decimal("8")
    days_worked: Decimal = ZERO
    overtime_hours: Decimal = ZERO
    other_earnings: Decimal = ZERO
    other_deductions: Decimal = ZERO
    # None = deduct as much of the outstanding vale as net pay allows.
    advance_deduction: Decimal | None = None
    outstanding_advance: Decimal = ZERO
    overrides: dict = field(default_factory=dict)      # component id -> amount
    excluded: set = field(default_factory=set)         # component ids


@dataclass
class PriorCutoff:
    """The same person's finalized 1st-cutoff payslip in this month."""

    basic: Decimal
    gross: Decimal
    taxable: Decimal
    amounts: dict                                       # component id -> amount


def _shape_base(spec: ComponentSpec, base: Decimal) -> Decimal:
    if base <= 0:
        return ZERO
    if spec.round_base_to and spec.round_base_to > 0:
        step = spec.round_base_to
        base = (base / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step
    if spec.min_base is not None and base < spec.min_base:
        base = spec.min_base
    if spec.max_base is not None and base > spec.max_base:
        base = spec.max_base
    return base


def bracket_amount(rows, base: Decimal) -> Decimal:
    """rows: [{"over": n, "fixed": n, "rate": percent}]; the highest row whose
    ``over`` is at or below the base applies: fixed + rate% of the excess."""
    chosen = None
    for row in sorted(rows, key=lambda r: Decimal(str(r.get("over", 0)))):
        if base >= Decimal(str(row.get("over", 0))):
            chosen = row
    if chosen is None:
        return ZERO
    over = Decimal(str(chosen.get("over", 0)))
    fixed = Decimal(str(chosen.get("fixed", 0) or 0))
    rate = Decimal(str(chosen.get("rate", 0) or 0))
    return fixed + (base - over) * rate / 100


def formula(spec: ComponentSpec, base: Decimal) -> Decimal:
    if spec.method == "fixed":
        return spec.amount or ZERO
    if spec.method == "manual":
        return ZERO
    shaped = _shape_base(spec, base)
    if shaped <= 0:
        return ZERO
    if spec.method == "percent":
        return shaped * (spec.rate or ZERO) / 100
    if spec.method == "bracket":
        return bracket_amount(spec.brackets, shaped)
    raise ValueError(f"Unknown method {spec.method}")


def component_amount(spec, run_base, *, cutoff, prior: PriorCutoff | None, prior_base):
    if spec.schedule == "first_cutoff" and cutoff != 1:
        return ZERO
    if spec.schedule == "second_cutoff" and cutoff != 2:
        return ZERO
    if spec.basis_period == "run":
        return formula(spec, run_base)

    true_up = cutoff == 2 and prior is not None
    monthly_base = (prior_base + run_base) if true_up else run_base * 2
    monthly = formula(spec, monthly_base)
    if spec.schedule != "every_run":
        return monthly
    if true_up:
        return max(ZERO, monthly - Decimal(str(prior.amounts.get(spec.id, 0))))
    return monthly / 2


def compute_line(line: LineInput, specs, *, cutoff: int, overtime_rate: Decimal,
                 prior: PriorCutoff | None = None) -> dict:
    rate = Decimal(str(line.daily_rate))
    basic = money(Decimal(str(line.days_worked)) * rate)
    hourly = rate / Decimal(str(line.hours_per_day or 8))
    overtime = money(Decimal(str(line.overtime_hours)) * hourly * Decimal(str(overtime_rate)))
    other_earnings = money(line.other_earnings)

    active = sorted(
        (s for s in specs if s.id not in line.excluded),
        key=lambda s: (s.sort_order, s.id),
    )
    results = {}

    def run(spec, bases):
        prior_bases = {
            "basic": prior.basic, "gross": prior.gross, "taxable": prior.taxable,
        } if prior else {}
        if spec.id in line.overrides and line.overrides[spec.id] not in (None, ""):
            value, overridden = money(line.overrides[spec.id]), True
        else:
            value = money(component_amount(
                spec, bases[spec.base], cutoff=cutoff, prior=prior,
                prior_base=prior_bases.get(spec.base, ZERO),
            ))
            overridden = False
        results[spec.id] = {
            "id": spec.id, "name": spec.name, "kind": spec.kind,
            "amount": value, "overridden": overridden, "pre_tax": spec.pre_tax,
            "manual": spec.method == "manual",
        }
        return value

    pre_earning_gross = basic + overtime + other_earnings
    base_before = {"basic": basic, "gross": pre_earning_gross, "taxable": pre_earning_gross}
    earnings = [run(s, base_before) for s in active if s.kind == "earning"]
    gross = pre_earning_gross + sum(earnings, ZERO)
    non_taxable = sum((results[s.id]["amount"] for s in active
                       if s.kind == "earning" and s.pre_tax), ZERO)

    deductions = [s for s in active if s.kind == "deduction"]
    bases = {"basic": basic, "gross": gross, "taxable": ZERO}
    for spec in deductions:
        if spec.base != "taxable":
            run(spec, bases)
    pre_tax = sum((results[s.id]["amount"] for s in deductions
                   if s.base != "taxable" and s.pre_tax), ZERO)
    taxable = max(ZERO, gross - non_taxable - pre_tax)
    bases["taxable"] = taxable
    for spec in deductions:
        if spec.base == "taxable":
            run(spec, bases)

    column_deductions = sum((results[s.id]["amount"] for s in deductions), ZERO)
    other_deductions = money(line.other_deductions)
    room = max(ZERO, gross - column_deductions - other_deductions)
    outstanding = money(line.outstanding_advance)
    if line.advance_deduction is None:
        advance = min(outstanding, room)
    else:
        advance = money(line.advance_deduction)
    total_deductions = column_deductions + other_deductions + advance

    def as_json(entry):
        return {**entry, "amount": float(entry["amount"])}

    return {
        "basic_pay": basic,
        "overtime_pay": overtime,
        "gross_pay": gross,
        "taxable_income": taxable,
        "advance_deduction": advance,
        "total_deductions": total_deductions,
        "net_pay": gross - total_deductions,
        "components": [as_json(results[s.id]) for s in active],
    }


# Starting points the owner can add and edit. Rates change: always check
# them against the latest SSS, PhilHealth, Pag-IBIG and BIR circulars.
COMPONENT_TEMPLATES = [
    {
        "key": "sss",
        "name": "SSS",
        "kind": "deduction",
        "method": "percent",
        "base": "gross",
        "basis_period": "monthly",
        "schedule": "every_run",
        "rate": "5",
        "min_base": "5000",
        "max_base": "35000",
        "round_base_to": "500",
        "pre_tax": True,
        "note": "Employee share 5% of the monthly salary credit (2025 table: "
                "P5,000-P35,000 in P500 steps).",
    },
    {
        "key": "philhealth",
        "name": "PhilHealth",
        "kind": "deduction",
        "method": "percent",
        "base": "basic",
        "basis_period": "monthly",
        "schedule": "every_run",
        "rate": "2.5",
        "min_base": "10000",
        "max_base": "100000",
        "pre_tax": True,
        "note": "Employee half of 5% of monthly basic salary "
                "(floor P10,000, ceiling P100,000).",
    },
    {
        "key": "pagibig",
        "name": "Pag-IBIG",
        "kind": "deduction",
        "method": "percent",
        "base": "basic",
        "basis_period": "monthly",
        "schedule": "every_run",
        "rate": "2",
        "max_base": "10000",
        "pre_tax": True,
        "note": "Employee 2% of monthly compensation, capped at P10,000 "
                "(P200 a month). 1% applies at P1,500 or less.",
    },
    {
        "key": "withholding",
        "name": "Withholding tax",
        "kind": "deduction",
        "method": "bracket",
        "base": "taxable",
        "basis_period": "run",
        "schedule": "every_run",
        "brackets": [
            {"over": 0, "fixed": 0, "rate": 0},
            {"over": 10417, "fixed": 0, "rate": 15},
            {"over": 16667, "fixed": 937.50, "rate": 20},
            {"over": 33333, "fixed": 4270.70, "rate": 25},
            {"over": 83333, "fixed": 16770.70, "rate": 30},
            {"over": 333333, "fixed": 91770.70, "rate": 35},
        ],
        "pre_tax": False,
        "note": "BIR semi-monthly table (2023 onwards). Minimum wage earners "
                "are exempt: exclude them from this column.",
    },
]
