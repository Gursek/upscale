from functools import wraps

from flask import jsonify

from services.auth_context import current_membership
from services.permissions import ROLES, has_permission


VALID_ROLES = set(ROLES)


def current_user_role() -> str | None:
    membership = current_membership()
    if not membership:
        return None
    return membership.role


def roles_required(*allowed_roles: str):
    allowed = set(allowed_roles)

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            role = current_user_role()
            if role not in allowed:
                return jsonify({"error": "Insufficient permissions"}), 403
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def permission_required(*permissions: str):
    """Allow the request if the member holds ANY of the given permissions.

    A permission is a module key (see services.permissions.MODULES) or a
    role-locked action such as ``sales.void``.
    """

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            membership = current_membership()
            if not any(has_permission(membership, p) for p in permissions):
                return jsonify({"error": "Insufficient permissions"}), 403
            return fn(*args, **kwargs)

        return wrapper

    return decorator
