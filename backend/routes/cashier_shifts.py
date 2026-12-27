from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy.exc import IntegrityError

from models.branch import Branch
from models.cashier_shift import CashierShift
from models.db import db
from models.invoice import Invoice
from models.membership import Membership
from models.terminal import Terminal
from services.auth_context import current_membership, membership_is_active, acting_user, business_account_id, request_get
from services.business_time import business_today
from services.compliance import add_audit_event
from services.permissions import has_permission
from services.rbac import permission_required, roles_required
from services.tenant_scope import TenantScopeError, resolve_branch_id
from services.shift_reconciliation import adjustment_totals_for, shift_reconciliation


cashier_shifts_bp = Blueprint("cashier_shifts", __name__)


def _money(value, field_name, *, required=True):
    if value is None and not required:
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
        if not amount.is_finite():
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid amount") from exc
    if amount < 0:
        raise ValueError(f"{field_name} cannot be negative")
    return amount


def _drawer_payout_parts(shift) -> dict:
    """Cash paid out of this shift's drawer, by kind: expenses, vale, salaries, refunds."""
    from models.expense import Expense
    from models.payroll import CashAdvance, PayRun, PayRunLine
    from models.sales_document import ReturnDocument

    def total(model, amount_column, *extra):
        value = db.session.query(db.func.coalesce(db.func.sum(amount_column), 0)).filter(
            model.organization_id == shift.organization_id,
            model.branch_id == shift.branch_id,
            model.cashier_shift_id == shift.id,
            model.paid_from == "drawer",
            *extra,
        ).scalar()
        return Decimal(str(value or 0))

    salaries = db.session.query(db.func.coalesce(db.func.sum(PayRunLine.net_pay), 0)).join(
        PayRun, PayRun.id == PayRunLine.pay_run_id
    ).filter(
        PayRunLine.organization_id == shift.organization_id,
        PayRunLine.branch_id == shift.branch_id,
        PayRunLine.cashier_shift_id == shift.id,
        PayRunLine.paid_from == "drawer",
        PayRunLine.paid_at.isnot(None),
        PayRun.status != "voided",
    ).scalar()
    return {
        "expenses": total(Expense, Expense.amount, Expense.status == "active"),
        "cash_advances": total(CashAdvance, CashAdvance.amount, CashAdvance.status == "active"),
        "salaries": Decimal(str(salaries or 0)),
        "refunds": total(ReturnDocument, ReturnDocument.refund_amount),
    }


def drawer_figures_for(shifts) -> dict:
    """Cash sales and drawer payouts for many shifts, in five queries in all.

    Gives, per shift id, the same numbers as ``_cash_sales`` and
    ``_drawer_payout_parts`` would one shift at a time.
    """
    from models.expense import Expense
    from models.payroll import CashAdvance, PayRun, PayRunLine
    from models.sales_document import ReturnDocument

    if not shifts:
        return {}
    ids = [shift.id for shift in shifts]

    def grouped(model, amount_column, *extra, join=None):
        query = db.session.query(
            model.cashier_shift_id,
            model.organization_id,
            model.branch_id,
            db.func.coalesce(db.func.sum(amount_column), 0),
        )
        if join is not None:
            query = query.join(*join)
        rows = query.filter(
            model.cashier_shift_id.in_(ids), model.paid_from == "drawer", *extra
        ).group_by(model.cashier_shift_id, model.organization_id, model.branch_id).all()
        return {tuple(row[:3]): row[3] for row in rows}

    sales_rows = db.session.query(
        Invoice.cashier_shift_id,
        Invoice.organization_id,
        Invoice.branch_id,
        db.func.coalesce(db.func.sum(Invoice.total_amount), 0),
    ).filter(
        Invoice.cashier_shift_id.in_(ids),
        Invoice.payment_mode == "cash",
        Invoice.status == "active",
    ).group_by(Invoice.cashier_shift_id, Invoice.organization_id, Invoice.branch_id).all()
    sums = {
        "cash_sales": {tuple(row[:3]): row[3] for row in sales_rows},
        "expenses": grouped(Expense, Expense.amount, Expense.status == "active"),
        "cash_advances": grouped(CashAdvance, CashAdvance.amount, CashAdvance.status == "active"),
        "salaries": grouped(
            PayRunLine,
            PayRunLine.net_pay,
            PayRunLine.paid_at.isnot(None),
            PayRun.status != "voided",
            join=(PayRun, PayRun.id == PayRunLine.pay_run_id),
        ),
        "refunds": grouped(ReturnDocument, ReturnDocument.refund_amount),
    }
    figures = {}
    for shift in shifts:
        key = (shift.id, shift.organization_id, shift.branch_id)
        figures[shift.id] = {
            name: Decimal(str(values.get(key) or 0)) for name, values in sums.items()
        }
    return figures


def drawer_expected_cash(shift, figures) -> Decimal:
    """``expected_drawer_cash`` from figures already summed by ``drawer_figures_for``."""
    return (
        Decimal(str(shift.opening_cash or 0))
        + figures["cash_sales"]
        - _payout_total(figures)
    )


def _payout_total(parts) -> Decimal:
    return sum(
        (parts[key] for key in ("expenses", "cash_advances", "salaries", "refunds")),
        Decimal("0"),
    )


def _drawer_payouts(shift) -> Decimal:
    """Cash paid out of this shift's drawer: expenses, vale, salaries, refunds."""
    return sum(_drawer_payout_parts(shift).values(), Decimal("0"))


def _cash_sales(shift) -> Decimal:
    value = db.session.query(
        db.func.coalesce(db.func.sum(Invoice.total_amount), 0)
    ).filter(
        Invoice.organization_id == shift.organization_id,
        Invoice.branch_id == shift.branch_id,
        Invoice.cashier_shift_id == shift.id,
        Invoice.payment_mode == "cash",
        Invoice.status == "active",
    ).scalar()
    return Decimal(str(value or 0))


def expected_drawer_cash(shift) -> Decimal:
    """Opening float + active cash sales - drawer payouts, right now."""
    # Cash paid out of the drawer for deliveries/expenses leaves the drawer,
    # so it reduces what the cashier must hand over. Sales totals are unchanged.
    return (
        Decimal(str(shift.opening_cash or 0))
        + _cash_sales(shift)
        - _drawer_payouts(shift)
    )


def _with_drawer_now(result, shift, membership, figures=None):
    """Add the live drawer breakdown to an open shift, for people who may close it.

    Cashiers do not get it, so their count at close stays a blind count.
    ``figures`` is this shift's entry from ``drawer_figures_for``, if known.
    """
    if shift.status == "open" and has_permission(membership, "shifts"):
        opening = Decimal(str(shift.opening_cash or 0))
        if figures is not None:
            cash_sales = figures["cash_sales"]
            parts = {key: figures[key] for key in ("expenses", "cash_advances", "salaries", "refunds")}
        else:
            cash_sales = _cash_sales(shift)
            parts = _drawer_payout_parts(shift)
        payouts = sum(parts.values(), Decimal("0"))
        result["drawer_now"] = {
            "opening_cash": float(opening),
            "cash_sales": float(cash_sales),
            **{key: float(value) for key, value in parts.items()},
            "payouts": float(payouts),
            "expected_cash": float(opening + cash_sales - payouts),
        }
    return result


def _member_name(membership_id):
    if not membership_id:
        return None
    membership = request_get(Membership, membership_id)
    return membership.user.actor_label if membership and membership.user else None


def _shift_to_dict(shift, *, include_adjustments=False, figures=None, adjustment_totals=None):
    branch = request_get(Branch, shift.branch_id)
    result = {
        "id": shift.id,
        "organization_id": shift.organization_id,
        "branch_id": shift.branch_id,
        "terminal_id": shift.terminal_id,
        "cashier_membership_id": shift.cashier_membership_id,
        "opened_by_membership_id": shift.opened_by_membership_id,
        "closed_by_membership_id": shift.closed_by_membership_id,
        "branch_name": branch.name if branch else None,
        "cashier_name": _member_name(shift.cashier_membership_id),
        "opened_by_name": _member_name(shift.opened_by_membership_id),
        "closed_by_name": _member_name(shift.closed_by_membership_id),
        "business_date": shift.business_date.isoformat(),
        "status": shift.status,
        "opened_at": shift.opened_at.isoformat() if shift.opened_at else None,
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else None,
        "opening_cash": float(shift.opening_cash or 0),
        "expected_cash": (
            float(shift.expected_cash) if shift.expected_cash is not None else None
        ),
        "counted_cash": (
            float(shift.counted_cash) if shift.counted_cash is not None else None
        ),
        "cash_variance": (
            float(shift.cash_variance) if shift.cash_variance is not None else None
        ),
        "notes": shift.notes,
        "drawer_payouts": float(
            _payout_total(figures) if figures is not None else _drawer_payouts(shift)
        ),
    }
    result["reconciliation"] = shift_reconciliation(
        shift,
        include_adjustments=include_adjustments,
        adjustment_totals=adjustment_totals,
    )
    return result


def _shift_query(branch_id=None):
    membership = current_membership()
    query = CashierShift.query.filter_by(
        organization_id=membership.organization_id
    )
    effective_branch_id = resolve_branch_id(branch_id, required=False)
    if effective_branch_id is not None:
        query = query.filter_by(branch_id=effective_branch_id)
    return query


def _eligible_cashier(membership_id, organization_id, branch_id):
    membership = Membership.query.filter_by(
        id=membership_id,
        organization_id=organization_id,
        status="active",
    ).first()
    if not membership_is_active(membership):
        return None
    if membership.role == "auditor":
        return None
    if membership.branch_id not in (None, branch_id):
        return None
    return membership


@cashier_shifts_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("pos", "shifts", "reports")
def list_shifts():
    membership = current_membership()
    try:
        query = _shift_query(request.args.get("branch_id"))
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    status = request.args.get("status")
    if status:
        if status not in {"open", "closed"}:
            return jsonify({"error": "Invalid shift status"}), 400
        query = query.filter_by(status=status)
    terminal_id = request.args.get("terminal_id", type=int)
    if terminal_id:
        query = query.filter_by(terminal_id=terminal_id)
    if membership.role == "cashier":
        query = query.filter_by(cashier_membership_id=membership.id)
    shifts = query.order_by(CashierShift.opened_at.desc()).all()
    figures = drawer_figures_for(shifts)
    adjustments = adjustment_totals_for(shifts)
    return jsonify([
        _with_drawer_now(
            _shift_to_dict(
                shift,
                figures=figures[shift.id],
                adjustment_totals=adjustments[shift.id],
            ),
            shift,
            membership,
            figures[shift.id],
        )
        for shift in shifts
    ]), 200


@cashier_shifts_bp.route("/<int:shift_id>", methods=["GET"])
@jwt_required()
@permission_required("pos", "shifts", "reports")
def get_shift(shift_id):
    membership = current_membership()
    try:
        shift = _shift_query(request.args.get("branch_id")).filter_by(
            id=shift_id
        ).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not shift:
        return jsonify({"error": "Cashier shift not found"}), 404
    if membership.role == "cashier" and shift.cashier_membership_id != membership.id:
        return jsonify({"error": "Cashier shift not found"}), 404
    return jsonify(_with_drawer_now(
        _shift_to_dict(shift, include_adjustments=True), shift, membership
    )), 200


@cashier_shifts_bp.route("/open", methods=["POST"])
@jwt_required()
@permission_required("pos")
def open_shift():
    user_id = business_account_id()
    actor = current_membership()
    data = request.get_json(silent=True) or {}
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
        opening_cash = _money(data.get("opening_cash", 0), "opening_cash")
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    terminal = Terminal.query.filter_by(
        id=data.get("terminal_id"),
        organization_id=actor.organization_id,
        branch_id=branch_id,
        status="active",
    ).with_for_update().first()
    if not terminal:
        return jsonify({"error": "Active terminal not found"}), 404

    requested_cashier_id = data.get("cashier_membership_id") or actor.id
    try:
        requested_cashier_id = int(requested_cashier_id)
    except (TypeError, ValueError):
        return jsonify({"error": "cashier_membership_id must be an integer"}), 400
    if actor.role == "cashier" and requested_cashier_id != actor.id:
        return jsonify({"error": "Cashiers may only open their own shift"}), 403
    cashier = _eligible_cashier(
        requested_cashier_id, actor.organization_id, branch_id
    )
    if not cashier:
        return jsonify({"error": "Cashier membership is unavailable for this branch"}), 404

    existing = CashierShift.query.filter_by(
        terminal_id=terminal.id, status="open"
    ).first()
    if existing:
        return jsonify({
            "error": "Terminal already has an open shift",
            "shift_id": existing.id,
        }), 409

    branch = db.session.get(Branch, branch_id)
    shift = CashierShift(
        organization_id=actor.organization_id,
        branch_id=branch_id,
        terminal_id=terminal.id,
        cashier_membership_id=cashier.id,
        opened_by_membership_id=actor.id,
        business_date=business_today(branch.business_day_cutoff),
        opening_cash=opening_cash,
        notes=(str(data.get("notes") or "").strip() or None),
        status="open",
    )
    db.session.add(shift)
    try:
        db.session.flush()
        add_audit_event(
            user_id=user_id,
            entity_type="cashier_shift",
            entity_id=shift.id,
            action="open",
            branch_id=branch_id,
            after=_shift_to_dict(shift),
        )
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "Terminal already has an open shift"}), 409
    return jsonify(_shift_to_dict(shift)), 201


@cashier_shifts_bp.route("/<int:shift_id>/close", methods=["POST"])
@jwt_required()
@permission_required("shifts")
def close_shift(shift_id):
    user_id = business_account_id()
    actor = current_membership()
    data = request.get_json(silent=True) or {}
    try:
        shift = _shift_query(data.get("branch_id")).filter_by(
            id=shift_id
        ).with_for_update().first()
        counted_cash = _money(data.get("counted_cash"), "counted_cash")
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not shift:
        return jsonify({"error": "Cashier shift not found"}), 404
    if shift.status != "open":
        return jsonify({"error": "Cashier shift is already closed"}), 409

    expected_cash = expected_drawer_cash(shift)
    before = _shift_to_dict(shift)
    shift.expected_cash = expected_cash
    shift.counted_cash = counted_cash
    shift.cash_variance = counted_cash - expected_cash
    shift.status = "closed"
    shift.closed_at = datetime.now(timezone.utc)
    shift.closed_by_membership_id = actor.id
    close_notes = str(data.get("notes") or "").strip()
    if close_notes:
        shift.notes = "\n".join(filter(None, [shift.notes, close_notes]))

    db.session.flush()
    add_audit_event(
        user_id=user_id,
        entity_type="cashier_shift",
        entity_id=shift.id,
        action="close",
        branch_id=shift.branch_id,
        before=before,
        after=_shift_to_dict(shift),
    )
    db.session.commit()
    return jsonify(_shift_to_dict(shift)), 200
