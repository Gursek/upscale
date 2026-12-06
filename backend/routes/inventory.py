from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime, date
from decimal import Decimal
import json

from models.db import db
from models.audit_log import AuditLog
from models.branch_product import BranchProduct
from models.product import Product
from models.user import User
from services.compliance import add_audit_event
from models.ejournal import EJournalEntry
from services.business_time import business_today, to_business_iso
from services.rbac import permission_required, roles_required
from services.auth_context import current_membership, acting_user, business_account_id
from services.tenant_scope import TenantScopeError, resolve_branch_id

inventory_bp = Blueprint("inventory", __name__)

INVENTORY_HISTORY_ACTIONS = ("restock", "adjustment", "sale_deduction", "void_restock")


def _stock_snapshot(product: Product, branch_product: BranchProduct, **extra) -> dict:
    snapshot = {
        "product_id": product.id,
        "product_name": product.name,
        "unit": product.unit,
        "stock_quantity": float(branch_product.stock_quantity),
    }
    snapshot.update(extra)
    return snapshot


def _log_inventory_action(user_id, product_id, action, branch_id, before, after):
    add_audit_event(
        user_id=user_id,
        entity_type="product",
        entity_id=product_id,
        action=action,
        branch_id=branch_id,
        before=before,
        after=after,
    )


def _log_ejournal(user_id, product_id, snapshot, membership, branch_id):
    db.session.add(EJournalEntry(
        user_id=user_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        created_by_membership_id=membership.id,
        entry_date=business_today(User.query.get(user_id).business_day_cutoff),
        entry_type="adjustment",
        reference_id=product_id,
        snapshot_json=json.dumps(snapshot),
    ))


def _inventory_record(product_id, branch_id):
    membership = current_membership()
    return (
        db.session.query(Product, BranchProduct)
        .join(
            BranchProduct,
            (BranchProduct.product_id == Product.id)
            & (BranchProduct.organization_id == Product.organization_id),
        )
        .filter(
            Product.id == product_id,
            Product.organization_id == membership.organization_id,
            BranchProduct.branch_id == branch_id,
            BranchProduct.is_archived.is_(False),
        )
        .with_for_update()
        .first()
    )


@inventory_bp.route("/restock", methods=["POST"])
@jwt_required()
@permission_required("inventory")
def restock_product():
    user_id = business_account_id()
    data = request.get_json() or {}
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    product_id = data.get("product_id")
    if not product_id:
        return jsonify({"error": "product_id is required"}), 400

    try:
        quantity = Decimal(str(data.get("quantity", 0)))
    except Exception:
        return jsonify({"error": "Invalid quantity"}), 400

    if quantity <= 0:
        return jsonify({"error": "Quantity must be greater than zero"}), 400

    record = _inventory_record(product_id, branch_id)
    if not record:
        return jsonify({"error": "Product not found"}), 404
    product, branch_product = record

    notes = (data.get("notes") or "").strip()
    if not notes:
        return jsonify({"error": "Reason is required for stock additions"}), 400

    before = _stock_snapshot(product, branch_product)
    branch_product.stock_quantity += quantity
    product.stock_quantity = branch_product.stock_quantity
    product.updated_at = datetime.utcnow()
    after = _stock_snapshot(product, branch_product, quantity_added=float(quantity), notes=notes)

    _log_inventory_action(user_id, product.id, "restock", branch_id, before, after)
    _log_ejournal(user_id, product.id, {
        "type": "restock",
        "product_id": product.id,
        "product_name": product.name,
        "quantity_added": float(quantity),
        "before_stock": before["stock_quantity"],
        "after_stock": after["stock_quantity"],
        "notes": notes,
    }, membership, branch_id)

    db.session.commit()

    return jsonify({
        "message": "Stock restocked",
        "product_id": product.id,
        "stock_quantity": float(branch_product.stock_quantity),
        "unit": product.unit,
    }), 200


@inventory_bp.route("/adjust", methods=["POST"])
@jwt_required()
@permission_required("inventory")
def adjust_stock():
    user_id = business_account_id()
    data = request.get_json() or {}
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    product_id = data.get("product_id")
    if not product_id:
        return jsonify({"error": "product_id is required"}), 400

    reason = (data.get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "Reason is required for stock adjustments"}), 400

    try:
        new_quantity = Decimal(str(data.get("new_quantity")))
    except Exception:
        return jsonify({"error": "Invalid new_quantity"}), 400

    if new_quantity < 0:
        return jsonify({"error": "Stock quantity cannot be negative"}), 400

    record = _inventory_record(product_id, branch_id)
    if not record:
        return jsonify({"error": "Product not found"}), 404
    product, branch_product = record

    before = _stock_snapshot(product, branch_product)
    if before["stock_quantity"] == float(new_quantity):
        return jsonify({"error": "New quantity is the same as current stock"}), 400

    branch_product.stock_quantity = new_quantity
    product.stock_quantity = new_quantity
    product.updated_at = datetime.utcnow()
    after = _stock_snapshot(
        product,
        branch_product,
        reason=reason,
        previous_stock=before["stock_quantity"],
        adjustment_delta=float(new_quantity) - before["stock_quantity"],
    )

    _log_inventory_action(user_id, product.id, "adjustment", branch_id, before, after)
    _log_ejournal(user_id, product.id, {
        "type": "adjustment",
        "product_id": product.id,
        "product_name": product.name,
        "reason": reason,
        "before_stock": before["stock_quantity"],
        "after_stock": after["stock_quantity"],
        "adjustment_delta": after["adjustment_delta"],
    }, membership, branch_id)

    db.session.commit()

    return jsonify({
        "message": "Stock adjusted",
        "product_id": product.id,
        "stock_quantity": float(branch_product.stock_quantity),
        "unit": product.unit,
    }), 200


@inventory_bp.route("/history", methods=["GET"])
@jwt_required()
@permission_required("inventory")
def inventory_history():
    user_id = business_account_id()
    product_id = request.args.get("product_id", type=int)
    limit = min(request.args.get("limit", 50, type=int), 100)
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(request.args.get("branch_id"), required=False)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    query = AuditLog.query.filter_by(
        organization_id=membership.organization_id, entity_type="product"
    ).filter(AuditLog.action.in_(INVENTORY_HISTORY_ACTIONS))
    if branch_id is not None:
        query = query.filter(AuditLog.branch_id == branch_id)

    if product_id:
        query = query.filter_by(entity_id=product_id)

    entries = query.order_by(AuditLog.created_at.desc()).limit(limit).all()

    history = []
    for entry in entries:
        before = json.loads(entry.before_state) if entry.before_state else {}
        after = json.loads(entry.after_state) if entry.after_state else {}
        history.append({
            "id": entry.id,
            "action": entry.action,
            "product_id": entry.entity_id,
            "product_name": after.get("product_name") or before.get("product_name"),
            "unit": after.get("unit") or before.get("unit"),
            "before_stock": before.get("stock_quantity"),
            "after_stock": after.get("stock_quantity"),
            "quantity_added": after.get("quantity_added"),
            "adjustment_delta": after.get("adjustment_delta"),
            "reason": after.get("reason"),
            "notes": after.get("notes"),
            "reverted": entry.reverted,
            "created_at": to_business_iso(entry.created_at),
        })

    return jsonify(history), 200
