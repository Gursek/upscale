from flask import Blueprint, request, jsonify, send_file, Response
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import json
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from html import escape
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from models.db import db
from models.branch_product import BranchProduct
from models.product import Product
from models.invoice import Invoice, InvoiceItem
from models.user import User
from models.ejournal import EJournalEntry
from models.late_sale import LateSale
from services.readings import closing_z_reading
from services.sales_documents import (
    issue_void_document,
    return_document_to_dict,
    returned_quantities,
    void_document_to_dict,
)
from models.sales_document import ReturnDocument, VoidDocument
from services.slip_html import void_slip_html
from models.cashier_shift import CashierShift
from models.terminal import Terminal
from services.tax import resolve_tax_classification, compute_invoice_totals
from services.business_time import (
    business_day_utc_bounds,
    business_today,
    to_business_datetime,
    to_business_iso,
    utc_now_naive,
)
from services.compliance import add_audit_event, canonical_json, seller_snapshot
from services.discounts import (
    NoEligibleItemsError,
    compute_line_discounts,
    statutory_discount_label,
)
from services.tax_ids import TaxIdError, normalize_tin
from services.rbac import permission_required, roles_required
from services.auth_context import current_membership, acting_user, business_account_id
from services.tenant_scope import TenantScopeError, resolve_branch_id
from services.invoice_submission import (
    InvoiceSubmissionError,
    check_invoice_details,
    normalize_invoice_submission,
)
from services.shift_reconciliation import (
    adjustment_to_dict,
    append_post_close_void_adjustment,
    shift_reconciliation,
)

invoices_bp = Blueprint("invoices", __name__)


class SaleShiftContextError(ValueError):
    def __init__(self, message, status_code, code, *, manager_review_required=False):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.manager_review_required = manager_review_required


MAX_INVOICE_PAGE_SIZE = 200


def _invoice_query(branch_id=None):
    membership = current_membership()
    query = Invoice.query.filter_by(organization_id=membership.organization_id)
    effective_branch_id = resolve_branch_id(branch_id, required=False)
    if effective_branch_id is not None:
        query = query.filter_by(branch_id=effective_branch_id)
    return query


def _sale_shift_context(membership, branch_id, terminal_id, cashier_shift_id):
    shift = CashierShift.query.filter_by(
        id=cashier_shift_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        cashier_membership_id=membership.id,
    ).with_for_update().first()
    if not shift:
        raise SaleShiftContextError(
            "Cashier shift not found", 404, "CASHIER_SHIFT_NOT_FOUND"
        )
    if shift.terminal_id != terminal_id:
        raise SaleShiftContextError(
            "cashier_shift_id does not belong to terminal_id",
            400,
            "SHIFT_TERMINAL_MISMATCH",
        )
    if shift.status != "open":
        raise SaleShiftContextError(
            "The original cashier shift is closed. Manager review is required; no invoice was created.",
            409,
            "CASHIER_SHIFT_CLOSED",
            manager_review_required=True,
        )
    terminal = Terminal.query.filter_by(
        id=terminal_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        status="active",
    ).first()
    if not terminal:
        raise SaleShiftContextError(
            "Active terminal not found", 404, "ACTIVE_TERMINAL_NOT_FOUND"
        )
    return terminal.id, shift.id


def _submission_error(message, status, code, **details):
    return jsonify({"error": message, "code": code, **details}), status


def _submission_response(invoice, *, idempotent):
    payload = _invoice_to_dict(invoice)
    payload["submission_status"] = (
        "already_confirmed" if idempotent else "confirmed"
    )
    payload["idempotent_replay"] = idempotent
    return jsonify(payload), 200 if idempotent else 201


def _existing_submission_response(organization_id, submission):
    if not submission["client_transaction_id"]:
        return None
    invoice = Invoice.query.filter_by(
        organization_id=organization_id,
        client_transaction_id=submission["client_transaction_id"],
    ).first()
    if not invoice:
        return None
    if invoice.request_fingerprint != submission["request_fingerprint"]:
        return _submission_error(
            "client_transaction_id was already used for a different sale payload",
            409,
            "IDENTITY_CONFLICT",
        )
    return _submission_response(invoice, idempotent=True)


def _client_captured_iso(value):
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _invoice_to_dict(inv: Invoice) -> dict:
    seller = json.loads(inv.seller_snapshot_json or "{}")
    reset_counter = inv.reset_counter or 0
    return {
        "id": inv.id,
        "branch_id": inv.branch_id,
        "terminal_id": inv.terminal_id,
        "cashier_shift_id": inv.cashier_shift_id,
        "client_transaction_id": inv.client_transaction_id,
        "client_captured_at": _client_captured_iso(inv.client_captured_at),
        "invoice_number": inv.invoice_number,
        "reset_counter": reset_counter,
        "terminal_code": seller.get("terminal_code"),
        "invoice_type": inv.invoice_type,
        "date_time": to_business_iso(inv.date_time),
        "cashier_name": inv.cashier_name,
        "payment_mode": inv.payment_mode,
        "cash_tendered": float(inv.cash_tendered or 0),
        "change_amount": float(inv.change_amount or 0),
        "buyer_name": inv.buyer_name,
        "buyer_address": inv.buyer_address,
        "buyer_tin": inv.buyer_tin,
        "buyer_business_style": inv.buyer_business_style,
        "seller": seller,
        "display_invoice_number": inv.display_number,
        "vatable_sales": float(inv.vatable_sales),
        "vat_amount": float(inv.vat_amount),
        "vat_exempt_sales": float(inv.vat_exempt_sales),
        "zero_rated_sales": float(inv.zero_rated_sales),
        "sspt_sales": float(inv.sspt_sales),
        "percentage_tax_amount": float(inv.percentage_tax_amount),
        "subtotal": float(inv.subtotal),
        "total_amount": float(inv.total_amount),
        "discount_type": inv.discount_type,
        "discount_id_no": inv.discount_id_no,
        "discount_beneficiary_name": inv.discount_beneficiary_name,
        "discount_beneficiary_tin": inv.discount_beneficiary_tin,
        "discount_label": statutory_discount_label(inv.discount_type),
        "discount_amount": float(inv.discount_amount),
        "vat_deduction": float(inv.vat_deduction or 0),
        "discount_base": float(inv.discount_base) if inv.discount_base is not None else None,
        "status": inv.status,
        "voided_at": to_business_iso(inv.voided_at),
        "voided_reason": inv.voided_reason,
        "voided_by": inv.voided_by,
        "reprint_count": inv.reprint_count or 0,
        "last_reprinted_at": to_business_iso(inv.last_reprinted_at),
        "items": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "description": item.description,
                "quantity": float(item.quantity),
                "unit_cost": float(item.unit_cost),
                "line_total": float(item.line_total),
                "tax_line_classification": item.tax_line_classification,
                "statutory_discount_eligible": item.statutory_discount_eligible,
                "discount_deduction": (
                    float(item.discount_deduction) if item.discount_deduction is not None else None
                ),
            }
            for item in inv.items
        ],
    }


def _invoice_detail(inv: Invoice) -> dict:
    """Invoice with its void slip, return slips and what is still returnable."""
    data = _invoice_to_dict(inv)
    void_document = VoidDocument.query.filter_by(invoice_id=inv.id).first()
    returns = ReturnDocument.query.filter_by(invoice_id=inv.id).order_by(ReturnDocument.id).all()
    returned = returned_quantities(inv.id)
    data["void_document"] = void_document_to_dict(void_document) if void_document else None
    data["returns"] = [return_document_to_dict(document) for document in returns]
    data["refunded_total"] = float(sum((document.refund_amount for document in returns), 0))
    late = LateSale.query.filter_by(invoice_id=inv.id).first()
    data["late_entry"] = {
        "late_sale_id": late.id,
        "rung_up_at": (
            late.client_captured_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            if late.client_captured_at.tzinfo else late.client_captured_at.isoformat() + "Z"
        ),
        "original_terminal_id": late.terminal_id,
        "original_cashier_shift_id": late.cashier_shift_id,
    } if late else None
    for item in data["items"]:
        item["returned_quantity"] = float(returned.get(item["id"], 0))
    return data


class InvoiceIssueError(ValueError):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


def _checkout_tin(data, field, label):
    try:
        return normalize_tin(data.get(field), allow_branch=True, label=label)
    except TaxIdError as exc:
        raise InvoiceIssueError(str(exc), 400) from exc


def _issue_invoice(
    *, user, organization_id, branch_id, terminal_id, cashier_shift_id,
    submission, data, created_by_membership_id, cashier_label, late_entry=None,
):
    """Price, number and record one sale; the caller commits.

    Shared by checkout and by recording a late (offline) sale. Raises
    InvoiceIssueError for a sale that can't be issued, and IntegrityError if
    the same client transaction was recorded concurrently.
    """
    user_id = user.id
    cart = submission["items"]
    buyer_tin = _checkout_tin(data, "buyer_tin", "Buyer TIN")
    beneficiary_tin = _checkout_tin(data, "discount_beneficiary_tin", "Discount beneficiary TIN")

    # --- Step 1: validate stock + resolve line items ---
    quantities_by_product = {}
    for entry in cart:
        try:
            product_id = int(entry["product_id"])
            quantity = Decimal(str(entry["quantity"]))
        except (KeyError, TypeError, ValueError):
            raise InvoiceIssueError("Invalid cart item", 400)
        quantities_by_product[product_id] = quantities_by_product.get(product_id, Decimal("0")) + quantity

    line_items = []
    products_to_update = []

    for product_id, qty in quantities_by_product.items():
        record = (
            db.session.query(Product, BranchProduct)
            .join(
                BranchProduct,
                (BranchProduct.product_id == Product.id)
                & (BranchProduct.organization_id == Product.organization_id),
            )
            .filter(
                Product.id == product_id,
                Product.organization_id == organization_id,
                BranchProduct.branch_id == branch_id,
                BranchProduct.is_archived.is_(False),
                BranchProduct.is_active.is_(True),
            )
            .with_for_update()
            .first()
        )
        if not record:
            raise InvoiceIssueError(f"Product {product_id} not found", 404)
        product, branch_product = record

        if qty <= 0:
            raise InvoiceIssueError("Quantity must be greater than zero", 400)

        if branch_product.stock_quantity < qty:
            raise InvoiceIssueError(
                f"Insufficient stock for {product.name}. Available: {branch_product.stock_quantity}{product.unit}",
                400,
            )

        unit_cost = Decimal(str(product.price))
        line_total = (unit_cost * qty).quantize(Decimal("0.01"))
        tax_cls = resolve_tax_classification(product.tax_classification, user.vat_status)

        line_items.append({
            "product_id": product.id,
            "description": product.name + (f" ({product.cut_type})" if product.cut_type else ""),
            "quantity": qty,
            "unit_cost": unit_cost,
            "line_total": line_total,
            "tax_line_classification": tax_cls,
            "eligible": bool(product.statutory_discount_eligible),
        })
        products_to_update.append((product, branch_product, qty))

    # --- Step 2: compute totals ---
    totals = compute_invoice_totals(
        [{"line_total": li["line_total"], "tax_line_classification": li["tax_line_classification"]} for li in line_items],
        user.vat_status,
    )

    discount_type = data.get("discount_type") or None
    try:
        discount = compute_line_discounts(discount_type, line_items)
    except NoEligibleItemsError as exc:
        raise InvoiceIssueError(str(exc), 400) from exc
    except ValueError:
        raise InvoiceIssueError("Select a valid statutory discount type", 400)
    for li, deduction in zip(line_items, discount["line_deductions"]):
        li["discount_deduction"] = deduction

    if discount["discount_type"]:
        if not (data.get("discount_id_no") or "").strip():
            raise InvoiceIssueError("Discount beneficiary ID number is required", 400)
        if not (data.get("discount_beneficiary_name") or "").strip():
            raise InvoiceIssueError("Discount beneficiary name is required", 400)

    discount_amount = discount["discount_amount"]
    vat_deduction = discount["vat_deduction"]
    total_amount = totals["total_amount"] - discount["total_deduction"]
    if total_amount < 0:
        raise InvoiceIssueError("Discount cannot exceed the invoice total", 400)

    payment_mode = data.get("payment_mode", "cash")
    if payment_mode != "cash":
        raise InvoiceIssueError("Only cash payment is currently supported", 400)
    try:
        cash_tendered = Decimal(str(data.get("cash_tendered", total_amount)))
    except Exception:
        raise InvoiceIssueError("Invalid cash tendered amount", 400)
    if cash_tendered < total_amount:
        raise InvoiceIssueError("Cash tendered is less than the amount due", 400)
    change_amount = cash_tendered - total_amount

    # --- Step 3: next number in this terminal's series ---
    # The row lock makes concurrent sales on one terminal take turns.
    terminal = Terminal.query.filter_by(
        id=terminal_id, organization_id=organization_id
    ).with_for_update().one()
    reset_counter, invoice_number = terminal.next_invoice_number()

    # --- Step 4: create invoice record ---
    invoice = Invoice(
        user_id=user_id,
        organization_id=organization_id,
        branch_id=branch_id,
        created_by_membership_id=created_by_membership_id,
        terminal_id=terminal_id,
        cashier_shift_id=cashier_shift_id,
        client_transaction_id=submission["client_transaction_id"],
        client_captured_at=submission["client_captured_at"],
        request_fingerprint=submission["request_fingerprint"],
        invoice_number=invoice_number,
        reset_counter=reset_counter,
        invoice_type=data.get("invoice_type", "cash"),
        date_time=utc_now_naive(),
        cashier_name=cashier_label,
        payment_mode="cash",
        cash_tendered=cash_tendered,
        change_amount=change_amount,
        buyer_name=(data.get("buyer_name") or "").strip() or None,
        buyer_address=(data.get("buyer_address") or "").strip() or None,
        buyer_tin=buyer_tin,
        buyer_business_style=(data.get("buyer_business_style") or "").strip() or None,
        seller_snapshot_json=canonical_json(seller_snapshot(user, terminal)),
        vatable_sales=totals["vatable_sales"],
        vat_amount=totals["vat_amount"],
        vat_exempt_sales=totals["vat_exempt_sales"],
        zero_rated_sales=totals["zero_rated_sales"],
        sspt_sales=totals["sspt_sales"],
        percentage_tax_amount=totals["percentage_tax_amount"],
        subtotal=totals["subtotal"],
        total_amount=total_amount,
        discount_type=discount["discount_type"],
        discount_id_no=(data.get("discount_id_no") or "").strip() or None,
        discount_beneficiary_name=(data.get("discount_beneficiary_name") or "").strip() or None,
        discount_beneficiary_tin=beneficiary_tin,
        discount_amount=discount_amount,
        discount_base=discount["discount_base"] if discount["discount_type"] else None,
        vat_deduction=vat_deduction,
        status="active",
    )
    db.session.add(invoice)
    db.session.flush()  # get invoice.id; a duplicate submission raises IntegrityError

    # --- Step 5: create invoice items + deduct stock ---
    for li in line_items:
        item = InvoiceItem(
            invoice_id=invoice.id,
            product_id=li["product_id"],
            description=li["description"],
            quantity=li["quantity"],
            unit_cost=li["unit_cost"],
            line_total=li["line_total"],
            tax_line_classification=li["tax_line_classification"],
            statutory_discount_eligible=li["eligible"],
            discount_deduction=li["discount_deduction"],
        )
        db.session.add(item)

    for product, branch_product, qty in products_to_update:
        before_stock = float(branch_product.stock_quantity)
        branch_product.stock_quantity -= qty
        product.stock_quantity = branch_product.stock_quantity

        add_audit_event(
            user_id=user_id,
            entity_type="product",
            entity_id=product.id,
            action="sale_deduction",
            branch_id=branch_id,
            before={"stock_quantity": before_stock},
            after={"stock_quantity": float(branch_product.stock_quantity)},
        )

    db.session.flush()

    # --- Step 6: e-journal entry ---
    snapshot = _invoice_to_dict(invoice)
    if late_entry:
        snapshot["late_entry"] = late_entry
    db.session.add(EJournalEntry(
        user_id=user_id,
        organization_id=organization_id,
        branch_id=branch_id,
        terminal_id=terminal_id,
        cashier_shift_id=cashier_shift_id,
        created_by_membership_id=created_by_membership_id,
        entry_date=business_today(user.business_day_cutoff),
        entry_type="invoice",
        reference_id=invoice.id,
        snapshot_json=json.dumps(snapshot),
    ))
    add_audit_event(
        user_id=user_id,
        entity_type="invoice",
        entity_id=invoice.id,
        action="create",
        branch_id=branch_id,
        actor=acting_user().actor_label,
        terminal_id=(
            json.loads(invoice.seller_snapshot_json).get("machine_identification_number")
            or terminal.code
        ),
        after=snapshot,
    )
    return invoice



@invoices_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("pos")
def create_invoice():
    user_id = business_account_id()
    user = User.query.filter_by(id=user_id).with_for_update().first()
    data = request.get_json(silent=True)
    membership = current_membership()
    try:
        submission = normalize_invoice_submission(data)
        check_invoice_details(data)
        branch_id = resolve_branch_id(submission["branch_id"], required=True)
    except InvoiceSubmissionError as exc:
        return _submission_error(str(exc), 400, exc.code)
    except TenantScopeError as exc:
        return _submission_error(str(exc), exc.status_code, "BRANCH_SCOPE_ERROR")

    existing_response = _existing_submission_response(
        membership.organization_id, submission
    )
    if existing_response:
        return existing_response

    try:
        terminal_id, cashier_shift_id = _sale_shift_context(
            membership,
            branch_id,
            submission["terminal_id"],
            submission["cashier_shift_id"],
        )
    except SaleShiftContextError as exc:
        return _submission_error(
            str(exc),
            exc.status_code,
            exc.code,
            manager_review_required=exc.manager_review_required,
        )

    today = business_today(user.business_day_cutoff)
    existing_z = closing_z_reading(
        membership.organization_id, branch_id, terminal_id, today
    )
    if existing_z:
        return _submission_error(
            "A Z-Reading has closed today on this terminal. No further sales can be recorded on it for this business date.",
            409,
            "TERMINAL_DAY_CLOSED",
            manager_review_required=True,
            z_reading_id=existing_z.id,
            generated_at=to_business_iso(existing_z.generated_at),
        )

    try:
        invoice = _issue_invoice(
            user=user,
            organization_id=membership.organization_id,
            branch_id=branch_id,
            terminal_id=terminal_id,
            cashier_shift_id=cashier_shift_id,
            submission=submission,
            data=data,
            created_by_membership_id=membership.id,
            cashier_label=acting_user().actor_label,
        )
    except InvoiceIssueError as exc:
        db.session.rollback()
        # A queued device hands a SALE_REFUSED sale to managers (late sales).
        return _submission_error(str(exc), exc.status_code, "SALE_REFUSED")
    except IntegrityError:
        db.session.rollback()
        existing_response = _existing_submission_response(
            membership.organization_id, submission
        )
        if existing_response:
            return existing_response
        raise

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing_response = _existing_submission_response(
            membership.organization_id, submission
        )
        if existing_response:
            return existing_response
        raise

    return _submission_response(invoice, idempotent=False)


@invoices_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("invoices")
def list_invoices():
    user_id = business_account_id()
    try:
        branch_id = resolve_branch_id(
            request.args.get("branch_id"), required=False
        )
        query = _invoice_query(branch_id)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    date_value = request.args.get("date")
    start_value = request.args.get("start")
    end_value = request.args.get("end")
    status = request.args.get("status")

    try:
        if date_value:
            selected_date = datetime.strptime(date_value, "%Y-%m-%d").date()
            user = User.query.get(user_id)
            start_dt, end_dt = business_day_utc_bounds(selected_date, user.business_day_cutoff)
            query = query.filter(Invoice.date_time >= start_dt, Invoice.date_time <= end_dt)
        else:
            if start_value:
                query = query.filter(Invoice.date_time >= datetime.fromisoformat(start_value))
            if end_value:
                query = query.filter(Invoice.date_time < datetime.fromisoformat(end_value))
    except ValueError:
        return jsonify({"error": "Invalid date format"}), 400

    if status in ("active", "voided"):
        query = query.filter_by(status=status)

    limit_value = request.args.get("limit")
    if limit_value is None:
        # Legacy contract (frontends deployed before pagination): bare list.
        invoices = (
            query.options(selectinload(Invoice.items))
            .order_by(Invoice.date_time.desc(), Invoice.id.desc())
            .all()
        )
        return jsonify([_invoice_to_dict(inv) for inv in invoices]), 200

    try:
        limit = int(limit_value)
        offset = int(request.args.get("offset", 0))
    except ValueError:
        return jsonify({"error": "limit and offset must be integers"}), 400
    if not 1 <= limit <= MAX_INVOICE_PAGE_SIZE or offset < 0:
        return jsonify({
            "error": f"limit must be 1-{MAX_INVOICE_PAGE_SIZE} and offset must be >= 0"
        }), 400

    # Summary covers the whole period/status selection, not just this page
    # and not the search box, matching what the invoices page displays.
    summary_row = query.with_entities(
        func.count(Invoice.id),
        func.coalesce(func.sum(case((Invoice.status == "active", 1), else_=0)), 0),
        func.coalesce(func.sum(case((Invoice.status == "voided", 1), else_=0)), 0),
        func.coalesce(
            func.sum(case((Invoice.status == "active", Invoice.total_amount), else_=0)),
            0,
        ),
    ).order_by(None).one()

    search = (request.args.get("q") or "").strip()
    page_query = query
    if search:
        pattern = f"%{search.replace('%', '').replace('_', '')}%"
        page_query = page_query.filter(or_(
            Invoice.invoice_number.ilike(pattern),
            Invoice.status.ilike(pattern),
            Invoice.invoice_type.ilike(pattern),
            Invoice.buyer_name.ilike(pattern),
            Invoice.discount_beneficiary_name.ilike(pattern),
        ))
    matching_count = page_query.order_by(None).count() if search else summary_row[0]

    invoices = (
        page_query.options(selectinload(Invoice.items))
        .order_by(Invoice.date_time.desc(), Invoice.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return jsonify({
        "items": [_invoice_to_dict(inv) for inv in invoices],
        "total_count": int(matching_count),
        "has_more": offset + len(invoices) < matching_count,
        "summary": {
            "invoice_count": int(summary_row[0]),
            "active_count": int(summary_row[1]),
            "voided_count": int(summary_row[2]),
            "active_total": float(summary_row[3] or 0),
        },
    }), 200


def build_invoice_register(user, selected_date, invoices) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Invoices and Voids"
    header_fill = PatternFill("solid", fgColor="7F1D2D")
    total_fill = PatternFill("solid", fgColor="F5E8EA")
    white_bold = Font(color="FFFFFF", bold=True)
    bold = Font(bold=True)
    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    currency = '"PHP" #,##0.00'

    ws.merge_cells("A1:I1")
    ws["A1"] = user.business_name
    ws["A1"].font = Font(size=16, bold=True, color="FFFFFF")
    ws["A1"].fill = header_fill
    ws["A1"].alignment = Alignment(horizontal="center")
    ws.merge_cells("A2:I2")
    ws["A2"] = f"Invoice and Void Register - {selected_date.isoformat()}"
    ws["A2"].font = bold
    ws["A2"].alignment = Alignment(horizontal="center")

    headers = ["Invoice No.", "Time", "Status", "Type", "Items", "Subtotal", "Discount", "Total", "Void Reason"]
    for column, value in enumerate(headers, start=1):
        cell = ws.cell(4, column, value)
        cell.fill = header_fill
        cell.font = white_bold
        cell.border = border

    for row, invoice in enumerate(invoices, start=5):
        values = [
            invoice.register_label,
            to_business_datetime(invoice.date_time).strftime("%H:%M:%S"),
            invoice.status.title(),
            invoice.invoice_type.title(),
            len(invoice.items),
            float(invoice.subtotal),
            float(invoice.discount_amount),
            float(invoice.total_amount),
            invoice.voided_reason or "",
        ]
        for column, value in enumerate(values, start=1):
            cell = ws.cell(row, column, value)
            cell.border = border
            if column in (6, 7, 8):
                cell.number_format = currency

    total_row = 5 + len(invoices)
    ws.cell(total_row, 1, "ACTIVE SALES TOTAL").font = bold
    active_total = sum((invoice.total_amount for invoice in invoices if invoice.status == "active"), Decimal("0"))
    ws.cell(total_row, 8, float(active_total)).number_format = currency
    ws.cell(total_row + 1, 1, "VOID COUNT").font = bold
    ws.cell(total_row + 1, 8, sum(1 for invoice in invoices if invoice.status == "voided"))
    for row in (total_row, total_row + 1):
        for column in range(1, 10):
            ws.cell(row, column).border = border
            ws.cell(row, column).fill = total_fill

    widths = (22, 12, 12, 12, 10, 16, 16, 16, 32)
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    ws.freeze_panes = "A5"
    ws.sheet_view.showGridLines = False

    items_ws = wb.create_sheet("Invoice Items")
    item_headers = ["Invoice No.", "Status", "Time", "Product", "Quantity", "Unit Price", "Line Total", "Tax Classification"]
    for column, value in enumerate(item_headers, start=1):
        cell = items_ws.cell(1, column, value)
        cell.fill = header_fill
        cell.font = white_bold
        cell.border = border
    item_row = 2
    for invoice in invoices:
        for item in invoice.items:
            values = [
                invoice.register_label,
                invoice.status.title(),
                to_business_datetime(invoice.date_time).strftime("%H:%M:%S"),
                item.description,
                float(item.quantity),
                float(item.unit_cost),
                float(item.line_total),
                item.tax_line_classification.replace("_", " ").title(),
            ]
            for column, value in enumerate(values, start=1):
                cell = items_ws.cell(item_row, column, value)
                cell.border = border
                if column in (6, 7):
                    cell.number_format = currency
            item_row += 1
    item_widths = (16, 12, 12, 32, 12, 16, 16, 22)
    for column, width in enumerate(item_widths, start=1):
        items_ws.column_dimensions[get_column_letter(column)].width = width
    items_ws.freeze_panes = "A2"
    items_ws.sheet_view.showGridLines = False

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


@invoices_bp.route("/export", methods=["GET"])
@jwt_required()
@permission_required("invoices", "reports")
def export_invoices():
    user_id = business_account_id()
    date_value = request.args.get("date")
    if not date_value:
        return jsonify({"error": "date is required"}), 400
    try:
        selected_date = datetime.strptime(date_value, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "date must use YYYY-MM-DD format"}), 400

    user = User.query.get(user_id)
    start_dt, end_dt = business_day_utc_bounds(selected_date, user.business_day_cutoff)
    try:
        branch_id = resolve_branch_id(
            request.args.get("branch_id"), required=False
        )
        query = _invoice_query(branch_id)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    invoices = query.filter(
        Invoice.date_time >= start_dt,
        Invoice.date_time <= end_dt,
    ).options(selectinload(Invoice.items)).order_by(Invoice.date_time).all()
    output = build_invoice_register(user, selected_date, invoices)
    add_audit_event(
        user_id=user_id,
        entity_type="invoice_register",
        entity_id=int(selected_date.strftime("%Y%m%d")),
        action="export",
        branch_id=branch_id,
        actor=acting_user().actor_label,
        terminal_id=user.machine_identification_number,
        after={"format": "xlsx", "business_date": selected_date},
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=f"invoices-{selected_date.isoformat()}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@invoices_bp.route("/<int:invoice_id>", methods=["GET"])
@jwt_required()
@permission_required("pos", "invoices", "reports")
def get_invoice(invoice_id):
    try:
        invoice = _invoice_query(request.args.get("branch_id")).filter_by(id=invoice_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    return jsonify(_invoice_detail(invoice)), 200


@invoices_bp.route("/<int:invoice_id>/void", methods=["POST"])
@jwt_required()
@permission_required("sales.void")
def void_invoice(invoice_id):
    user_id = business_account_id()
    data = request.get_json() or {}
    try:
        invoice = (
            _invoice_query(data.get("branch_id"))
            .filter_by(id=invoice_id)
            .with_for_update()
            .first()
        )
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    membership = current_membership()

    if invoice.status == "voided":
        return jsonify({"error": "Invoice already voided"}), 409
    if returned_quantities(invoice.id):
        return jsonify({
            "error": "Items from this sale have been returned. Process a return for "
                     "the rest instead of voiding it."
        }), 409
    invoice_business_date = to_business_iso(invoice.date_time)[:10]
    existing_z = closing_z_reading(
        membership.organization_id,
        invoice.branch_id,
        invoice.terminal_id,
        datetime.strptime(invoice_business_date, "%Y-%m-%d").date(),
    )
    if existing_z:
        return jsonify({
            "error": "This business date is closed by a Z-Reading on this terminal. Voids and other adjustments are no longer allowed."
        }), 409

    reason = (data.get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "A void reason is required"}), 400
    user = User.query.get(user_id)
    before = _invoice_to_dict(invoice)
    shift = None
    if invoice.cashier_shift_id is not None:
        shift = CashierShift.query.filter_by(
            id=invoice.cashier_shift_id,
            organization_id=invoice.organization_id,
            branch_id=invoice.branch_id,
            terminal_id=invoice.terminal_id,
        ).with_for_update().first()

    # Restore stock for each item
    for item in invoice.items:
        if item.product_id:
            record = (
                db.session.query(Product, BranchProduct)
                .join(
                    BranchProduct,
                    (BranchProduct.product_id == Product.id)
                    & (BranchProduct.organization_id == Product.organization_id),
                )
                .filter(
                    Product.id == item.product_id,
                    Product.organization_id == invoice.organization_id,
                    BranchProduct.branch_id == invoice.branch_id,
                )
                .with_for_update()
                .first()
            )
            if record:
                product, branch_product = record
                before_stock = float(branch_product.stock_quantity)
                branch_product.stock_quantity += item.quantity
                product.stock_quantity = branch_product.stock_quantity
                add_audit_event(
                    user_id=user_id,
                    entity_type="product",
                    entity_id=product.id,
                    action="void_restock",
                    branch_id=invoice.branch_id,
                    before={"stock_quantity": before_stock},
                    after={"stock_quantity": float(branch_product.stock_quantity)},
                )

    voided_at = datetime.now(timezone.utc)
    invoice.status = "voided"
    invoice.voided_at = voided_at.replace(tzinfo=None)
    invoice.voided_reason = reason
    invoice.voided_by = acting_user().actor_label
    void_document = issue_void_document(
        invoice, user, membership, reason, acting_user().actor_label
    )

    adjustment = append_post_close_void_adjustment(
        invoice=invoice,
        shift=shift,
        membership=membership,
        reason=reason,
        occurred_at=voided_at,
    )
    if adjustment:
        db.session.flush()
        add_audit_event(
            user_id=user_id,
            entity_type="cashier_shift_adjustment",
            entity_id=adjustment.id,
            action="create",
            branch_id=invoice.branch_id,
            actor=acting_user().actor_label,
            terminal_id=user.machine_identification_number,
            after=adjustment_to_dict(adjustment),
        )

    db.session.add(EJournalEntry(
        user_id=user_id,
        organization_id=invoice.organization_id,
        branch_id=invoice.branch_id,
        terminal_id=invoice.terminal_id,
        cashier_shift_id=invoice.cashier_shift_id,
        created_by_membership_id=membership.id,
        entry_date=business_today(user.business_day_cutoff),
        entry_type="void",
        reference_id=invoice.id,
        snapshot_json=canonical_json({
            **_invoice_to_dict(invoice),
            "void_document": (
                void_document_to_dict(void_document) if void_document else None
            ),
        }),
    ))
    add_audit_event(
        user_id=user_id,
        entity_type="invoice",
        entity_id=invoice.id,
        action="void",
        branch_id=invoice.branch_id,
        actor=acting_user().actor_label,
        terminal_id=user.machine_identification_number,
        before=before,
        after=_invoice_to_dict(invoice),
    )

    db.session.commit()
    return jsonify({
        "message": "Invoice voided",
        "invoice": _invoice_detail(invoice),
        "void_document": void_document_to_dict(void_document) if void_document else None,
        "shift_adjustment": (
            adjustment_to_dict(adjustment) if adjustment else None
        ),
        "shift_reconciliation": (
            shift_reconciliation(shift, include_adjustments=True)
            if shift else None
        ),
    }), 200


def _receipt_tax_lines(data: dict, vat_status: str | None) -> list[tuple[str, float]]:
    """Tax breakdown lines for the printed invoice.

    A VAT-registered seller always shows its VAT lines; a non-VAT seller
    shows SSPT instead and prints VAT lines only if an amount is ever there,
    rather than a column of zeros that suggests it charges VAT.
    """
    is_vat = vat_status == "vat"
    lines = [
        ("VATable Sales", data["vatable_sales"], is_vat),
        ("VAT-Exempt Sales", data["vat_exempt_sales"], True),
        ("Zero-Rated Sales", data["zero_rated_sales"], is_vat),
        ("VAT Amount", data["vat_amount"], is_vat),
        ("SSPT Sales", data["sspt_sales"], not is_vat),
    ]
    if data["discount_amount"]:
        if data.get("discount_base") is not None:
            lines.append(("Discount-Eligible Sales", data["discount_base"], True))
        lines.append((f"Discount ({data['discount_label']})", data["discount_amount"], True))
    lines.append(("VAT Deduction", data["vat_deduction"], is_vat and bool(data["discount_amount"])))
    return [(label, amount) for label, amount, always in lines if always or amount]


def _invoice_html(invoice: Invoice, reprint: bool) -> str:
    data = _invoice_to_dict(invoice)
    seller = data["seller"]
    vat_label = "VAT REG TIN" if seller.get("vat_status") == "vat" else "NON-VAT REG TIN"
    branch_code = seller.get("branch_code") or "00000"
    discounted = bool(invoice.discount_amount and invoice.discount_amount > 0)
    # Mark the lines the statutory discount was computed on. Older invoices
    # recorded no per-line eligibility, so they print without marks.
    marks = discounted and any(item["statutory_discount_eligible"] for item in data["items"])
    item_rows = "".join(
        "<tr>"
        f"<td>{escape(item['description'])}{' *' if marks and item['statutory_discount_eligible'] else ''}</td>"
        f"<td>{item['quantity']:.3f}</td>"
        f"<td>{item['unit_cost']:,.2f}</td>"
        f"<td>{item['line_total']:,.2f}</td>"
        "</tr>"
        for item in data["items"]
    )
    reprint_line = (
        f"<div class='reprint'>REPRINT - {escape(to_business_iso(invoice.last_reprinted_at) or '')}</div>"
        if reprint
        else ""
    )
    buyer = ""
    if invoice.buyer_name or invoice.buyer_tin or invoice.buyer_business_style:
        buyer = (
            "<section><strong>BUYER</strong><br>"
            f"{escape(invoice.buyer_name or '')}<br>"
            f"TIN: {escape(invoice.buyer_tin or '')}<br>"
            f"Business style: {escape(invoice.buyer_business_style or '')}<br>"
            f"{escape(invoice.buyer_address or '')}</section>"
        )
    discount_section = ""
    if discounted:
        discount_section = (
            "<section><strong>STATUTORY DISCOUNT</strong><br>"
            f"Type: {escape((invoice.discount_type or '').replace('_', ' ').upper())}"
            f" ({escape(data['discount_label'] or '')})<br>"
            f"Beneficiary: {escape(invoice.discount_beneficiary_name or '')}<br>"
            f"TIN: {escape(invoice.discount_beneficiary_tin or '')}<br>"
            f"ID No.: {escape(invoice.discount_id_no or '')}<br>"
            + ("* Item qualifies for the discount<br>" if marks else "")
            + "<br>"
            "Signature: ______________________________</section>"
        )
    totals_rows = "".join(
        f"<div><span>{escape(label)}</span><span>PHP {amount:,.2f}</span></div>"
        for label, amount in _receipt_tax_lines(data, seller.get("vat_status"))
    )
    supplier_branch = seller.get("accredited_supplier_branch_code")
    supplier_tin = escape(seller.get("accredited_supplier_tin") or "")
    if supplier_tin and supplier_branch:
        supplier_tin = f"{supplier_tin}-{escape(supplier_branch)}"
    terminal_line = (
        f"<p>Terminal: {escape(seller['terminal_code'])}</p>"
        if seller.get("terminal_code") else ""
    )
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Invoice {escape(data['display_invoice_number'])}</title>
<style>
body{{font:12px Arial,sans-serif;width:76mm;margin:0 auto;color:#111}} h1,p{{margin:2px 0}}
header,footer,.center{{text-align:center}} table{{width:100%;border-collapse:collapse;margin:8px 0}}
th,td{{padding:3px 1px;border-bottom:1px dashed #777;text-align:right}} th:first-child,td:first-child{{text-align:left}}
.totals div{{display:flex;justify-content:space-between}} .grand{{font-size:16px;font-weight:700}}
.reprint{{font-size:18px;font-weight:700;text-align:center;border:2px solid #111;margin:6px 0}}
section{{margin:8px 0}} @media print{{button{{display:none}}}}
</style></head><body>
<header><h1>{escape(seller.get('registered_name') or '')}</h1>
<p>{escape(seller.get('business_name') or '')}</p>
<p>{escape(seller.get('business_address') or '')}</p>
<p>{vat_label}: {escape(seller.get('tin') or '')}-{escape(branch_code)}</p>
<p>MIN: {escape(seller.get('machine_identification_number') or '')}</p>
{terminal_line}
<p>Serial/License: {escape(seller.get('machine_serial_number') or seller.get('software_license_number') or '')}</p>
<h1>INVOICE</h1><p>No. {escape(data['display_invoice_number'])}</p>
<p>{escape(to_business_iso(invoice.date_time) or '')}</p></header>
{reprint_line}{buyer}{discount_section}
<table><thead><tr><th>Description</th><th>Qty</th><th>Unit</th><th>Amount</th></tr></thead>
<tbody>{item_rows}</tbody></table>
<div class="totals">
{totals_rows}
<div class="grand"><span>TOTAL</span><span>PHP {data['total_amount']:,.2f}</span></div>
<div><span>Cash</span><span>PHP {data['cash_tendered']:,.2f}</span></div>
<div><span>Change</span><span>PHP {data['change_amount']:,.2f}</span></div>
</div>
<footer><p>Cashier: {escape(invoice.cashier_name or '')}</p>
<p>Accreditation: {escape(seller.get('accreditation_number') or '')}</p>
<p>Accreditation issued: {escape(str(seller.get('accreditation_date_issued') or ''))} | valid until: {escape(str(seller.get('accreditation_valid_until') or ''))}</p>
<p>PTU: {escape(seller.get('ptu_number') or '')}</p>
<p>PTU issued: {escape(str(seller.get('ptu_date_issued') or ''))}</p>
<p>Supplier: {escape(seller.get('accredited_supplier_name') or '')}</p>
<p>{escape(seller.get('accredited_supplier_address') or '')}</p>
<p>Supplier TIN: {supplier_tin}</p>
<p>Software version: {escape(seller.get('software_version') or '')}</p>
<button onclick="window.print()">Print</button></footer></body></html>"""


@invoices_bp.route("/<int:invoice_id>/print", methods=["GET"])
@jwt_required()
@permission_required("pos", "invoices")
def print_invoice(invoice_id):
    try:
        invoice = _invoice_query(request.args.get("branch_id")).filter_by(id=invoice_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    return Response(_invoice_html(invoice, False), mimetype="text/html")


@invoices_bp.route("/<int:invoice_id>/void-slip", methods=["GET"])
@jwt_required()
@permission_required("pos", "invoices")
def print_void_slip(invoice_id):
    try:
        invoice = _invoice_query(request.args.get("branch_id")).filter_by(id=invoice_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    document = VoidDocument.query.filter_by(invoice_id=invoice.id).first() if invoice else None
    if not document:
        return jsonify({"error": "No void slip for this invoice"}), 404
    return Response(void_slip_html(document, invoice), mimetype="text/html")


@invoices_bp.route("/<int:invoice_id>/reprint", methods=["POST"])
@jwt_required()
@permission_required("pos", "invoices")
def reprint_invoice(invoice_id):
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    try:
        invoice = _invoice_query(data.get("branch_id")).filter_by(
            id=invoice_id
        ).with_for_update().first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    user = User.query.get(user_id)
    invoice.reprint_count = (invoice.reprint_count or 0) + 1
    invoice.last_reprinted_at = utc_now_naive()
    add_audit_event(
        user_id=user_id,
        entity_type="invoice",
        entity_id=invoice.id,
        action="reprint",
        branch_id=invoice.branch_id,
        actor=acting_user().actor_label,
        terminal_id=user.machine_identification_number,
        after={
            "invoice_number": invoice.invoice_number,
            "reprint_count": invoice.reprint_count,
            "reprinted_at": invoice.last_reprinted_at,
        },
    )
    db.session.commit()
    return Response(_invoice_html(invoice, True), mimetype="text/html")
