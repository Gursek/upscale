"""Branches the signed-in person may record things against.

A membership tied to one branch only ever sees that branch. An org-wide
membership (owner, or a manager without a branch) sees every active branch
of its organization, so the app can offer a branch picker.
"""

from flask import Blueprint, jsonify
from flask_jwt_extended import jwt_required

from models.branch import Branch
from services.tenant_scope import TenantScopeError, tenant_membership

branches_bp = Blueprint("branches", __name__)


def _branch_to_dict(branch):
    return {"id": branch.id, "code": branch.code, "name": branch.name}


@branches_bp.route("/", methods=["GET"])
@jwt_required()
def list_branches():
    try:
        membership = tenant_membership()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    query = Branch.query.filter_by(organization_id=membership.organization_id, status="active")
    if membership.branch_id is not None:
        query = query.filter_by(id=membership.branch_id)
    branches = query.order_by(Branch.name, Branch.id).all()
    return jsonify({
        "branches": [_branch_to_dict(b) for b in branches],
        # The person's own branch, when their login is tied to one.
        "fixed_branch_id": membership.branch_id,
    })
