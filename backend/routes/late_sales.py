"""Offline sales the normal sync refused for good: the managers' inbox.

A device whose queued sale is refused with CASHIER_SHIFT_CLOSED,
TERMINAL_DAY_CLOSED or SALE_REFUSED hands it over here instead of keeping it
stuck locally. Managers then record it (the invoice is issued now; a closed
shift's drawer is reconciled) or discard it with a reason.
"""

import json
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.exc import IntegrityError

from models.cashier_shift import CashierShift
from models.db import db
from models.invoice import Invoice
from models.late_sale import LateSale
from models.membership import Membership
from models.product import Product
from models.terminal import Terminal
from models.user import User
from routes.invoices import (
    InvoiceIssueError,
    SaleShiftContextError,
    _invoice_to_dict,
    _issue_invoice,
    _sale_shift_context,
    _submission_error,
)
from services.auth_context import acting_user, business_account_id, current_membership
from services.business_time import business_today
from services.compliance import add_audit_event
from services.invoice_submission import InvoiceSubmissionError, normalize_invoice_submission
from services.rbac import permission_required
from services.readings import closing_z_reading
from services.shift_reconciliation import append_late_sale_adjustment
from services.tenant_scope import TenantScopeError, resolve_branch_id

late_sales_bp = Blueprint("late_sales", __name__)

REFUSALS = ("CASHIER_SHIFT_CLOSED", "TERMINAL_DAY_CLOSED", "SALE_REFUSED")


def _reproduce_refusal(*, user, membership, branch_id, submission, data):
    """Try the sale for real inside a savepoint that is always rolled back.

    Returns the server's own reason if it is refused, or None if it would go
    through. The device's account of why it failed is never trusted.
    """
    savepoint = db.session.begin_nested()
    try:
        terminal_id, shift_id = _sale_shift_context(
            membership, branch_id, submission["terminal_id"], submission["cashier_shift_id"],
        )
        _issue_invoice(
            user=user,
            organization_id=membership.organization_id,
            branch_id=branch_id,
            terminal_id=terminal_id,
            cashier_shift_id=shift_id,
            submission=submission,
            data=data,
            created_by_membership_id=membership.id,
            cashier_label=acting_user().actor_label,
        )
    except (InvoiceIssueError, SaleShiftContextError) as exc:
        savepoint.rollback()
        return str(exc)
    except IntegrityError:
        savepoint.rollback()
        return None
    savepoint.rollback()
    return None


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _member_label(membership_id):
    membership = db.session.get(Membership, membership_id) if membership_id else None
    user = db.session.get(User, membership.user_id) if membership else None
    return user.actor_label if user else None


def _late_sale_to_dict(late: LateSale, terminals=None, products=None) -> dict:
    payload = json.loads(late.payload_json)
    terminal = (terminals or {}).get(late.terminal_id) or db.session.get(Terminal, late.terminal_id)
    shift = db.session.get(CashierShift, late.cashier_shift_id)
    products = products or {}
    items = []
    estimate = 0.0
    for line in payload.get("items", []):
        product = products.get(int(line["product_id"])) or db.session.get(
            Product, int(line["product_id"])
        )
        quantity = float(line["quantity"])
        price = float(product.price) if product else None
        if price is not None:
            estimate += price * quantity
        items.append({
            "product_id": int(line["product_id"]),
            "name": product.name if product else f"Product #{line['product_id']}",
            "unit": product.unit if product else None,
            "quantity": quantity,
            "current_price": price,
        })
    return {
        "id": late.id,
        "status": late.status,
        "refusal_code": late.refusal_code,
        "refusal_detail": late.refusal_detail,
        "branch_id": late.branch_id,
        "terminal_id": late.terminal_id,
        "terminal_code": terminal.code if terminal else None,
        "cashier_shift_id": late.cashier_shift_id,
        "cashier_shift_status": shift.status if shift else None,
        "cashier_name": _member_label(late.created_by_membership_id),
        "client_transaction_id": late.client_transaction_id,
        "rung_up_at": _iso(late.client_captured_at),
        "submitted_at": _iso(late.submitted_at),
        "items": items,
        # Recording prices the sale at today's prices, as a normal sync would.
        "estimated_total": round(estimate, 2),
        "cash_tendered": payload.get("cash_tendered"),
        "discount_type": payload.get("discount_type"),
        "resolved_at": _iso(late.resolved_at),
        "resolved_by": _member_label(late.resolved_by_membership_id),
        "resolution_note": late.resolution_note,
        "invoice_id": late.invoice_id,
    }


@late_sales_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("pos")
def submit_late_sale():
    """The device hands over a queued sale that the normal sync refused."""
    data = request.get_json(silent=True)
    membership = current_membership()
    try:
        submission = normalize_invoice_submission(data)
        branch_id = resolve_branch_id(submission["branch_id"], required=True)
    except InvoiceSubmissionError as exc:
        return _submission_error(str(exc), 400, exc.code)
    except TenantScopeError as exc:
        return _submission_error(str(exc), exc.status_code, "BRANCH_SCOPE_ERROR")
    transaction_id = submission["client_transaction_id"]

    invoice = Invoice.query.filter_by(
        organization_id=membership.organization_id, client_transaction_id=transaction_id
    ).first()
    if invoice is not None:
        if invoice.request_fingerprint != submission["request_fingerprint"]:
            return _submission_error(
                "client_transaction_id was already used for a different sale",
                409, "IDENTITY_CONFLICT",
            )
        return jsonify({"status": "already_recorded", "invoice": _invoice_to_dict(invoice)}), 200

    existing = LateSale.query.filter_by(
        organization_id=membership.organization_id, client_transaction_id=transaction_id
    ).first()
    if existing is not None:
        if existing.request_fingerprint != submission["request_fingerprint"]:
            return _submission_error(
                "client_transaction_id was already used for a different sale",
                409, "IDENTITY_CONFLICT",
            )
        return jsonify(_late_sale_to_dict(existing)), 200

    shift = CashierShift.query.filter_by(
        id=submission["cashier_shift_id"],
        organization_id=membership.organization_id,
        branch_id=branch_id,
        terminal_id=submission["terminal_id"],
        cashier_membership_id=membership.id,
    ).first()
    if shift is None:
        return _submission_error("Cashier shift not found", 404, "CASHIER_SHIFT_NOT_FOUND")

    # Locked like checkout, which the refusal check below runs.
    user = User.query.filter_by(id=business_account_id()).with_for_update().first()
    refusal_detail = None
    if shift.status != "open":
        refusal = "CASHIER_SHIFT_CLOSED"
    elif closing_z_reading(
        membership.organization_id, branch_id, shift.terminal_id,
        business_today(user.business_day_cutoff),
    ):
        refusal = "TERMINAL_DAY_CLOSED"
    else:
        refusal_detail = _reproduce_refusal(
            user=user, membership=membership, branch_id=branch_id,
            submission=submission, data=data,
        )
        if refusal_detail is None:
            return _submission_error(
                "This sale's shift and terminal are still open; it can sync normally.",
                409, "SALE_CAN_SYNC",
            )
        refusal = "SALE_REFUSED"

    late = LateSale(
        organization_id=membership.organization_id,
        branch_id=branch_id,
        terminal_id=shift.terminal_id,
        cashier_shift_id=shift.id,
        created_by_membership_id=membership.id,
        client_transaction_id=transaction_id,
        client_captured_at=submission["client_captured_at"],
        request_fingerprint=submission["request_fingerprint"],
        payload_json=json.dumps(data),
        refusal_code=refusal,
        refusal_detail=refusal_detail,
        status="pending",
    )
    db.session.add(late)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        existing = LateSale.query.filter_by(
            organization_id=membership.organization_id, client_transaction_id=transaction_id
        ).first()
        if existing is not None and existing.request_fingerprint == submission["request_fingerprint"]:
            return jsonify(_late_sale_to_dict(existing)), 200
        raise
    add_audit_event(
        user_id=user.id,
        entity_type="late_sale",
        entity_id=late.id,
        action="submit",
        actor=acting_user().actor_label,
        branch_id=branch_id,
        after={
            "client_transaction_id": transaction_id,
            "cashier_shift_id": shift.id,
            "terminal_id": shift.terminal_id,
            "refusal_code": refusal,
            "refusal_detail": refusal_detail,
            "rung_up_at": _iso(late.client_captured_at),
        },
    )
    db.session.commit()
    return jsonify(_late_sale_to_dict(late)), 201


@late_sales_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("sales.late")
def list_late_sales():
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(request.args.get("branch_id"), required=False)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    status = request.args.get("status", "pending")
    query = LateSale.query.filter_by(organization_id=membership.organization_id)
    if branch_id is not None:
        query = query.filter_by(branch_id=branch_id)
    if status != "all":
        if status not in LateSale.STATUSES:
            return jsonify({"error": "Unknown status"}), 400
        query = query.filter_by(status=status)
    rows = query.order_by(LateSale.client_captured_at, LateSale.id).limit(200).all()
    terminals = {
        t.id: t for t in Terminal.query.filter_by(organization_id=membership.organization_id)
    }
    products = {
        p.id: p for p in Product.query.filter_by(organization_id=membership.organization_id)
    }
    return jsonify([_late_sale_to_dict(row, terminals, products) for row in rows]), 200


def _pending_late_sale(late_id, membership):
    late = LateSale.query.filter_by(
        id=late_id, organization_id=membership.organization_id
    ).with_for_update().first()
    if late is None:
        return None, (jsonify({"error": "Late sale not found"}), 404)
    try:
        resolve_branch_id(late.branch_id, required=True)
    except TenantScopeError as exc:
        return None, (jsonify({"error": str(exc)}), exc.status_code)
    if late.status != "pending":
        return None, (jsonify({"error": f"This sale was already {late.status}"}), 409)
    return late, None


def _target_terminal(late, user, requested_id):
    """The original terminal if its day is open, else an open one the manager picked."""
    today = business_today(user.business_day_cutoff)
    original = Terminal.query.filter_by(
        id=late.terminal_id, organization_id=late.organization_id, status="active"
    ).first()
    original_open = original is not None and not closing_z_reading(
        late.organization_id, late.branch_id, original.id, today
    )
    if requested_id in (None, ""):
        if original_open:
            return original, None
        return None, _submission_error(
            "This terminal's day is closed by a Z-Reading. Choose another open terminal "
            "in the branch to record the sale on.",
            409, "TERMINAL_DAY_CLOSED",
        )
    try:
        requested_id = int(requested_id)
    except (TypeError, ValueError):
        return None, _submission_error("terminal_id must be a number", 400, "INVALID_TERMINAL")
    terminal = Terminal.query.filter_by(
        id=requested_id, organization_id=late.organization_id,
        branch_id=late.branch_id, status="active",
    ).first()
    if terminal is None:
        return None, _submission_error(
            "Choose an active terminal in the same branch", 404, "ACTIVE_TERMINAL_NOT_FOUND"
        )
    if closing_z_reading(late.organization_id, late.branch_id, terminal.id, today):
        return None, _submission_error(
            f"{terminal.code} is also closed for today. Choose a terminal that is still open.",
            409, "TERMINAL_DAY_CLOSED",
        )
    return terminal, None


@late_sales_bp.route("/<int:late_id>/record", methods=["POST"])
@jwt_required()
@permission_required("sales.late")
def record_late_sale(late_id):
    """Issue the invoice now and reconcile the original shift's drawer."""
    membership = current_membership()
    user = User.query.filter_by(id=business_account_id()).with_for_update().first()
    late, failure = _pending_late_sale(late_id, membership)
    if failure:
        return failure
    shift = db.session.get(CashierShift, late.cashier_shift_id)
    # A refused sale whose shift is still open simply joins that shift; one
    # that arrived after its shift closed waits for the final drawer count.
    if shift.status == "open" and late.refusal_code != "SALE_REFUSED":
        return _submission_error(
            f"Shift #{shift.id} is still open. Close it first so its drawer count is final, "
            "then record this sale.",
            409, "ORIGINAL_SHIFT_OPEN",
        )
    body = request.get_json(silent=True) or {}
    terminal, failure = _target_terminal(late, user, body.get("terminal_id"))
    if failure:
        return failure

    payload = json.loads(late.payload_json)
    try:
        submission = normalize_invoice_submission(payload)
    except InvoiceSubmissionError as exc:
        return _submission_error(str(exc), 400, exc.code)
    on_original_terminal = terminal.id == late.terminal_id
    if shift.status == "open" and not on_original_terminal:
        # The cash is in that shift's drawer: only an invoice on its own
        # terminal and shift is counted when the drawer closes.
        return _submission_error(
            f"Shift #{shift.id} is still open. Record this sale on its own terminal, "
            "or close the shift first.",
            409, "ORIGINAL_SHIFT_OPEN",
        )
    original_terminal = db.session.get(Terminal, late.terminal_id)
    approver = acting_user().actor_label
    late_entry = {
        "late_sale_id": late.id,
        "rung_up_at": _iso(late.client_captured_at),
        "original_terminal_code": original_terminal.code if original_terminal else None,
        "original_cashier_shift_id": late.cashier_shift_id,
        "refusal_code": late.refusal_code,
        "approved_by": approver,
    }
    try:
        invoice = _issue_invoice(
            user=user,
            organization_id=late.organization_id,
            branch_id=late.branch_id,
            terminal_id=terminal.id,
            # An invoice's shift must be on its own terminal.
            cashier_shift_id=late.cashier_shift_id if on_original_terminal else None,
            submission=submission,
            data=payload,
            created_by_membership_id=late.created_by_membership_id,
            cashier_label=_member_label(late.created_by_membership_id),
            late_entry=late_entry,
        )
    except InvoiceIssueError as exc:
        db.session.rollback()
        return jsonify({"error": str(exc)}), exc.status_code
    except IntegrityError:
        db.session.rollback()
        return _submission_error(
            "This sale was recorded at the same moment by someone else.",
            409, "ALREADY_RECORDED",
        )

    now = datetime.now(timezone.utc)
    if shift.status != "open":
        append_late_sale_adjustment(
            invoice=invoice, shift=shift, membership=membership, late_sale=late, occurred_at=now,
        )
    late.status = "recorded"
    late.invoice_id = invoice.id
    late.resolved_at = now
    late.resolved_by_membership_id = membership.id
    late.resolution_note = (body.get("note") or "").strip() or None
    add_audit_event(
        user_id=user.id,
        entity_type="late_sale",
        entity_id=late.id,
        action="record",
        actor=approver,
        branch_id=late.branch_id,
        after={
            "invoice_id": invoice.id,
            "terminal_id": terminal.id,
            "cashier_shift_id": late.cashier_shift_id,
            "amount": float(invoice.total_amount),
            "note": late.resolution_note,
        },
    )
    db.session.commit()
    return jsonify({
        "late_sale": _late_sale_to_dict(late),
        "invoice": _invoice_to_dict(invoice),
    }), 201


@late_sales_bp.route("/<int:late_id>/discard", methods=["POST"])
@jwt_required()
@permission_required("sales.late")
def discard_late_sale(late_id):
    membership = current_membership()
    body = request.get_json(silent=True) or {}
    reason = (body.get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "Give a reason for discarding this sale"}), 400
    late, failure = _pending_late_sale(late_id, membership)
    if failure:
        return failure
    late.status = "discarded"
    late.resolved_at = datetime.now(timezone.utc)
    late.resolved_by_membership_id = membership.id
    late.resolution_note = reason
    add_audit_event(
        user_id=business_account_id(),
        entity_type="late_sale",
        entity_id=late.id,
        action="discard",
        actor=acting_user().actor_label,
        branch_id=late.branch_id,
        after={"reason": reason, "client_transaction_id": late.client_transaction_id},
    )
    db.session.commit()
    return jsonify(_late_sale_to_dict(late)), 200
