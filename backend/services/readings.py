from decimal import Decimal
from datetime import datetime, date

from models.db import db
from models.invoice import Invoice
from models.ejournal import XReading, ZReading
from models.terminal import Terminal
from models.user import User
from services.sales_documents import document_totals
from services.business_time import business_day_utc_bounds, business_today, utc_now_naive


def _aggregate_invoices(organization_id, branch_id, terminal_id, start_dt, end_dt):
    """Sum up one terminal's invoices in the given datetime range."""
    invoices = Invoice.query.filter(
        Invoice.organization_id == organization_id,
        Invoice.branch_id == branch_id,
        Invoice.terminal_id == terminal_id,
        Invoice.date_time >= start_dt,
        Invoice.date_time < end_dt,
    ).all()

    active = [inv for inv in invoices if inv.status == "active"]
    voided = [inv for inv in invoices if inv.status == "voided"]

    totals = {
        "total_sales": Decimal("0"),
        "vatable_sales": Decimal("0"),
        "vat_exempt_sales": Decimal("0"),
        "zero_rated_sales": Decimal("0"),
        "sspt_sales": Decimal("0"),
        "vat_amount": Decimal("0"),
        "percentage_tax_amount": Decimal("0"),
        "cash_sales": Decimal("0"),
        "transaction_count": len(active),
        "void_count": len(voided),
    }

    for inv in active:
        totals["total_sales"] += inv.total_amount
        totals["vatable_sales"] += inv.vatable_sales
        totals["vat_exempt_sales"] += inv.vat_exempt_sales
        totals["zero_rated_sales"] += inv.zero_rated_sales
        totals["sspt_sales"] += inv.sspt_sales
        totals["vat_amount"] += inv.vat_amount
        totals["percentage_tax_amount"] += inv.percentage_tax_amount
        if inv.payment_mode == "cash":
            totals["cash_sales"] += inv.total_amount

    # invoice number range — across both active and voided (sequence is continuous).
    # Order by reset counter first, so 01-000002 comes after 00-999999.
    all_for_numbering = sorted(invoices, key=lambda i: (i.reset_counter or 0, i.invoice_number))
    totals["starting_invoice_no"] = all_for_numbering[0].invoice_number if all_for_numbering else None
    totals["ending_invoice_no"] = all_for_numbering[-1].invoice_number if all_for_numbering else None

    return totals


class ReadingTerminalError(Exception):
    def __init__(self, message, status_code=400, code="TERMINAL_REQUIRED"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def resolve_reading_terminal(organization_id, branch_id, requested):
    """The terminal a reading is for.

    Readings are per machine. When the branch has one terminal the request
    may leave it out; with several, the person must say which one.
    """
    query = Terminal.query.filter_by(organization_id=organization_id, branch_id=branch_id)
    if requested not in (None, ""):
        try:
            terminal_id = int(requested)
        except (TypeError, ValueError) as exc:
            raise ReadingTerminalError("terminal_id must be a number", 400, "INVALID_TERMINAL_ID") from exc
        terminal = query.filter_by(id=terminal_id).first()
        if not terminal:
            raise ReadingTerminalError("Terminal not found in this branch", 404, "TERMINAL_NOT_FOUND")
        return terminal
    candidates = query.filter(Terminal.status != "retired").order_by(Terminal.id).limit(2).all()
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ReadingTerminalError("This branch has no terminal", 404, "TERMINAL_NOT_FOUND")
    raise ReadingTerminalError("Choose which terminal the reading is for")


def closing_z_reading(organization_id, branch_id, terminal_id, business_date):
    """The Z-Reading that closed this terminal's business date, if any.

    A Z-Reading from before per-terminal readings (no terminal) closed the
    whole branch, so it still counts.
    """
    query = ZReading.query.filter(
        ZReading.organization_id == organization_id,
        ZReading.branch_id == branch_id,
        ZReading.business_date == business_date,
    )
    if terminal_id is not None:
        query = query.filter(db.or_(
            ZReading.terminal_id == terminal_id, ZReading.terminal_id.is_(None)
        ))
    return query.order_by(ZReading.id).first()


def generate_x_reading(user_id, membership, terminal, shift_date=None):
    """
    Snapshot of sales so far for the given date (default: today).
    Can be generated multiple times per shift — does not close anything.
    """
    if shift_date is None:
        shift_date = business_today(User.query.get(user_id).business_day_cutoff)

    user = User.query.get(user_id)
    start_dt, end_dt = business_day_utc_bounds(shift_date, user.business_day_cutoff)

    branch_id = terminal.branch_id
    totals = _aggregate_invoices(
        membership.organization_id, branch_id, terminal.id, start_dt, end_dt
    )

    reading = XReading(
        user_id=user_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        terminal_id=terminal.id,
        generated_by_membership_id=membership.id,
        shift_date=shift_date,
        generated_at=utc_now_naive(),
        total_sales=totals["total_sales"],
        vatable_sales=totals["vatable_sales"],
        vat_exempt_sales=totals["vat_exempt_sales"],
        zero_rated_sales=totals["zero_rated_sales"],
        vat_amount=totals["vat_amount"],
        transaction_count=totals["transaction_count"],
        void_count=totals["void_count"],
        starting_invoice_no=totals["starting_invoice_no"],
        ending_invoice_no=totals["ending_invoice_no"],
        cash_sales=totals["cash_sales"],
        reset_counter=terminal.invoice_reset_counter or 0,
        **document_totals(terminal.id, start_dt, end_dt),
    )
    db.session.add(reading)
    db.session.flush()
    return reading, totals


def generate_z_reading(user_id, membership, terminal, business_date=None):
    """
    End-of-day report. Increments the Z-counter and accumulated grand total.
    Should be generated once per business day, after which no further sales
    for that date should be recorded.
    """
    if business_date is None:
        business_date = business_today(User.query.get(user_id).business_day_cutoff)

    user = User.query.get(user_id)
    start_dt, end_dt = business_day_utc_bounds(business_date, user.business_day_cutoff)

    branch_id = terminal.branch_id
    totals = _aggregate_invoices(
        membership.organization_id, branch_id, terminal.id, start_dt, end_dt
    )

    # The terminal's previous Z-Reading carries its counter and grand total.
    last_z = ZReading.query.filter_by(
        organization_id=membership.organization_id,
        terminal_id=terminal.id,
    ).order_by(ZReading.id.desc()).first()
    prev_accumulated = last_z.accumulated_grand_total if last_z else Decimal("0")
    next_z_counter = (last_z.z_counter + 1) if last_z else 1

    accumulated_grand_total = prev_accumulated + totals["total_sales"]

    reading = ZReading(
        user_id=user_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        terminal_id=terminal.id,
        generated_by_membership_id=membership.id,
        business_date=business_date,
        generated_at=utc_now_naive(),
        total_sales=totals["total_sales"],
        vatable_sales=totals["vatable_sales"],
        vat_exempt_sales=totals["vat_exempt_sales"],
        zero_rated_sales=totals["zero_rated_sales"],
        vat_amount=totals["vat_amount"],
        transaction_count=totals["transaction_count"],
        void_count=totals["void_count"],
        accumulated_grand_total=accumulated_grand_total,
        z_counter=next_z_counter,
        starting_invoice_no=totals["starting_invoice_no"],
        ending_invoice_no=totals["ending_invoice_no"],
        cash_sales=totals["cash_sales"],
        reset_counter=terminal.invoice_reset_counter or 0,
        **document_totals(terminal.id, start_dt, end_dt),
    )
    db.session.add(reading)
    db.session.flush()
    return reading, totals
