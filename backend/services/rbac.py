from functools import wraps

from flask import jsonify

from services.auth_context import current_membership


VALID_ROLES = {"owner", "manager", "cashier", "auditor"}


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
