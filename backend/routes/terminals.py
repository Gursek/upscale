from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from sqlalchemy.exc import IntegrityError

from models.cashier_shift import CashierShift
from models.db import db
from models.machine_registration import MachineRegistration
from models.terminal import Terminal
from services.auth_context import acting_user, business_account_id
from services.compliance import add_audit_event
from services.rbac import permission_required, roles_required
from services.tenant_scope import TenantScopeError, resolve_branch_id, tenant_membership


terminals_bp = Blueprint("terminals", __name__)
TERMINAL_STATUSES = {"active", "inactive", "retired"}


def _terminal_to_dict(terminal):
    return {
        "id": terminal.id,
        "public_id": terminal.public_id,
        "organization_id": terminal.organization_id,
        "branch_id": terminal.branch_id,
        "code": terminal.code,
        "name": terminal.name,
        "installation_identifier": terminal.installation_identifier,
        "status": terminal.status,
        "last_seen_at": (
            terminal.last_seen_at.isoformat() if terminal.last_seen_at else None
        ),
        "created_at": terminal.created_at.isoformat() if terminal.created_at else None,
        "updated_at": terminal.updated_at.isoformat() if terminal.updated_at else None,
    }


def _terminal_query(branch_id=None):
    membership = tenant_membership()
    query = Terminal.query.filter_by(organization_id=membership.organization_id)
    effective_branch_id = resolve_branch_id(branch_id, required=False)
    if effective_branch_id is not None:
        query = query.filter_by(branch_id=effective_branch_id)
    return query


def _integrity_error_response():
    db.session.rollback()
    return jsonify({
        "error": "Terminal code or installation identifier already exists"
    }), 409


@terminals_bp.route("/", methods=["GET"])
@jwt_required()
@roles_required("owner", "manager", "cashier", "stock_counter", "auditor")
def list_terminals():
    try:
        query = _terminal_query(request.args.get("branch_id"))
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    status = request.args.get("status")
    if status:
        if status not in TERMINAL_STATUSES:
            return jsonify({"error": "Invalid terminal status"}), 400
        query = query.filter_by(status=status)
    terminals = query.order_by(Terminal.branch_id, Terminal.code).all()
    return jsonify([_terminal_to_dict(terminal) for terminal in terminals]), 200


@terminals_bp.route("/<int:terminal_id>", methods=["GET"])
@jwt_required()
@roles_required("owner", "manager", "cashier", "stock_counter", "auditor")
def get_terminal(terminal_id):
    try:
        terminal = _terminal_query(request.args.get("branch_id")).filter_by(
            id=terminal_id
        ).first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not terminal:
        return jsonify({"error": "Terminal not found"}), 404
    return jsonify(_terminal_to_dict(terminal)), 200


@terminals_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("terminals.manage")
def create_terminal():
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    membership = tenant_membership()
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    code = str(data.get("code") or "").strip()
    name = str(data.get("name") or "").strip()
    status = str(data.get("status") or "active").strip().lower()
    if not code or not name:
        return jsonify({"error": "code and name are required"}), 400
    if status not in TERMINAL_STATUSES:
        return jsonify({"error": "Invalid terminal status"}), 400

    terminal = Terminal(
        organization_id=membership.organization_id,
        branch_id=branch_id,
        code=code,
        name=name,
        installation_identifier=(
            str(data["installation_identifier"]).strip()
            if data.get("installation_identifier")
            else None
        ),
        status=status,
    )
    db.session.add(terminal)
    try:
        db.session.flush()
        add_audit_event(
            user_id=user_id,
            entity_type="terminal",
            entity_id=terminal.id,
            action="create",
            branch_id=branch_id,
            after=_terminal_to_dict(terminal),
        )
        db.session.commit()
    except IntegrityError:
        return _integrity_error_response()
    return jsonify(_terminal_to_dict(terminal)), 201


@terminals_bp.route("/<int:terminal_id>", methods=["PUT"])
@jwt_required()
@permission_required("terminals.manage")
def update_terminal(terminal_id):
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    try:
        terminal = _terminal_query(data.get("branch_id")).filter_by(
            id=terminal_id
        ).with_for_update().first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not terminal:
        return jsonify({"error": "Terminal not found"}), 404

    before = _terminal_to_dict(terminal)
    if "code" in data:
        terminal.code = str(data["code"] or "").strip()
    if "name" in data:
        terminal.name = str(data["name"] or "").strip()
    if not terminal.code or not terminal.name:
        return jsonify({"error": "code and name cannot be empty"}), 400
    if "installation_identifier" in data:
        terminal.installation_identifier = (
            str(data["installation_identifier"]).strip()
            if data["installation_identifier"]
            else None
        )
    if "status" in data:
        status = str(data["status"]).strip().lower()
        if status not in TERMINAL_STATUSES:
            return jsonify({"error": "Invalid terminal status"}), 400
        if status != "active" and CashierShift.query.filter_by(
            terminal_id=terminal.id, status="open"
        ).first():
            return jsonify({"error": "Close the open shift before deactivating this terminal"}), 409
        terminal.status = status

    try:
        db.session.flush()
        add_audit_event(
            user_id=user_id,
            entity_type="terminal",
            entity_id=terminal.id,
            action="update",
            branch_id=terminal.branch_id,
            before=before,
            after=_terminal_to_dict(terminal),
        )
        db.session.commit()
    except IntegrityError:
        return _integrity_error_response()
    return jsonify(_terminal_to_dict(terminal)), 200


@terminals_bp.route("/<int:terminal_id>", methods=["DELETE"])
@jwt_required()
@permission_required("terminals.manage")
def delete_terminal(terminal_id):
    user_id = business_account_id()
    data = request.get_json(silent=True) or {}
    try:
        terminal = _terminal_query(data.get("branch_id")).filter_by(
            id=terminal_id
        ).with_for_update().first()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    if not terminal:
        return jsonify({"error": "Terminal not found"}), 404
    if CashierShift.query.filter_by(terminal_id=terminal.id).first() or (
        MachineRegistration.query.filter_by(terminal_id=terminal.id).first()
    ):
        return jsonify({
            "error": "Terminal has registration or shift history; retire it instead"
        }), 409

    before = _terminal_to_dict(terminal)
    add_audit_event(
        user_id=user_id,
        entity_type="terminal",
        entity_id=terminal.id,
        action="delete",
        branch_id=terminal.branch_id,
        before=before,
    )
    db.session.delete(terminal)
    db.session.commit()
    return jsonify({"message": "Terminal deleted"}), 200
