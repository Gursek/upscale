"""Owner-managed staff accounts, roles and module access."""

import json
import re
from datetime import datetime

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from werkzeug.security import generate_password_hash

from models.branch import Branch
from models.db import db
from models.membership import Membership
from models.organization import Organization
from models.user import User
from services.auth_context import acting_user, business_account_id, current_membership
from services.compliance import add_audit_event
from services.permissions import (
    MODULES,
    ROLE_PRESETS,
    STAFF_ROLES,
    allowed_modules_for_role,
    effective_modules,
    validate_module_grants,
)
from services.rbac import permission_required

staff_bp = Blueprint("staff", __name__)

USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")
PIN_PATTERN = re.compile(r"^\d{4,6}$")


def _password_errors(password):
    from routes.auth import _password_errors as auth_password_errors

    return auth_password_errors(password)


def _staff_to_dict(membership):
    user = db.session.get(User, membership.user_id)
    branch = db.session.get(Branch, membership.branch_id) if membership.branch_id else None
    return {
        "membership_id": membership.id,
        "user_id": user.id,
        "display_name": user.actor_label,
        "username": user.username,
        "email": user.email,
        "role": membership.role,
        "status": membership.status,
        "branch_id": membership.branch_id,
        "branch_name": branch.name if branch else None,
        "modules": sorted(effective_modules(membership)),
        "uses_role_preset": membership.module_grants is None,
        "has_pin": bool(membership.pin_hash),
        "must_change_password": bool(user.must_change_password),
    }


def _org_membership_or_404(membership_id):
    owner_membership = current_membership()
    membership = Membership.query.filter_by(
        id=membership_id, organization_id=owner_membership.organization_id
    ).first()
    return membership


def _resolve_branch(organization_id, branch_id):
    if branch_id in (None, ""):
        return None
    try:
        branch_id = int(branch_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("branch_id must be an integer") from exc
    branch = Branch.query.filter_by(
        id=branch_id, organization_id=organization_id, status="active"
    ).first()
    if not branch:
        raise ValueError("Branch not found")
    return branch.id


def _audit(membership, action, before=None, after=None):
    add_audit_event(
        user_id=business_account_id(),
        entity_type="staff",
        entity_id=membership.id,
        action=action,
        actor=acting_user().actor_label,
        before=before,
        after=after,
    )


@staff_bp.route("/options", methods=["GET"])
@jwt_required()
@permission_required("staff.manage")
def staff_options():
    return jsonify({
        "roles": [
            {
                "role": role,
                "preset": sorted(ROLE_PRESETS[role]),
                "allowed_modules": sorted(allowed_modules_for_role(role)),
            }
            for role in STAFF_ROLES
        ],
        "modules": [{"key": key, "description": text} for key, text in MODULES.items()],
    }), 200


@staff_bp.route("/", methods=["GET"])
@jwt_required()
@permission_required("staff.manage")
def list_staff():
    membership = current_membership()
    members = (
        Membership.query
        .filter_by(organization_id=membership.organization_id)
        .filter(Membership.status != "revoked")
        .order_by(Membership.id)
        .all()
    )
    return jsonify([_staff_to_dict(item) for item in members]), 200


@staff_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("staff.manage")
def create_staff():
    owner_membership = current_membership()
    data = request.get_json() or {}

    display_name = (data.get("display_name") or "").strip()
    username = (data.get("username") or "").strip().lower()
    role = data.get("role")
    password = data.get("temporary_password") or ""
    pin = data.get("pin")

    if not display_name:
        return jsonify({"error": "Name is required"}), 400
    if not USERNAME_PATTERN.match(username):
        return jsonify({
            "error": "Username must be 3-50 characters: lowercase letters, numbers, . _ -"
        }), 400
    if role not in STAFF_ROLES:
        return jsonify({"error": f"role must be one of {', '.join(STAFF_ROLES)}"}), 400
    errors = _password_errors(password)
    if errors:
        return jsonify({"error": f"Temporary password must include {', '.join(errors)}"}), 400
    if pin not in (None, "") and not PIN_PATTERN.match(str(pin)):
        return jsonify({"error": "PIN must be 4-6 digits"}), 400
    if User.query.filter(
        (db.func.lower(User.username) == username) | (db.func.lower(User.email) == username)
    ).first():
        return jsonify({"error": "That username is taken"}), 409

    try:
        modules = data.get("modules")
        module_grants = (
            None if modules is None else json.dumps(validate_module_grants(role, modules))
        )
        branch_id = _resolve_branch(owner_membership.organization_id, data.get("branch_id"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    organization = db.session.get(Organization, owner_membership.organization_id)
    user = User(
        username=username,
        display_name=display_name,
        password_hash=generate_password_hash(password),
        must_change_password=True,
        role=role,
        business_name=organization.display_name,
    )
    db.session.add(user)
    db.session.flush()
    membership = Membership(
        organization_id=owner_membership.organization_id,
        user_id=user.id,
        branch_id=branch_id,
        role=role,
        status="active",
        invited_by_user_id=owner_membership.user_id,
        module_grants=module_grants,
        pin_hash=generate_password_hash(str(pin)) if pin else None,
    )
    db.session.add(membership)
    db.session.flush()
    _audit(membership, "create", after=_staff_to_dict(membership))
    db.session.commit()
    return jsonify(_staff_to_dict(membership)), 201


@staff_bp.route("/<int:membership_id>", methods=["PATCH"])
@jwt_required()
@permission_required("staff.manage")
def update_staff(membership_id):
    membership = _org_membership_or_404(membership_id)
    if not membership or membership.status == "revoked":
        return jsonify({"error": "Staff member not found"}), 404
    if membership.role == "owner":
        return jsonify({"error": "The owner's access cannot be changed here"}), 400

    data = request.get_json() or {}
    before = _staff_to_dict(membership)
    user = db.session.get(User, membership.user_id)

    if "display_name" in data:
        name = (data.get("display_name") or "").strip()
        if not name:
            return jsonify({"error": "Name is required"}), 400
        user.display_name = name

    role = data.get("role", membership.role)
    if role not in STAFF_ROLES:
        return jsonify({"error": f"role must be one of {', '.join(STAFF_ROLES)}"}), 400

    try:
        if "modules" in data:
            modules = data["modules"]
            membership.module_grants = (
                None if modules is None else json.dumps(validate_module_grants(role, modules))
            )
        elif role != membership.role:
            # Changing role without choosing modules resets to the new preset.
            membership.module_grants = None
        if "branch_id" in data:
            membership.branch_id = _resolve_branch(
                membership.organization_id, data.get("branch_id")
            )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    membership.role = role

    if "status" in data:
        if data["status"] not in ("active", "suspended"):
            return jsonify({"error": "status must be active or suspended"}), 400
        membership.status = data["status"]
        if data["status"] == "suspended":
            user.tokens_revoked_before = datetime.utcnow()

    _audit(membership, "update", before=before, after=_staff_to_dict(membership))
    db.session.commit()
    return jsonify(_staff_to_dict(membership)), 200


@staff_bp.route("/<int:membership_id>/reset-password", methods=["POST"])
@jwt_required()
@permission_required("staff.manage")
def reset_staff_password(membership_id):
    membership = _org_membership_or_404(membership_id)
    if not membership or membership.status == "revoked":
        return jsonify({"error": "Staff member not found"}), 404
    if membership.role == "owner":
        return jsonify({"error": "Use Settings to change the owner's password"}), 400

    password = (request.get_json() or {}).get("temporary_password") or ""
    errors = _password_errors(password)
    if errors:
        return jsonify({"error": f"Temporary password must include {', '.join(errors)}"}), 400

    user = db.session.get(User, membership.user_id)
    user.password_hash = generate_password_hash(password)
    user.must_change_password = True
    user.tokens_revoked_before = datetime.utcnow()
    _audit(membership, "reset_password", after={"must_change_password": True})
    db.session.commit()
    return jsonify(_staff_to_dict(membership)), 200


@staff_bp.route("/<int:membership_id>/pin", methods=["PUT", "DELETE"])
@jwt_required()
@permission_required("staff.manage")
def set_staff_pin(membership_id):
    membership = _org_membership_or_404(membership_id)
    if not membership or membership.status == "revoked":
        return jsonify({"error": "Staff member not found"}), 404

    if request.method == "DELETE":
        membership.pin_hash = None
    else:
        pin = str((request.get_json() or {}).get("pin") or "")
        if not PIN_PATTERN.match(pin):
            return jsonify({"error": "PIN must be 4-6 digits"}), 400
        membership.pin_hash = generate_password_hash(pin)
    membership.pin_failed_attempts = 0
    membership.pin_locked_until = None
    _audit(
        membership,
        "remove_pin" if request.method == "DELETE" else "set_pin",
        after={"has_pin": bool(membership.pin_hash)},
    )
    db.session.commit()
    return jsonify(_staff_to_dict(membership)), 200
