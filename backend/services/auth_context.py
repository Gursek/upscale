from flask import has_request_context, request
from flask_jwt_extended import get_current_user

from models.branch import Branch
from models.db import db
from models.membership import Membership
from models.organization import Organization
from models.user import User


def active_memberships_for_user(user):
    if not user:
        return []
    user = db_get(User, user.id)
    if not user or user.status != "active":
        return []

    memberships = (
        Membership.query
        .filter_by(user_id=user.id)
        .order_by(Membership.organization_id, Membership.branch_id, Membership.id)
        .populate_existing()
        .all()
    )
    for membership in memberships:
        _mark_fresh(membership)
    return [membership for membership in memberships if membership_is_active(membership)]


def membership_is_active(membership):
    if not membership:
        return False
    membership = db_get(Membership, membership.id)
    if not membership or membership.status != "active":
        return False
    user = db_get(User, membership.user_id)
    if not user or user.status != "active":
        return False
    organization = db_get(Organization, membership.organization_id)
    if not organization or organization.status != "active":
        return False
    if membership.branch_id is not None:
        branch = db_get(Branch, membership.branch_id)
        if (
            not branch
            or branch.status != "active"
            or branch.organization_id != membership.organization_id
        ):
            return False
    return True


def _fresh_rows():
    """Rows already re-read from the database during this request.

    The session's identity map holds rows only weakly, so the rows are kept
    here too; otherwise a row a caller did not keep would be dropped and read
    again on the next lookup.
    """
    if not has_request_context():
        return None
    rows = getattr(request, "_auth_fresh_rows", None)
    if rows is None:
        rows = {}
        request._auth_fresh_rows = rows
    return rows


def _mark_fresh(record):
    rows = _fresh_rows()
    if rows is not None and record is not None:
        rows[(type(record), record.id)] = record


def db_get(model, record_id):
    """Load a row, re-reading it from the database once per request.

    Account and access checks must see the database's current state, not a
    copy cached in the session. The first lookup of a row in a request goes
    to the database; later lookups in the same request reuse that fresh row
    instead of querying again.
    """
    rows = _fresh_rows()
    if rows is not None and (model, record_id) in rows:
        return rows[(model, record_id)]
    record = db.session.get(model, record_id, populate_existing=True)
    _mark_fresh(record)
    return record


def membership_claims(membership):
    return {
        "membership_id": membership.id,
        "organization_id": membership.organization_id,
        "branch_id": membership.branch_id,
    }


def membership_context(membership):
    organization = db_get(Organization, membership.organization_id)
    branch = db_get(Branch, membership.branch_id) if membership.branch_id else None
    return {
        "membership_id": membership.id,
        "organization_id": membership.organization_id,
        "organization_name": organization.display_name,
        "branch_id": membership.branch_id,
        "branch_name": branch.name if branch else None,
        "role": membership.role,
    }


def load_membership_from_jwt(jwt_payload):
    try:
        user_id = int(jwt_payload.get("sub"))
        membership_id = int(jwt_payload.get("membership_id"))
        organization_id = int(jwt_payload.get("organization_id"))
    except (TypeError, ValueError):
        return None

    claimed_branch_id = jwt_payload.get("branch_id")
    if claimed_branch_id is not None:
        try:
            claimed_branch_id = int(claimed_branch_id)
        except (TypeError, ValueError):
            return None

    membership = Membership.query.filter_by(
        id=membership_id,
        user_id=user_id,
        organization_id=organization_id,
    ).populate_existing().first()
    _mark_fresh(membership)
    if not membership_is_active(membership):
        return None

    # Claims identify the requested context but never establish it. The current
    # database membership remains authoritative on every authenticated request.
    if membership.branch_id != claimed_branch_id:
        return None
    return membership


def current_membership():
    return get_current_user()


def business_account_for(organization_id):
    """Return the User row holding the organization's business profile.

    Business settings (seller identity, BIR registration fields, invoice and
    reset counters, business-day cutoff) still live on this legacy account
    row. Every member of the organization acts on behalf of it, so a cashier
    with their own login uses the shop's invoice series, not a new one.
    """
    cache = None
    if has_request_context():
        cache = getattr(request, "_business_accounts", None)
        if cache is None:
            cache = request._business_accounts = {}
        if organization_id in cache:
            return cache[organization_id]

    organization = _session_get(Organization, organization_id)
    if organization and organization.account_user_id:
        account = _session_get(User, organization.account_user_id)
    else:
        owner_membership = (
            Membership.query
            .filter_by(organization_id=organization_id, role="owner")
            .order_by(Membership.id)
            .first()
        )
        account = _session_get(User, owner_membership.user_id) if owner_membership else None
    if cache is not None:
        cache[organization_id] = account
    return account


def _session_get(model, record_id):
    """Like db.session.get, reusing a row this request already loaded.

    The session drops rows nobody holds, so a lookup repeated in a loop
    (a branch name per shift, say) would query each time. Rows are kept for
    the rest of the request instead.
    """
    rows = _fresh_rows()
    if rows is None:
        return db.session.get(model, record_id)
    kept = getattr(request, "_auth_kept_rows", None)
    if kept is None:
        kept = request._auth_kept_rows = {}
    key = (model, record_id)
    if key in rows:
        return rows[key]
    if key not in kept:
        kept[key] = db.session.get(model, record_id)
    return kept[key]


request_get = _session_get


def business_account_id():
    membership = current_membership()
    account = business_account_for(membership.organization_id)
    return account.id


def acting_user():
    """The person who is signed in (may differ from the business account)."""
    membership = current_membership()
    return _session_get(User, membership.user_id)
