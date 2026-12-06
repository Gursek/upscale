"""Expenses, mainly supplier deliveries.

* Paid from the drawer: tied to an open cashier shift and deducted from that
  shift's expected cash at close. Can only be voided while the shift is open,
  so a closed shift's cash count is never rewritten.
* Delivery items linked to a product restock inventory with the same audit
  and e-journal trail as the Inventory page; voiding reverses them.
* Expenses never change invoices, X/Z readings or sales totals.
"""

import os
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from uuid import uuid4

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy.orm import selectinload
from werkzeug.utils import secure_filename

from models.cashier_shift import CashierShift
from models.db import db
from models.expense import (
    EXPENSE_CATEGORIES,
    PAYMENT_METHODS,
    PAYMENT_SOURCES,
    Expense,
    ExpenseItem,
)
from models.supplier import Supplier
from models.user import User
from services.auth_context import acting_user, business_account_id, current_membership
from services.business_time import business_today, to_business_iso
from services.compliance import add_audit_event
from services.rbac import permission_required
from services.stock import StockError, change_stock, lock_branch_product
from services.tenant_scope import TenantScopeError, resolve_branch_id

expenses_bp = Blueprint("expenses", __name__)

MAX_PAGE_SIZE = 200
RECEIPT_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "heic"}
MAX_RECEIPT_BYTES = 8 * 1024 * 1024
CENT = Decimal("0.01")


class ExpenseError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _money(value, field, *, required=True, allow_zero=False):
    if value in (None, ""):
        if required:
            raise ExpenseError(f"{field} is required")
        return None
    try:
        amount = Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, ValueError):
        raise ExpenseError(f"{field} must be a number")
    if amount < 0 or (amount == 0 and not allow_zero):
        raise ExpenseError(f"{field} must be greater than zero")
    return amount


def _receipt_prefix(organization_id, branch_id):
    return f"organizations/{int(organization_id)}/branches/{int(branch_id)}/expense-receipts/"


def _expense_to_dict(expense: Expense) -> dict:
    supplier = db.session.get(Supplier, expense.supplier_id) if expense.supplier_id else None
    return {
        "id": expense.id,
        "branch_id": expense.branch_id,
        "expense_date": expense.expense_date.isoformat(),
        "category": expense.category,
        "supplier_id": expense.supplier_id,
        "supplier_name": supplier.name if supplier else None,
        "reference_number": expense.reference_number,
        "description": expense.description,
        "amount": float(expense.amount),
        "paid_from": expense.paid_from,
        "payment_method": expense.payment_method,
        "terminal_id": expense.terminal_id,
        "cashier_shift_id": expense.cashier_shift_id,
        "has_receipt": bool(expense.receipt_storage_path),
        "recorded_by": expense.recorded_by,
        "status": expense.status,
        "voided_at": to_business_iso(expense.voided_at),
        "voided_by": expense.voided_by,
        "void_reason": expense.void_reason,
        "created_at": to_business_iso(expense.created_at),
        "items": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "description": item.description,
                "quantity": float(item.quantity),
                "unit": item.unit,
                "unit_cost": float(item.unit_cost) if item.unit_cost is not None else None,
                "restocked": item.restocked,
            }
            for item in expense.items
        ],
    }


def _expense_query(branch_id=None):
    membership = current_membership()
    query = Expense.query.filter_by(organization_id=membership.organization_id)
    effective_branch_id = resolve_branch_id(branch_id, required=False)
    if effective_branch_id is not None:
        query = query.filter_by(branch_id=effective_branch_id)
    return query


def _audit(expense, action, before=None, after=None):
    add_audit_event(
        user_id=expense.user_id,
        entity_type="expense",
        entity_id=expense.id,
        action=action,
        branch_id=expense.branch_id,
        before=before,
        after=after,
    )


@expenses_bp.route("/options", methods=["GET"])
@jwt_required()
@permission_required("expenses")
def expense_options():
    return jsonify({
        "categories": list(EXPENSE_CATEGORIES),
        "payment_sources": list(PAYMENT_SOURCES),
        "payment_methods": list(PAYMENT_METHODS),
    }), 200


@expenses_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("expenses")
def list_expenses():
    try:
        query = _expense_query(request.args.get("branch_id"))
        start = request.args.get("start")
        end = request.args.get("end")
        if start:
            query = query.filter(Expense.expense_date >= date.fromisoformat(start))
        if end:
            query = query.filter(Expense.expense_date <= date.fromisoformat(end))
        limit = int(request.args.get("limit", 50))
        offset = int(request.args.get("offset", 0))
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    except ValueError:
        return jsonify({"error": "Invalid date, limit or offset"}), 400
    if not 1 <= limit <= MAX_PAGE_SIZE or offset < 0:
        return jsonify({"error": f"limit must be 1-{MAX_PAGE_SIZE}"}), 400

    for field in ("supplier_id", "cashier_shift_id"):
        if request.args.get(field):
            try:
                query = query.filter(getattr(Expense, field) == int(request.args[field]))
            except ValueError:
                return jsonify({"error": f"{field} must be an integer"}), 400
    for field in ("category", "paid_from", "status"):
        if request.args.get(field):
            query = query.filter(getattr(Expense, field) == request.args[field])

    # Totals cover the whole filtered period (active expenses only).
    active = query.filter(Expense.status == "active").order_by(None)
    by_category = {
        category: float(total or 0)
        for category, total in active.with_entities(
            Expense.category, db.func.sum(Expense.amount)
        ).group_by(Expense.category).all()
    }
    by_source = {
        source: float(total or 0)
        for source, total in active.with_entities(
            Expense.paid_from, db.func.sum(Expense.amount)
        ).group_by(Expense.paid_from).all()
    }
    total_count = query.order_by(None).count()
    expenses = (
        query.options(selectinload(Expense.items))
        .order_by(Expense.expense_date.desc(), Expense.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return jsonify({
        "items": [_expense_to_dict(expense) for expense in expenses],
        "total_count": total_count,
        "has_more": offset + len(expenses) < total_count,
        "summary": {
            "total": round(sum(by_category.values()), 2),
            "by_category": by_category,
            "by_source": by_source,
        },
    }), 200


@expenses_bp.route("/<int:expense_id>", methods=["GET"])
@jwt_required()
@permission_required("expenses")
def get_expense(expense_id):
    try:
        expense = _expense_query().filter_by(id=expense_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not expense:
        return jsonify({"error": "Expense not found"}), 404
    return jsonify(_expense_to_dict(expense)), 200


def _parse_items(data, organization_id):
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list):
        raise ExpenseError("items must be a list")
    parsed = []
    for index, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            raise ExpenseError(f"Item {index} is invalid")
        try:
            quantity = Decimal(str(raw.get("quantity")))
        except (InvalidOperation, ValueError, TypeError):
            raise ExpenseError(f"Item {index}: quantity must be a number")
        if quantity <= 0:
            raise ExpenseError(f"Item {index}: quantity must be greater than zero")
        unit_cost = _money(raw.get("unit_cost"), f"Item {index}: unit cost", required=False, allow_zero=True)
        product_id = raw.get("product_id")
        if product_id not in (None, ""):
            try:
                product_id = int(product_id)
            except (TypeError, ValueError):
                raise ExpenseError(f"Item {index}: product_id must be an integer")
        else:
            product_id = None
        description = str(raw.get("description") or "").strip()
        if not product_id and not description:
            raise ExpenseError(f"Item {index}: choose a product or enter a description")
        parsed.append({
            "product_id": product_id,
            "description": description,
            "quantity": quantity,
            "unit_cost": unit_cost,
            "restock": bool(raw.get("restock", product_id is not None)) and product_id is not None,
        })
    return parsed


@expenses_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("expenses")
def create_expense():
    membership = current_membership()
    account_id = business_account_id()
    account = db.session.get(User, account_id)
    data = request.get_json(silent=True) or {}

    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    try:
        category = data.get("category")
        if category not in EXPENSE_CATEGORIES:
            raise ExpenseError(f"category must be one of {', '.join(EXPENSE_CATEGORIES)}")
        amount = _money(data.get("amount"), "Amount")
        paid_from = data.get("paid_from")
        if paid_from not in PAYMENT_SOURCES:
            raise ExpenseError("paid_from must be 'drawer' or 'separate'")
        payment_method = data.get("payment_method") or "cash"
        if payment_method not in PAYMENT_METHODS:
            raise ExpenseError(f"payment_method must be one of {', '.join(PAYMENT_METHODS)}")
        try:
            expense_date = (
                date.fromisoformat(data["expense_date"])
                if data.get("expense_date")
                else business_today(account.business_day_cutoff)
            )
        except ValueError:
            raise ExpenseError("expense_date must use YYYY-MM-DD")

        supplier_id = data.get("supplier_id")
        if supplier_id not in (None, ""):
            supplier = Supplier.query.filter_by(
                id=int(supplier_id), organization_id=membership.organization_id
            ).first()
            if not supplier:
                raise ExpenseError("Supplier not found", 404)
            supplier_id = supplier.id
        else:
            supplier_id = None

        shift = None
        if paid_from == "drawer":
            if payment_method != "cash":
                raise ExpenseError("Drawer payouts must be cash")
            shift_id = data.get("cashier_shift_id")
            if not shift_id:
                raise ExpenseError("Choose the open cashier shift whose drawer paid this")
            shift = CashierShift.query.filter_by(
                id=int(shift_id),
                organization_id=membership.organization_id,
                branch_id=branch_id,
            ).with_for_update().first()
            if not shift:
                raise ExpenseError("Cashier shift not found", 404)
            if shift.status != "open":
                raise ExpenseError(
                    "That shift is closed. Record this as paid from a separate fund, "
                    "or open a shift first.",
                    409,
                )
            from routes.cashier_shifts import expected_drawer_cash

            available = expected_drawer_cash(shift)
            if amount > available:
                raise ExpenseError(
                    f"The drawer should only have PHP {available:,.2f}. "
                    "Pay the rest from a separate fund.",
                    409,
                )

        items = _parse_items(data, membership.organization_id)
    except ExpenseError as exc:
        return jsonify({"error": str(exc)}), exc.status
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid expense details"}), 400

    actor = acting_user()
    expense = Expense(
        organization_id=membership.organization_id,
        branch_id=branch_id,
        user_id=account_id,
        created_by_membership_id=membership.id,
        recorded_by=actor.actor_label,
        expense_date=expense_date,
        category=category,
        supplier_id=supplier_id,
        reference_number=(str(data.get("reference_number") or "").strip() or None),
        description=(str(data.get("description") or "").strip() or None),
        amount=amount,
        paid_from=paid_from,
        payment_method="cash" if paid_from == "drawer" else payment_method,
        terminal_id=shift.terminal_id if shift else None,
        cashier_shift_id=shift.id if shift else None,
        status="active",
    )
    db.session.add(expense)
    db.session.flush()

    supplier_name = db.session.get(Supplier, supplier_id).name if supplier_id else None
    for item in items:
        product = None
        if item["product_id"]:
            record = lock_branch_product(membership.organization_id, item["product_id"], branch_id)
            if not record:
                db.session.rollback()
                return jsonify({"error": f"Product {item['product_id']} not found in this branch"}), 404
            product, branch_product = record
            if item["restock"]:
                change_stock(
                    product=product,
                    branch_product=branch_product,
                    delta=item["quantity"],
                    action="restock",
                    notes=f"Delivery{f' from {supplier_name}' if supplier_name else ''} (expense #{expense.id})",
                    account_user_id=account_id,
                    membership=membership,
                    branch_id=branch_id,
                )
        db.session.add(ExpenseItem(
            expense_id=expense.id,
            organization_id=membership.organization_id,
            product_id=product.id if product else None,
            description=item["description"] or product.name,
            quantity=item["quantity"],
            unit=product.unit if product else None,
            unit_cost=item["unit_cost"],
            restocked=item["restock"],
        ))
    db.session.flush()
    db.session.refresh(expense)
    _audit(expense, "create", after=_expense_to_dict(expense))
    db.session.commit()
    return jsonify(_expense_to_dict(expense)), 201


@expenses_bp.route("/<int:expense_id>/void", methods=["POST"])
@jwt_required()
@permission_required("expenses")
def void_expense(expense_id):
    membership = current_membership()
    reason = str((request.get_json(silent=True) or {}).get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "A reason is required"}), 400
    try:
        expense = _expense_query().filter_by(id=expense_id).with_for_update().first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not expense:
        return jsonify({"error": "Expense not found"}), 404
    if expense.status == "voided":
        return jsonify({"error": "Expense already voided"}), 409
    if expense.paid_from == "drawer":
        shift = db.session.get(CashierShift, expense.cashier_shift_id)
        if not shift or shift.status != "open":
            return jsonify({
                "error": "This was paid from a drawer whose shift is already closed, "
                "so it can't be voided. Record a correcting entry instead."
            }), 409

    before = _expense_to_dict(expense)
    try:
        for item in expense.items:
            if not (item.restocked and item.product_id):
                continue
            record = lock_branch_product(
                expense.organization_id, item.product_id, expense.branch_id
            )
            if not record:
                continue
            product, branch_product = record
            change_stock(
                product=product,
                branch_product=branch_product,
                delta=-Decimal(str(item.quantity)),
                action="adjustment",
                notes=f"Reversed delivery (voided expense #{expense.id}): {reason}",
                account_user_id=expense.user_id,
                membership=membership,
                branch_id=expense.branch_id,
            )
    except StockError as exc:
        db.session.rollback()
        return jsonify({
            "error": f"{exc}. Adjust the stock on the Inventory page first, then void again."
        }), 409

    expense.status = "voided"
    expense.voided_at = datetime.now(timezone.utc)
    expense.voided_by = acting_user().actor_label
    expense.void_reason = reason
    _audit(expense, "void", before=before, after=_expense_to_dict(expense))
    db.session.commit()
    return jsonify(_expense_to_dict(expense)), 200


@expenses_bp.route("/<int:expense_id>/receipt", methods=["POST"])
@jwt_required()
@permission_required("expenses")
def upload_receipt(expense_id):
    from routes.products import _supabase_storage_client

    try:
        expense = _expense_query().filter_by(id=expense_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not expense:
        return jsonify({"error": "Expense not found"}), 404
    if expense.status != "active":
        return jsonify({"error": "Voided expenses can't take a new receipt"}), 409

    upload = request.files.get("receipt")
    if not upload or not upload.filename:
        return jsonify({"error": "Receipt image is required"}), 400
    filename = secure_filename(upload.filename)
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in RECEIPT_EXTENSIONS:
        return jsonify({"error": "Use a PNG, JPG, WEBP or HEIC photo"}), 400
    upload.seek(0, os.SEEK_END)
    size = upload.tell()
    upload.seek(0)
    if size > MAX_RECEIPT_BYTES:
        return jsonify({"error": "Receipt photo must be 8 MB or smaller"}), 400

    storage_path = f"{_receipt_prefix(expense.organization_id, expense.branch_id)}{uuid4().hex}.{extension}"
    supabase, bucket = _supabase_storage_client()
    if supabase:
        try:
            supabase.storage.from_(bucket).upload(
                storage_path,
                upload.read(),
                {"content-type": upload.mimetype or f"image/{extension}", "upsert": "false"},
            )
        except Exception as exc:
            current_app.logger.warning("Expense receipt upload failed: %s", type(exc).__name__)
            return jsonify({"error": "Receipt upload failed. Try again."}), 500
    else:
        if os.getenv("FLASK_ENV", "development").lower() not in {"development", "test", "testing"}:
            return jsonify({"error": "Storage is not configured for receipt uploads"}), 503
        target = os.path.join(current_app.static_folder, "uploads", *storage_path.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        upload.save(target)

    before = {"has_receipt": bool(expense.receipt_storage_path)}
    expense.receipt_storage_path = storage_path
    _audit(expense, "attach_receipt", before=before, after={"has_receipt": True})
    db.session.commit()
    return jsonify(_expense_to_dict(expense)), 200


@expenses_bp.route("/<int:expense_id>/receipt-url", methods=["GET"])
@jwt_required()
@permission_required("expenses")
def receipt_url(expense_id):
    from routes.products import _supabase_storage_client

    try:
        expense = _expense_query().filter_by(id=expense_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not expense or not expense.receipt_storage_path:
        return jsonify({"error": "Receipt not found"}), 404
    path = expense.receipt_storage_path
    if not path.startswith(_receipt_prefix(expense.organization_id, expense.branch_id)) or (
        PurePosixPath(path).name != path.rsplit("/", 1)[-1]
    ):
        return jsonify({"error": "Receipt not found"}), 404

    supabase, bucket = _supabase_storage_client()
    if supabase:
        try:
            signed = supabase.storage.from_(bucket).create_signed_url(path, 300)
        except Exception as exc:
            current_app.logger.warning("Receipt signing failed: %s", type(exc).__name__)
            return jsonify({"error": "Receipt is temporarily unavailable"}), 503
        if isinstance(signed, dict):
            url = signed.get("signedURL") or signed.get("signed_url")
        else:
            url = str(signed) if signed else None
        if not url:
            return jsonify({"error": "Receipt is temporarily unavailable"}), 503
    elif os.getenv("FLASK_ENV", "development").lower() in {"development", "test", "testing"}:
        url = f"/static/uploads/{path}"
    else:
        return jsonify({"error": "Receipt is temporarily unavailable"}), 503
    return jsonify({"receipt_url": url, "expires_in": 300}), 200
