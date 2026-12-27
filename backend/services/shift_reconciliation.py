import json
from decimal import Decimal

from models.cashier_shift_adjustment import CashierShiftAdjustment
from models.db import db
from services.compliance import canonical_json


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def adjustment_to_dict(adjustment: CashierShiftAdjustment) -> dict:
    try:
        snapshot = json.loads(adjustment.snapshot_json or "{}")
    except (TypeError, ValueError):
        snapshot = {}
    return {
        "id": adjustment.id,
        "cashier_shift_id": adjustment.cashier_shift_id,
        "source_invoice_id": adjustment.source_invoice_id,
        "adjustment_type": adjustment.adjustment_type,
        "source_event_key": adjustment.source_event_key,
        "amount_delta": float(adjustment.amount_delta),
        "reason": adjustment.reason,
        "occurred_at": (
            adjustment.occurred_at.isoformat() if adjustment.occurred_at else None
        ),
        "recorded_at": (
            adjustment.recorded_at.isoformat() if adjustment.recorded_at else None
        ),
        "created_by_membership_id": adjustment.created_by_membership_id,
        "snapshot": snapshot,
    }


def shift_reconciliation(shift, *, include_adjustments=False, adjustment_totals=None) -> dict:
    """``adjustment_totals`` is an optional (total, count) already summed for
    this shift, so a list of shifts can sum them in one query."""
    query = CashierShiftAdjustment.query.filter_by(
        organization_id=shift.organization_id,
        branch_id=shift.branch_id,
        terminal_id=shift.terminal_id,
        cashier_shift_id=shift.id,
    )
    if include_adjustments:
        adjustments = query.order_by(
            CashierShiftAdjustment.occurred_at,
            CashierShiftAdjustment.id,
        ).all()
        adjustment_total = sum(
            (_money(item.amount_delta) for item in adjustments), Decimal("0.00")
        )
        adjustment_count = len(adjustments)
    elif adjustment_totals is not None:
        adjustments = []
        adjustment_total, adjustment_count = adjustment_totals
        adjustment_total = _money(adjustment_total)
    else:
        adjustments = []
        adjustment_total, adjustment_count = db.session.query(
            db.func.coalesce(db.func.sum(CashierShiftAdjustment.amount_delta), 0),
            db.func.count(CashierShiftAdjustment.id),
        ).filter(
            CashierShiftAdjustment.organization_id == shift.organization_id,
            CashierShiftAdjustment.branch_id == shift.branch_id,
            CashierShiftAdjustment.terminal_id == shift.terminal_id,
            CashierShiftAdjustment.cashier_shift_id == shift.id,
        ).one()
        adjustment_total = _money(adjustment_total)

    expected_at_close = (
        _money(shift.expected_cash) if shift.expected_cash is not None else None
    )
    counted_at_close = (
        _money(shift.counted_cash) if shift.counted_cash is not None else None
    )
    variance_at_close = (
        _money(shift.cash_variance) if shift.cash_variance is not None else None
    )
    reconciled_expected = (
        expected_at_close + adjustment_total
        if expected_at_close is not None
        else None
    )
    reconciled_variance = (
        counted_at_close - reconciled_expected
        if counted_at_close is not None and reconciled_expected is not None
        else None
    )

    result = {
        "expected_cash_at_close": (
            float(expected_at_close) if expected_at_close is not None else None
        ),
        "counted_cash_at_close": (
            float(counted_at_close) if counted_at_close is not None else None
        ),
        "cash_variance_at_close": (
            float(variance_at_close) if variance_at_close is not None else None
        ),
        "post_close_adjustment_total": float(adjustment_total),
        "reconciled_expected_cash": (
            float(reconciled_expected) if reconciled_expected is not None else None
        ),
        "reconciled_cash_variance": (
            float(reconciled_variance) if reconciled_variance is not None else None
        ),
        "adjustment_count": int(adjustment_count),
    }
    if include_adjustments:
        result["adjustments"] = [
            adjustment_to_dict(adjustment) for adjustment in adjustments
        ]
    return result


def adjustment_totals_for(shifts) -> dict:
    """(total, count) of post-close adjustments for each shift, in one query."""
    if not shifts:
        return {}
    rows = db.session.query(
        CashierShiftAdjustment.cashier_shift_id,
        CashierShiftAdjustment.organization_id,
        CashierShiftAdjustment.branch_id,
        CashierShiftAdjustment.terminal_id,
        db.func.coalesce(db.func.sum(CashierShiftAdjustment.amount_delta), 0),
        db.func.count(CashierShiftAdjustment.id),
    ).filter(
        CashierShiftAdjustment.cashier_shift_id.in_([shift.id for shift in shifts])
    ).group_by(
        CashierShiftAdjustment.cashier_shift_id,
        CashierShiftAdjustment.organization_id,
        CashierShiftAdjustment.branch_id,
        CashierShiftAdjustment.terminal_id,
    ).all()
    found = {tuple(row[:4]): (row[4], row[5]) for row in rows}
    return {
        shift.id: found.get(
            (shift.id, shift.organization_id, shift.branch_id, shift.terminal_id),
            (0, 0),
        )
        for shift in shifts
    }


def append_post_close_void_adjustment(
    *, invoice, shift, membership, reason, occurred_at
):
    if not shift or shift.status != "closed":
        return None

    amount_delta = (
        -_money(invoice.total_amount)
        if invoice.payment_mode == "cash"
        else Decimal("0.00")
    )
    snapshot = {
        "source_event": "invoice_void",
        "source_invoice_id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "payment_mode": invoice.payment_mode,
        "invoice_total": str(_money(invoice.total_amount)),
        "amount_delta": str(amount_delta),
        "reason": reason,
        "occurred_at": occurred_at,
        "shift_close_snapshot": {
            "closed_at": shift.closed_at,
            "expected_cash": str(_money(shift.expected_cash)),
            "counted_cash": str(_money(shift.counted_cash)),
            "cash_variance": str(_money(shift.cash_variance)),
        },
    }
    adjustment = CashierShiftAdjustment(
        organization_id=invoice.organization_id,
        branch_id=invoice.branch_id,
        terminal_id=invoice.terminal_id,
        cashier_shift_id=invoice.cashier_shift_id,
        created_by_membership_id=membership.id,
        source_invoice_id=invoice.id,
        adjustment_type="void",
        source_event_key=f"invoice:void:{invoice.id}",
        amount_delta=amount_delta,
        reason=reason,
        occurred_at=occurred_at,
        snapshot_json=canonical_json(snapshot),
    )
    db.session.add(adjustment)
    return adjustment


def append_late_sale_adjustment(*, invoice, shift, membership, late_sale, occurred_at):
    """Cash from a late-recorded sale was already in the closed shift's drawer.

    The invoice is issued after the shift closed (possibly on another
    terminal), so the shift's at-close expected cash never included it. This
    adds the cash back to that shift's reconciled figures.
    """
    if not shift or shift.status != "closed":
        return None
    amount_delta = (
        _money(invoice.total_amount) if invoice.payment_mode == "cash" else Decimal("0.00")
    )
    reason = (
        f"Offline sale rung up {late_sale.client_captured_at.isoformat()} recorded late "
        f"as invoice {invoice.invoice_number}"
    )
    snapshot = {
        "source_event": "late_sale",
        "late_sale_id": late_sale.id,
        "source_invoice_id": invoice.id,
        "invoice_terminal_id": invoice.terminal_id,
        "invoice_number": invoice.invoice_number,
        "payment_mode": invoice.payment_mode,
        "invoice_total": str(_money(invoice.total_amount)),
        "amount_delta": str(amount_delta),
        "client_captured_at": late_sale.client_captured_at,
        "occurred_at": occurred_at,
        "shift_close_snapshot": {
            "closed_at": shift.closed_at,
            "expected_cash": str(_money(shift.expected_cash)),
            "counted_cash": str(_money(shift.counted_cash)),
            "cash_variance": str(_money(shift.cash_variance)),
        },
    }
    adjustment = CashierShiftAdjustment(
        organization_id=shift.organization_id,
        branch_id=shift.branch_id,
        terminal_id=shift.terminal_id,
        cashier_shift_id=shift.id,
        created_by_membership_id=membership.id,
        source_invoice_id=invoice.id,
        adjustment_type="late_sale",
        source_event_key=f"invoice:late_sale:{invoice.id}",
        amount_delta=amount_delta,
        reason=reason,
        occurred_at=occurred_at,
        snapshot_json=canonical_json(snapshot),
    )
    db.session.add(adjustment)
    return adjustment
