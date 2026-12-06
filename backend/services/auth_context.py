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


def db_get(model, record_id):
    return db.session.get(model, record_id, populate_existing=True)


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
    organization = db.session.get(Organization, organization_id)
    if organization and organization.account_user_id:
        return db.session.get(User, organization.account_user_id)
    owner_membership = (
        Membership.query
        .filter_by(organization_id=organization_id, role="owner")
        .order_by(Membership.id)
        .first()
    )
    return db.session.get(User, owner_membership.user_id) if owner_membership else None


def business_account_id():
    membership = current_membership()
    account = business_account_for(membership.organization_id)
    return account.id


def acting_user():
    """The person who is signed in (may differ from the business account)."""
    membership = current_membership()
    return db.session.get(User, membership.user_id)
