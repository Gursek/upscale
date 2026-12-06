"""Module access and role-locked actions.

Two layers:

* **Modules** are areas of the app the owner can switch on or off for each
  staff member. A new member starts from their role's preset.
* **Locked actions** are BIR-sensitive operations tied to the role itself and
  never granted by a module toggle, so the audit trail always shows a
  manager or owner behind a void, a Z-reading or a settings change.
"""

import json

ROLES = ("owner", "manager", "cashier", "stock_counter", "auditor")
STAFF_ROLES = ("manager", "cashier", "stock_counter", "auditor")

MODULES = {
    "pos": "Sell, open/close own shift, X-reading",
    "invoices": "Sales history, view and reprint invoices",
    "inventory": "View stock, restock, stock counts and adjustments",
    "products": "Create and edit products and prices",
    "suppliers": "Supplier records",
    "expenses": "Record deliveries and other expenses, attach receipts",
    "payroll": "Employees, pay runs, payslips and vale (sees everyone's pay)",
    "reports": "X/Z history, BIR exports, e-journal, discount books",
    "shifts": "Review and close any cashier's shift",
    "compliance": "Activity log export",
}

# Modules an auditor may hold: read-only areas only.
AUDITOR_MODULES = frozenset({"invoices", "reports", "compliance"})

ROLE_PRESETS = {
    "owner": frozenset(MODULES),
    "manager": frozenset({
        "pos", "invoices", "inventory", "products", "suppliers", "reports", "shifts",
        "expenses",
    }),
    "cashier": frozenset({"pos", "invoices"}),
    "stock_counter": frozenset({"inventory"}),
    "auditor": frozenset({"invoices", "reports", "compliance"}),
}

LOCKED_ACTIONS = {
    "sales.void": frozenset({"owner", "manager"}),
    "sales.return": frozenset({"owner", "manager"}),
    "sales.late": frozenset({"owner", "manager"}),
    "readings.z": frozenset({"owner", "manager"}),
    "terminals.manage": frozenset({"owner", "manager"}),
    "settings.manage": frozenset({"owner"}),
    "staff.manage": frozenset({"owner"}),
}


def allowed_modules_for_role(role):
    if role == "owner":
        return frozenset(MODULES)
    if role == "auditor":
        return AUDITOR_MODULES
    return frozenset(MODULES)


def effective_modules(membership):
    if membership is None:
        return frozenset()
    if membership.role == "owner":
        return ROLE_PRESETS["owner"]
    if membership.module_grants is None:
        granted = ROLE_PRESETS.get(membership.role, frozenset())
    else:
        try:
            granted = frozenset(json.loads(membership.module_grants))
        except (TypeError, ValueError):
            granted = frozenset()
    return granted & allowed_modules_for_role(membership.role)


def effective_permissions(membership):
    """Sorted list of module keys and locked actions for the client."""
    if membership is None:
        return []
    actions = {
        action for action, roles in LOCKED_ACTIONS.items() if membership.role in roles
    }
    return sorted(effective_modules(membership) | actions)


def has_permission(membership, permission):
    if membership is None:
        return False
    if permission in LOCKED_ACTIONS:
        return membership.role in LOCKED_ACTIONS[permission]
    return permission in effective_modules(membership)


def validate_module_grants(role, modules):
    """Return a cleaned, sorted list or raise ValueError."""
    if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
        raise ValueError("modules must be a list of module names")
    unknown = sorted(set(modules) - set(MODULES))
    if unknown:
        raise ValueError(f"Unknown modules: {', '.join(unknown)}")
    disallowed = sorted(set(modules) - allowed_modules_for_role(role))
    if disallowed:
        raise ValueError(
            f"A {role.replace('_', ' ')} cannot be given: {', '.join(disallowed)}"
        )
    return sorted(set(modules))
