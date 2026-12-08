"""Returns and refunds against past sales, each with a numbered return slip."""

from datetime import date, datetime
from io import BytesIO

from flask import Blueprint, Response, jsonify, request, send_file
from flask_jwt_extended import jwt_required
from openpyxl import Workbook
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from models.cashier_shift import CashierShift
from models.db import db
from models.ejournal import EJournalEntry
from models.invoice import Invoice
from models.sales_document import ReturnDocument
from models.user import User
from services.auth_context import acting_user, business_account_id, current_membership
from services.business_time import (
    business_day_utc_bounds,
    business_today,
    to_business_datetime,
)
from services.compliance import add_audit_event, canonical_json
from services.rbac import permission_required
from services.readings import (
    ReadingTerminalError,
    closing_z_reading,
    resolve_reading_terminal,
)
from services.sales_documents import (
    ReturnError,
    compute_return,
    issue_return_document,
    return_document_to_dict,
)
from services.slip_html import return_slip_html
from services.stock import lock_branch_product
from services.tenant_scope import TenantScopeError, resolve_branch_id

returns_bp = Blueprint("returns", __name__)

PAYMENT_SOURCES = ("drawer", "separate")
PAYMENT_METHODS = ("cash", "gcash", "bank_transfer", "check", "other")


def _returns_query(branch_id=None):
    membership = current_membership()
    query = ReturnDocument.query.filter_by(organization_id=membership.organization_id)
    effective = resolve_branch_id(branch_id, required=False)
    if effective is not None:
        query = query.filter_by(branch_id=effective)
    return query


def _parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date() if value else None
    except ValueError as exc:
        raise ReturnError("Dates must look like 2026-12-06") from exc


def _filtered_returns():
    query = _returns_query(request.args.get("branch_id"))
    if request.args.get("invoice_id"):
        query = query.filter_by(invoice_id=int(request.args["invoice_id"]))
    if request.args.get("terminal_id"):
        query = query.filter_by(terminal_id=int(request.args["terminal_id"]))
    day = _parse_date(request.args.get("date"))
    if day:
        user = db.session.get(User, business_account_id())
        start, end = business_day_utc_bounds(day, user.business_day_cutoff)
        query = query.filter(ReturnDocument.created_at >= start, ReturnDocument.created_at <= end)
    return query.order_by(ReturnDocument.created_at.desc(), ReturnDocument.id.desc())


@returns_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("invoices", "reports")
def list_returns():
    try:
        documents = _filtered_returns().limit(500).all()
    except (TenantScopeError, ReturnError) as exc:
        return jsonify({"error": str(exc)}), getattr(exc, "status_code", getattr(exc, "status", 400))
    except ValueError:
        return jsonify({"error": "Invalid filter"}), 400
    return jsonify([return_document_to_dict(document) for document in documents]), 200


@returns_bp.route("/<int:return_id>", methods=["GET"])
@jwt_required()
@permission_required("invoices", "reports")
def get_return(return_id):
    try:
        document = _returns_query(request.args.get("branch_id")).filter_by(id=return_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not document:
        return jsonify({"error": "Return not found"}), 404
    return jsonify(return_document_to_dict(document)), 200


@returns_bp.route("/<int:return_id>/print", methods=["GET"])
@jwt_required()
@permission_required("pos", "invoices")
def print_return(return_id):
    try:
        document = _returns_query(request.args.get("branch_id")).filter_by(id=return_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not document:
        return jsonify({"error": "Return not found"}), 404
    return Response(return_slip_html(document, document.invoice), mimetype="text/html")


def _handling_terminal_and_shift(membership, invoice, data):
    """Where the refund is paid: an open drawer in the sale's branch, or a
    separate fund recorded against one of that branch's terminals."""
    paid_from = data.get("paid_from")
    if paid_from not in PAYMENT_SOURCES:
        raise ReturnError("paid_from must be 'drawer' or 'separate'")
    if paid_from == "drawer":
        shift_id = data.get("cashier_shift_id")
        if not shift_id:
            raise ReturnError("Choose the open cashier shift whose drawer pays the refund")
        shift = CashierShift.query.filter_by(
            id=int(shift_id),
            organization_id=membership.organization_id,
            branch_id=invoice.branch_id,
        ).with_for_update().first()
        if not shift:
            raise ReturnError("Cashier shift not found in this sale's branch", 404)
        if shift.status != "open":
            raise ReturnError(
                "That shift is closed. Pay the refund from a separate fund, or open a shift.",
                409,
            )
        return paid_from, "cash", shift, shift.terminal
    method = data.get("payment_method") or "cash"
    if method not in PAYMENT_METHODS:
        raise ReturnError("Unknown payment method")
    try:
        terminal = resolve_reading_terminal(
            membership.organization_id, invoice.branch_id, data.get("terminal_id")
        )
    except ReadingTerminalError as exc:
        raise ReturnError(
            "Choose which terminal records this return" if exc.code == "TERMINAL_REQUIRED"
            else str(exc),
            exc.status_code,
        ) from exc
    return paid_from, method, None, terminal


@returns_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("sales.return")
def create_return():
    account_id = business_account_id()
    user = db.session.get(User, account_id)
    membership = current_membership()
    data = request.get_json(silent=True) or {}
    actor = acting_user().actor_label

    try:
        invoice_id = int(data.get("invoice_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "invoice_id is required"}), 400
    try:
        branch_scope = resolve_branch_id(data.get("branch_id"), required=False)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    query = Invoice.query.filter_by(id=invoice_id, organization_id=membership.organization_id)
    if branch_scope is not None:
        query = query.filter_by(branch_id=branch_scope)
    invoice = query.with_for_update().first()
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    try:
        # Staff tied to one branch may only handle that branch's sales.
        resolve_branch_id(invoice.branch_id, required=True)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if invoice.status != "active":
        return jsonify({"error": "This sale was voided; there is nothing to return"}), 409

    reason = (data.get("reason") or "").strip()
    try:
        if not reason:
            raise ReturnError("A reason for the return is required")
        paid_from, method, shift, terminal = _handling_terminal_and_shift(
            membership, invoice, data
        )
        today = business_today(user.business_day_cutoff)
        if closing_z_reading(membership.organization_id, invoice.branch_id, terminal.id, today):
            raise ReturnError(
                f"{terminal.code} is closed for today by its Z-Reading. "
                "Record the return on another terminal or tomorrow.",
                409,
            )
        computed = compute_return(invoice, data.get("lines"))
        if computed["refund_amount"] <= 0:
            raise ReturnError("Nothing to refund for these items")
        if shift is not None:
            from routes.cashier_shifts import expected_drawer_cash

            available = expected_drawer_cash(shift)
            if computed["refund_amount"] > available:
                raise ReturnError(
                    f"The drawer should only have PHP {available:,.2f}. "
                    "Pay the refund from a separate fund.",
                    409,
                )
    except ReturnError as exc:
        db.session.rollback()
        return jsonify({"error": str(exc)}), exc.status
    except (TypeError, ValueError):
        db.session.rollback()
        return jsonify({"error": "Invalid return details"}), 400

    document = issue_return_document(
        invoice=invoice,
        terminal=terminal,
        shift=shift,
        membership=membership,
        user=user,
        actor_label=actor,
        reason=reason,
        computed=computed,
        paid_from=paid_from,
        payment_method=method,
    )

    for line in computed["lines"]:
        item = line["item"]
        if not item.product_id:
            continue
        if not line["restock"]:
            add_audit_event(
                user_id=account_id,
                entity_type="product",
                entity_id=item.product_id,
                action="return_write_off",
                branch_id=invoice.branch_id,
                actor=actor,
                after={
                    "return_document_id": document.id,
                    "quantity": float(line["quantity"]),
                    "reason": reason,
                },
            )
            continue
        record = lock_branch_product(invoice.organization_id, item.product_id, invoice.branch_id)
        if not record:
            continue
        product, branch_product = record
        before = float(branch_product.stock_quantity)
        branch_product.stock_quantity += line["quantity"]
        product.stock_quantity = branch_product.stock_quantity
        add_audit_event(
            user_id=account_id,
            entity_type="product",
            entity_id=product.id,
            action="return_restock",
            branch_id=invoice.branch_id,
            actor=actor,
            before={"stock_quantity": before},
            after={
                "stock_quantity": float(branch_product.stock_quantity),
                "return_document_id": document.id,
            },
        )

    snapshot = return_document_to_dict(document)
    db.session.add(EJournalEntry(
        user_id=account_id,
        organization_id=invoice.organization_id,
        branch_id=invoice.branch_id,
        terminal_id=terminal.id,
        cashier_shift_id=shift.id if shift else None,
        created_by_membership_id=membership.id,
        entry_date=business_today(user.business_day_cutoff),
        entry_type="return",
        reference_id=document.id,
        snapshot_json=canonical_json(snapshot),
    ))
    add_audit_event(
        user_id=account_id,
        entity_type="return_document",
        entity_id=document.id,
        action="create",
        branch_id=invoice.branch_id,
        actor=actor,
        terminal_id=(
            document.seller.get("machine_identification_number") or terminal.code
        ),
        after=snapshot,
    )
    db.session.commit()
    return jsonify(return_document_to_dict(document)), 201


def build_returns_report(user, day, documents) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Returns"
    fill = PatternFill("solid", fgColor="7F1D2D")
    white = Font(color="FFFFFF", bold=True)
    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.merge_cells("A1:J1")
    ws["A1"] = user.business_name
    ws["A1"].font = Font(size=14, bold=True)
    ws.merge_cells("A2:J2")
    ws["A2"] = f"Returns and Refunds - {day.isoformat()}"
    ws["A2"].font = Font(bold=True)
    headers = [
        "Return No.", "Date/Time", "Original Invoice", "Items", "Returned Value",
        "Discount Share", "Refund", "Paid From", "Processed By", "Reason",
    ]
    for column, value in enumerate(headers, start=1):
        cell = ws.cell(4, column, value)
        cell.fill = fill
        cell.font = white
        cell.border = border
    for row, document in enumerate(documents, start=5):
        code = document.seller.get("terminal_code")
        values = [
            f"{code} {document.display_number}" if code else document.display_number,
            to_business_datetime(document.created_at).strftime("%Y-%m-%d %H:%M:%S"),
            document.invoice.register_label if document.invoice else "",
            "; ".join(
                f"{line.description} x{float(line.quantity):g}"
                + ("" if line.restocked else " (written off)")
                for line in document.lines
            ),
            float(document.gross_amount),
            float(document.discount_amount),
            float(document.refund_amount),
            "Cash drawer" if document.paid_from == "drawer" else f"Separate ({document.payment_method})",
            document.processed_by or "",
            document.reason,
        ]
        for column, value in enumerate(values, start=1):
            cell = ws.cell(row, column, value)
            cell.border = border
            if column in (5, 6, 7):
                cell.number_format = '"PHP" #,##0.00'
    total_row = 5 + len(documents)
    ws.cell(total_row, 1, "TOTAL REFUNDS").font = Font(bold=True)
    total_cell = ws.cell(total_row, 7, float(sum(d.refund_amount for d in documents)))
    total_cell.number_format = '"PHP" #,##0.00'
    total_cell.font = Font(bold=True)
    for column, width in enumerate((20, 20, 20, 40, 15, 15, 15, 18, 20, 30), start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    ws.freeze_panes = "A5"

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


@returns_bp.route("/export", methods=["GET"])
@jwt_required()
@permission_required("reports")
def export_returns():
    """Refund report for one business date (all terminals in scope)."""
    try:
        day = _parse_date(request.args.get("date")) or business_today(
            db.session.get(User, business_account_id()).business_day_cutoff
        )
        args = request.args.to_dict()
        args["date"] = day.isoformat()
        documents = _returns_for_report(args)
    except (TenantScopeError, ReturnError) as exc:
        return jsonify({"error": str(exc)}), getattr(exc, "status_code", getattr(exc, "status", 400))

    user = db.session.get(User, business_account_id())
    output = build_returns_report(user, day, documents)
    add_audit_event(
        user_id=user.id,
        entity_type="returns_report",
        entity_id=int(day.strftime("%Y%m%d")),
        action="export",
        after={"format": "xlsx", "business_date": day},
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=f"returns-{day.isoformat()}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _returns_for_report(args):
    query = _returns_query(args.get("branch_id"))
    day = date.fromisoformat(args["date"])
    user = db.session.get(User, business_account_id())
    start, end = business_day_utc_bounds(day, user.business_day_cutoff)
    return query.filter(
        ReturnDocument.created_at >= start, ReturnDocument.created_at <= end
    ).order_by(ReturnDocument.terminal_id, ReturnDocument.reset_counter,
               ReturnDocument.document_number).all()
