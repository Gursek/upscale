from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime
import json

from models.db import db
from models.supplier import Supplier
from services.compliance import add_audit_event
from services.business_time import to_business_iso
from services.rbac import permission_required, roles_required
from services.auth_context import current_membership, acting_user, business_account_id
from services.tenant_scope import TenantScopeError, resolve_branch_id

suppliers_bp = Blueprint("suppliers", __name__)


def _supplier_to_dict(s: Supplier) -> dict:
    return {
        "id": s.id,
        "branch_id": s.branch_id,
        "name": s.name,
        "contact_info": s.contact_info,
        "address": s.address,
        "tin": s.tin,
        "payment_terms": s.payment_terms,
        "products_supplied": s.products_supplied,
        "is_archived": s.is_archived,
        "archived_at": to_business_iso(s.archived_at),
        "created_at": to_business_iso(s.created_at),
    }


def _log_action(user_id, entity_id, action, branch_id, before=None, after=None):
    add_audit_event(
        user_id=user_id,
        entity_type="supplier",
        entity_id=entity_id,
        action=action,
        branch_id=branch_id,
        before=before,
        after=after,
    )


FIELD_LIMITS = {
    "name": ("Name", 150),
    "contact_info": ("Contact info", 255),
    "address": ("Address", 255),
    "tin": ("TIN", 20),
    "payment_terms": ("Payment terms", 100),
}


def _length_error(data):
    for field, (label, limit) in FIELD_LIMITS.items():
        value = data.get(field)
        if value is not None and len(str(value)) > limit:
            return f"{label} must be {limit} characters or fewer"
    return None


def _supplier_query(branch_id=None):
    membership = current_membership()
    query = Supplier.query.filter_by(organization_id=membership.organization_id)
    effective_branch_id = resolve_branch_id(branch_id, required=False)
    if effective_branch_id is not None:
        query = query.filter_by(branch_id=effective_branch_id)
    return query


def _spending_by_supplier(organization_id, supplier_ids):
    """Active-expense totals per supplier, in one query."""
    from models.expense import Expense

    if not supplier_ids:
        return {}
    rows = db.session.query(
        Expense.supplier_id,
        db.func.count(Expense.id),
        db.func.coalesce(db.func.sum(Expense.amount), 0),
        db.func.max(Expense.expense_date),
    ).filter(
        Expense.organization_id == organization_id,
        Expense.supplier_id.in_(supplier_ids),
        Expense.status == "active",
    ).group_by(Expense.supplier_id).all()
    return {
        supplier_id: {
            "expense_count": int(count),
            "total_spent": float(total or 0),
            "last_expense_date": last.isoformat() if last else None,
        }
        for supplier_id, count, total, last in rows
    }


@suppliers_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("suppliers", "expenses")
def list_suppliers():
    try:
        query = _supplier_query(request.args.get("branch_id"))
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    suppliers = query.filter_by(is_archived=False).order_by(Supplier.name).all()
    spending = _spending_by_supplier(
        current_membership().organization_id, [s.id for s in suppliers]
    )
    empty = {"expense_count": 0, "total_spent": 0.0, "last_expense_date": None}
    return jsonify([
        {**_supplier_to_dict(s), **spending.get(s.id, empty)} for s in suppliers
    ]), 200


@suppliers_bp.route("/archived", methods=["GET"])
@jwt_required()
@permission_required("suppliers")
def list_archived_suppliers():
    try:
        query = _supplier_query(request.args.get("branch_id"))
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    suppliers = query.filter_by(is_archived=True).order_by(Supplier.archived_at.desc()).all()
    return jsonify([_supplier_to_dict(s) for s in suppliers]), 200


@suppliers_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("suppliers")
def create_supplier():
    user_id = business_account_id()
    data = request.get_json() or {}
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    if not data.get("name"):
        return jsonify({"error": "Supplier name is required"}), 400
    if message := _length_error(data):
        return jsonify({"error": message}), 400

    supplier = Supplier(
        user_id=user_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        name=data["name"],
        contact_info=data.get("contact_info"),
        products_supplied=data.get("products_supplied"),
        address=data.get("address"),
        tin=data.get("tin"),
        payment_terms=data.get("payment_terms"),
    )
    db.session.add(supplier)
    db.session.flush()

    _log_action(user_id, supplier.id, "create", branch_id, after=_supplier_to_dict(supplier))
    db.session.commit()

    return jsonify(_supplier_to_dict(supplier)), 201


@suppliers_bp.route("/<int:supplier_id>", methods=["PUT"])
@jwt_required()
@permission_required("suppliers")
def update_supplier(supplier_id):
    user_id = business_account_id()
    data = request.get_json() or {}
    try:
        supplier = _supplier_query(data.get("branch_id")).filter_by(id=supplier_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not supplier:
        return jsonify({"error": "Supplier not found"}), 404

    if message := _length_error(data):
        return jsonify({"error": message}), 400
    before = _supplier_to_dict(supplier)

    for field in ["name", "contact_info", "products_supplied", "address", "tin", "payment_terms"]:
        if field in data:
            setattr(supplier, field, data[field])

    db.session.flush()
    _log_action(user_id, supplier.id, "update", supplier.branch_id, before=before, after=_supplier_to_dict(supplier))
    db.session.commit()

    return jsonify(_supplier_to_dict(supplier)), 200


@suppliers_bp.route("/<int:supplier_id>/archive", methods=["POST"])
@jwt_required()
@permission_required("suppliers")
def archive_supplier(supplier_id):
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    try:
        supplier = _supplier_query(data.get("branch_id")).filter_by(id=supplier_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not supplier:
        return jsonify({"error": "Supplier not found"}), 404

    before = _supplier_to_dict(supplier)
    supplier.is_archived = True
    supplier.archived_at = datetime.utcnow()

    db.session.flush()
    _log_action(user_id, supplier.id, "archive", supplier.branch_id, before=before, after=_supplier_to_dict(supplier))
    db.session.commit()

    return jsonify({"message": "Supplier archived"}), 200


@suppliers_bp.route("/<int:supplier_id>/restore", methods=["POST"])
@jwt_required()
@permission_required("suppliers")
def restore_supplier(supplier_id):
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    try:
        supplier = _supplier_query(data.get("branch_id")).filter_by(
            id=supplier_id, is_archived=True
        ).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not supplier:
        return jsonify({"error": "Archived supplier not found"}), 404

    before = _supplier_to_dict(supplier)
    supplier.is_archived = False
    supplier.archived_at = None

    db.session.flush()
    _log_action(user_id, supplier.id, "restore", supplier.branch_id, before=before, after=_supplier_to_dict(supplier))
    db.session.commit()

    return jsonify({"message": "Supplier restored"}), 200


@suppliers_bp.route("/<int:supplier_id>", methods=["DELETE"])
@jwt_required()
@permission_required("suppliers")
def delete_supplier(supplier_id):
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    try:
        supplier = _supplier_query(data.get("branch_id")).filter_by(id=supplier_id).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not supplier:
        return jsonify({"error": "Supplier not found"}), 404

    if not supplier.is_archived:
        return jsonify({"error": "Supplier must be archived before permanent deletion"}), 400

    before = _supplier_to_dict(supplier)
    _log_action(user_id, supplier.id, "delete", supplier.branch_id, before=before)

    db.session.delete(supplier)
    db.session.commit()

    return jsonify({"message": "Supplier permanently deleted"}), 200
