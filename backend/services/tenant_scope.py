from models.branch import Branch
from services.auth_context import current_membership


class TenantScopeError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def tenant_membership():
    membership = current_membership()
    if not membership:
        raise TenantScopeError("Authentication context is unavailable", 401)
    return membership


def resolve_branch_id(requested_branch_id=None, *, required=False):
    membership = tenant_membership()
    if requested_branch_id not in (None, ""):
        try:
            requested_branch_id = int(requested_branch_id)
        except (TypeError, ValueError) as exc:
            raise TenantScopeError("branch_id must be an integer") from exc

    if membership.branch_id is not None:
        if requested_branch_id not in (None, membership.branch_id):
            raise TenantScopeError("Branch is outside the active membership", 403)
        return membership.branch_id

    if requested_branch_id is not None:
        branch = Branch.query.filter_by(
            id=requested_branch_id,
            organization_id=membership.organization_id,
            status="active",
        ).first()
        if not branch:
            raise TenantScopeError("Branch is unavailable in this organization", 403)
        return branch.id

    if not required:
        return None

    branches = Branch.query.filter_by(
        organization_id=membership.organization_id,
        status="active",
    ).order_by(Branch.id).limit(2).all()
    if not branches:
        raise TenantScopeError("No active branch is available", 409)
    if len(branches) > 1:
        raise TenantScopeError("branch_id is required for a multi-branch organization")
    return branches[0].id


def scope_query(query, model, *, branch_id=None, include_branch=True):
    membership = tenant_membership()
    query = query.filter(model.organization_id == membership.organization_id)
    if include_branch:
        effective_branch_id = resolve_branch_id(branch_id, required=False)
        if effective_branch_id is not None:
            query = query.filter(model.branch_id == effective_branch_id)
    return query
