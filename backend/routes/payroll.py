"""Payroll: employees, pay columns, vale (cash advances) and semi-monthly pay runs.

* Employees are paid a daily rate. The owner types days worked and overtime
  on each pay run; there is no time clock.
* Columns (earnings and deductions such as SSS, PhilHealth, Pag-IBIG,
  withholding tax) are added, edited and removed by the owner. Draft pay runs
  follow the current columns; finalizing locks the amounts and keeps a
  snapshot of the columns used.
* Vale and salaries can be paid from an open cash drawer. That cash is taken
  off the shift's expected cash, capped at what the drawer should hold.
  Sales, invoices and X/Z readings are never touched.
"""

import calendar
import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from models.cashier_shift import CashierShift
from models.db import db
from models.membership import Membership
from models.payroll import (
    COMPONENT_BASES,
    COMPONENT_KINDS,
    COMPONENT_METHODS,
    COMPONENT_PERIODS,
    COMPONENT_SCHEDULES,
    PAYMENT_METHODS,
    PAYMENT_SOURCES,
    CashAdvance,
    Employee,
    PayrollComponent,
    PayRun,
    PayRunLine,
)
from models.user import User
from services.auth_context import acting_user, business_account_id, current_membership
from services.business_time import business_today, to_business_iso
from services.compliance import add_audit_event
from services.payroll import (
    COMPONENT_TEMPLATES,
    ComponentSpec,
    LineInput,
    PriorCutoff,
    compute_line,
    money,
)
from services.rbac import permission_required
from services.tenant_scope import TenantScopeError, resolve_branch_id

payroll_bp = Blueprint("payroll", __name__)
ZERO = Decimal("0")


class PayrollError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _error(exc):
    status = getattr(exc, "status", None) or getattr(exc, "status_code", 400)
    return jsonify({"error": str(exc)}), status


def _f(value):
    return float(value) if value is not None else None


def _number(value, field, *, required=True, allow_zero=True, places="0.01"):
    if value in (None, ""):
        if required:
            raise PayrollError(f"{field} is required")
        return None
    try:
        number = Decimal(str(value)).quantize(Decimal(places))
    except (InvalidOperation, ValueError):
        raise PayrollError(f"{field} must be a number")
    if number < 0 or (number == 0 and not allow_zero):
        raise PayrollError(f"{field} must be {'zero or more' if allow_zero else 'greater than zero'}")
    return number


def _text(value, field, limit):
    text = str(value or "").strip()
    if len(text) > limit:
        raise PayrollError(f"{field} must be {limit} characters or fewer")
    return text or None


def _date(value, field, *, required=True):
    if value in (None, ""):
        if required:
            raise PayrollError(f"{field} is required")
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise PayrollError(f"{field} must use YYYY-MM-DD")


def _org_id():
    return current_membership().organization_id


def _branch_filter(query, model):
    branch_id = resolve_branch_id(request.args.get("branch_id"), required=False)
    if branch_id is not None:
        query = query.filter(model.branch_id == branch_id)
    return query


def _audit(entity_type, entity_id, action, branch_id=None, before=None, after=None):
    add_audit_event(
        user_id=business_account_id(),
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        branch_id=branch_id,
        before=before,
        after=after,
    )


# --------------------------------------------------------------------------
# Drawer
# --------------------------------------------------------------------------

def _drawer_shift(data, branch_id, amount):
    """Validate and lock the open shift whose drawer pays ``amount``."""
    from routes.cashier_shifts import expected_drawer_cash

    shift_id = data.get("cashier_shift_id")
    if not shift_id:
        raise PayrollError("Choose the open cashier shift whose drawer paid this")
    try:
        shift_id = int(shift_id)
    except (TypeError, ValueError):
        raise PayrollError("cashier_shift_id must be an integer")
    shift = CashierShift.query.filter_by(
        id=shift_id, organization_id=_org_id(), branch_id=branch_id,
    ).with_for_update().first()
    if not shift:
        raise PayrollError("Cashier shift not found in this branch", 404)
    if shift.status != "open":
        raise PayrollError("That shift is closed. Pay from a separate fund instead.", 409)
    available = expected_drawer_cash(shift)
    if amount > available:
        raise PayrollError(
            f"The drawer should only have PHP {available:,.2f}. Pay the rest from a separate fund.",
            409,
        )
    return shift


def _payment(data, branch_id, amount):
    paid_from = data.get("paid_from")
    if paid_from not in PAYMENT_SOURCES:
        raise PayrollError("paid_from must be 'drawer' or 'separate'")
    method = data.get("payment_method") or "cash"
    if method not in PAYMENT_METHODS:
        raise PayrollError(f"payment_method must be one of {', '.join(PAYMENT_METHODS)}")
    if paid_from == "drawer":
        if method != "cash":
            raise PayrollError("Drawer payments must be cash")
        return paid_from, "cash", _drawer_shift(data, branch_id, amount)
    return paid_from, method, None


def _shift_is_closed(shift_id):
    shift = db.session.get(CashierShift, shift_id) if shift_id else None
    return bool(shift and shift.status != "open")


# --------------------------------------------------------------------------
# Vale balances
# --------------------------------------------------------------------------

def _outstanding_advances(organization_id, employee_ids=None):
    """Active vale minus what finalized pay runs already deducted."""
    given = db.session.query(
        CashAdvance.employee_id, db.func.coalesce(db.func.sum(CashAdvance.amount), 0)
    ).filter(
        CashAdvance.organization_id == organization_id, CashAdvance.status == "active",
    )
    repaid = db.session.query(
        PayRunLine.employee_id, db.func.coalesce(db.func.sum(PayRunLine.advance_deduction), 0)
    ).join(PayRun, PayRun.id == PayRunLine.pay_run_id).filter(
        PayRunLine.organization_id == organization_id, PayRun.status == "finalized",
    )
    if employee_ids is not None:
        given = given.filter(CashAdvance.employee_id.in_(employee_ids))
        repaid = repaid.filter(PayRunLine.employee_id.in_(employee_ids))
    balances = {}
    for employee_id, total in given.group_by(CashAdvance.employee_id):
        balances[employee_id] = Decimal(str(total))
    for employee_id, total in repaid.group_by(PayRunLine.employee_id):
        balances[employee_id] = balances.get(employee_id, ZERO) - Decimal(str(total))
    return {k: money(v) for k, v in balances.items()}


# --------------------------------------------------------------------------
# Employees
# --------------------------------------------------------------------------

def _employee_to_dict(employee, outstanding=None):
    return {
        "id": employee.id,
        "branch_id": employee.branch_id,
        "membership_id": employee.membership_id,
        "full_name": employee.full_name,
        "position": employee.position,
        "daily_rate": _f(employee.daily_rate),
        "hours_per_day": _f(employee.hours_per_day),
        "start_date": employee.start_date.isoformat() if employee.start_date else None,
        "tin": employee.tin,
        "sss_number": employee.sss_number,
        "philhealth_number": employee.philhealth_number,
        "pagibig_number": employee.pagibig_number,
        "excluded_components": sorted(employee.excluded_component_ids),
        "status": employee.status,
        "outstanding_advance": _f(outstanding) if outstanding is not None else 0.0,
    }


def _employee_query():
    return Employee.query.filter_by(organization_id=_org_id())


def _apply_employee_fields(employee, data, *, creating):
    org_id = _org_id()
    if creating or "full_name" in data:
        name = _text(data.get("full_name"), "Name", 150)
        if not name:
            raise PayrollError("Name is required")
        employee.full_name = name
    if creating or "daily_rate" in data:
        employee.daily_rate = _number(data.get("daily_rate"), "Daily rate")
    if "hours_per_day" in data or creating:
        hours = _number(data.get("hours_per_day") or 8, "Hours per day", allow_zero=False)
        if hours > 24:
            raise PayrollError("Hours per day must be 24 or fewer")
        employee.hours_per_day = hours
    for field, label, limit in (
        ("position", "Position", 100),
        ("tin", "TIN", 20),
        ("sss_number", "SSS number", 20),
        ("philhealth_number", "PhilHealth number", 20),
        ("pagibig_number", "Pag-IBIG number", 20),
    ):
        if field in data:
            setattr(employee, field, _text(data.get(field), label, limit))
    if "start_date" in data:
        employee.start_date = _date(data.get("start_date"), "Start date", required=False)
    if "status" in data:
        if data["status"] not in ("active", "inactive"):
            raise PayrollError("status must be 'active' or 'inactive'")
        employee.status = data["status"]
    if "membership_id" in data:
        membership_id = data.get("membership_id")
        if membership_id in (None, ""):
            employee.membership_id = None
        else:
            membership = Membership.query.filter_by(
                id=int(membership_id), organization_id=org_id,
            ).first()
            if not membership:
                raise PayrollError("Staff account not found", 404)
            employee.membership_id = membership.id
    if "excluded_components" in data:
        ids = data.get("excluded_components") or []
        if not isinstance(ids, list):
            raise PayrollError("excluded_components must be a list")
        valid = {
            c.id for c in PayrollComponent.query.filter(
                PayrollComponent.organization_id == org_id,
                PayrollComponent.id.in_([int(i) for i in ids] or [0]),
            )
        }
        employee.excluded_components = json.dumps(sorted(valid))


@payroll_bp.route("/employees", methods=["GET"])
@jwt_required()
@permission_required("payroll")
def list_employees():
    try:
        query = _branch_filter(_employee_query(), Employee)
    except TenantScopeError as exc:
        return _error(exc)
    if request.args.get("status"):
        query = query.filter(Employee.status == request.args["status"])
    employees = query.order_by(Employee.status, Employee.full_name).all()
    balances = _outstanding_advances(_org_id(), [e.id for e in employees] or [0])
    return jsonify([_employee_to_dict(e, balances.get(e.id, ZERO)) for e in employees])


@payroll_bp.route("/employees", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def create_employee():
    data = request.get_json(silent=True) or {}
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
        employee = Employee(
            organization_id=_org_id(), branch_id=branch_id, user_id=business_account_id(),
            status="active",
        )
        _apply_employee_fields(employee, data, creating=True)
    except (PayrollError, TenantScopeError) as exc:
        return _error(exc)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid employee details"}), 400
    db.session.add(employee)
    db.session.flush()
    _audit("employee", employee.id, "create", branch_id, after=_employee_to_dict(employee))
    db.session.commit()
    return jsonify(_employee_to_dict(employee)), 201


@payroll_bp.route("/employees/<int:employee_id>", methods=["PATCH"])
@jwt_required()
@permission_required("payroll")
def update_employee(employee_id):
    employee = _employee_query().filter_by(id=employee_id).first()
    if not employee:
        return jsonify({"error": "Employee not found"}), 404
    data = request.get_json(silent=True) or {}
    before = _employee_to_dict(employee)
    try:
        _apply_employee_fields(employee, data, creating=False)
    except PayrollError as exc:
        return _error(exc)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid employee details"}), 400
    db.session.flush()
    _audit("employee", employee.id, "update", employee.branch_id,
           before=before, after=_employee_to_dict(employee))
    _recalculate_drafts()
    db.session.commit()
    balance = _outstanding_advances(_org_id(), [employee.id]).get(employee.id, ZERO)
    return jsonify(_employee_to_dict(employee, balance))


# --------------------------------------------------------------------------
# Columns
# --------------------------------------------------------------------------

def _component_to_dict(c):
    return {
        "id": c.id,
        "name": c.name,
        "kind": c.kind,
        "method": c.method,
        "base": c.base,
        "basis_period": c.basis_period,
        "schedule": c.schedule,
        "rate": _f(c.rate),
        "amount": _f(c.amount),
        "min_base": _f(c.min_base),
        "max_base": _f(c.max_base),
        "round_base_to": _f(c.round_base_to),
        "brackets": c.bracket_rows,
        "pre_tax": bool(c.pre_tax),
        "sort_order": c.sort_order,
        "is_active": bool(c.is_active),
    }


def _apply_component_fields(c, data, *, creating):
    def choice(field, options, default):
        if field in data or creating:
            value = data.get(field, default)
            if value not in options:
                raise PayrollError(f"{field} must be one of {', '.join(options)}")
            setattr(c, field, value)

    if creating or "name" in data:
        name = _text(data.get("name"), "Name", 80)
        if not name:
            raise PayrollError("Column name is required")
        c.name = name
    choice("kind", COMPONENT_KINDS, "deduction")
    choice("method", COMPONENT_METHODS, "fixed")
    choice("base", COMPONENT_BASES, "gross")
    choice("basis_period", COMPONENT_PERIODS, "run")
    choice("schedule", COMPONENT_SCHEDULES, "every_run")
    for field, label, places in (
        ("rate", "Rate", "0.0001"),
        ("amount", "Amount", "0.01"),
        ("min_base", "Minimum base", "0.01"),
        ("max_base", "Maximum base", "0.01"),
        ("round_base_to", "Round base to", "0.01"),
    ):
        if field in data:
            setattr(c, field, _number(data.get(field), label, required=False, places=places))
    if "pre_tax" in data:
        c.pre_tax = bool(data["pre_tax"])
    if "sort_order" in data:
        c.sort_order = int(data["sort_order"] or 0)
    if "brackets" in data:
        rows = data.get("brackets") or []
        if not isinstance(rows, list):
            raise PayrollError("brackets must be a list")
        cleaned = []
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                raise PayrollError(f"Bracket {index} is invalid")
            cleaned.append({
                "over": float(_number(row.get("over"), f"Bracket {index}: over")),
                "fixed": float(_number(row.get("fixed") or 0, f"Bracket {index}: fixed amount")),
                "rate": float(_number(row.get("rate") or 0, f"Bracket {index}: rate", places="0.0001")),
            })
        c.brackets = json.dumps(sorted(cleaned, key=lambda r: r["over"]))

    if c.min_base is not None and c.max_base is not None and c.min_base > c.max_base:
        raise PayrollError("Minimum base can't be more than maximum base")
    if c.method == "fixed" and c.amount is None:
        raise PayrollError("A fixed column needs an amount")
    if c.method == "percent" and c.rate is None:
        raise PayrollError("A percent column needs a rate")
    if c.method == "bracket" and not c.bracket_rows:
        raise PayrollError("A bracket column needs at least one bracket")


@payroll_bp.route("/components", methods=["GET"])
@jwt_required()
@permission_required("payroll")
def list_components():
    query = PayrollComponent.query.filter_by(organization_id=_org_id())
    if request.args.get("include_removed") != "1":
        query = query.filter_by(is_active=True)
    rows = query.order_by(PayrollComponent.kind.desc(), PayrollComponent.sort_order, PayrollComponent.id)
    return jsonify([_component_to_dict(c) for c in rows])


@payroll_bp.route("/component-templates", methods=["GET"])
@jwt_required()
@permission_required("payroll")
def component_templates():
    return jsonify(COMPONENT_TEMPLATES)


@payroll_bp.route("/components", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def create_component():
    data = request.get_json(silent=True) or {}
    component = PayrollComponent(organization_id=_org_id(), user_id=business_account_id(), is_active=True)
    try:
        _apply_component_fields(component, data, creating=True)
    except PayrollError as exc:
        return _error(exc)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid column settings"}), 400
    if "sort_order" not in data:
        last = db.session.query(db.func.max(PayrollComponent.sort_order)).filter_by(
            organization_id=_org_id()).scalar()
        component.sort_order = (last or 0) + 10
    db.session.add(component)
    db.session.flush()
    _audit("payroll_component", component.id, "create", after=_component_to_dict(component))
    _recalculate_drafts()
    db.session.commit()
    return jsonify(_component_to_dict(component)), 201


@payroll_bp.route("/components/<int:component_id>", methods=["PATCH"])
@jwt_required()
@permission_required("payroll")
def update_component(component_id):
    component = PayrollComponent.query.filter_by(id=component_id, organization_id=_org_id()).first()
    if not component:
        return jsonify({"error": "Column not found"}), 404
    data = request.get_json(silent=True) or {}
    before = _component_to_dict(component)
    try:
        _apply_component_fields(component, data, creating=False)
        if "is_active" in data:
            component.is_active = bool(data["is_active"])
    except PayrollError as exc:
        db.session.rollback()
        return _error(exc)
    except (TypeError, ValueError):
        db.session.rollback()
        return jsonify({"error": "Invalid column settings"}), 400
    db.session.flush()
    _audit("payroll_component", component.id, "update",
           before=before, after=_component_to_dict(component))
    _recalculate_drafts()
    db.session.commit()
    return jsonify(_component_to_dict(component))


@payroll_bp.route("/components/<int:component_id>", methods=["DELETE"])
@jwt_required()
@permission_required("payroll")
def remove_component(component_id):
    """Removes the column from new and draft pay runs. Finalized runs keep it."""
    component = PayrollComponent.query.filter_by(id=component_id, organization_id=_org_id()).first()
    if not component:
        return jsonify({"error": "Column not found"}), 404
    component.is_active = False
    _audit("payroll_component", component.id, "remove", after=_component_to_dict(component))
    _recalculate_drafts()
    db.session.commit()
    return jsonify(_component_to_dict(component))


# --------------------------------------------------------------------------
# Vale
# --------------------------------------------------------------------------

def _advance_to_dict(a):
    return {
        "id": a.id,
        "branch_id": a.branch_id,
        "employee_id": a.employee_id,
        "employee_name": a.employee.full_name if a.employee else None,
        "advance_date": a.advance_date.isoformat(),
        "amount": _f(a.amount),
        "notes": a.notes,
        "paid_from": a.paid_from,
        "payment_method": a.payment_method,
        "cashier_shift_id": a.cashier_shift_id,
        "recorded_by": a.recorded_by,
        "status": a.status,
        "voided_by": a.voided_by,
        "void_reason": a.void_reason,
        "created_at": to_business_iso(a.created_at),
    }


@payroll_bp.route("/advances", methods=["GET"])
@jwt_required()
@permission_required("payroll")
def list_advances():
    try:
        query = _branch_filter(CashAdvance.query.filter_by(organization_id=_org_id()), CashAdvance)
    except TenantScopeError as exc:
        return _error(exc)
    for field in ("employee_id", "status"):
        if request.args.get(field):
            query = query.filter(getattr(CashAdvance, field) == request.args[field])
    rows = query.order_by(CashAdvance.advance_date.desc(), CashAdvance.id.desc()).limit(200).all()
    return jsonify([_advance_to_dict(a) for a in rows])


@payroll_bp.route("/advances", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def create_advance():
    membership = current_membership()
    data = request.get_json(silent=True) or {}
    try:
        employee = _employee_query().filter_by(id=int(data.get("employee_id") or 0)).first()
        if not employee:
            raise PayrollError("Employee not found", 404)
        if employee.status != "active":
            raise PayrollError("This employee is inactive")
        amount = _number(data.get("amount"), "Amount", allow_zero=False)
        account = db.session.get(User, business_account_id())
        advance_date = _date(data.get("advance_date"), "Date", required=False) or business_today(
            account.business_day_cutoff)
        notes = _text(data.get("notes"), "Note", 500)
        paid_from, method, shift = _payment(data, employee.branch_id, amount)
    except PayrollError as exc:
        db.session.rollback()
        return _error(exc)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid vale details"}), 400

    advance = CashAdvance(
        organization_id=membership.organization_id,
        branch_id=employee.branch_id,
        user_id=business_account_id(),
        employee_id=employee.id,
        created_by_membership_id=membership.id,
        recorded_by=acting_user().actor_label,
        advance_date=advance_date,
        amount=amount,
        notes=notes,
        paid_from=paid_from,
        payment_method=method,
        terminal_id=shift.terminal_id if shift else None,
        cashier_shift_id=shift.id if shift else None,
        status="active",
    )
    db.session.add(advance)
    db.session.flush()
    _audit("cash_advance", advance.id, "create", advance.branch_id, after=_advance_to_dict(advance))
    _recalculate_drafts()
    db.session.commit()
    return jsonify(_advance_to_dict(advance)), 201


@payroll_bp.route("/advances/<int:advance_id>/void", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def void_advance(advance_id):
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "A reason is required"}), 400
    advance = CashAdvance.query.filter_by(id=advance_id, organization_id=_org_id()).first()
    if not advance:
        return jsonify({"error": "Vale not found"}), 404
    if advance.status != "active":
        return jsonify({"error": "Vale already voided"}), 409
    if advance.paid_from == "drawer" and _shift_is_closed(advance.cashier_shift_id):
        return jsonify({"error": "This vale came from a drawer whose shift is already closed."}), 409
    balance = _outstanding_advances(_org_id(), [advance.employee_id]).get(advance.employee_id, ZERO)
    if balance - Decimal(str(advance.amount)) < 0:
        return jsonify({
            "error": "Part of this vale was already deducted from a finalized pay run, so it can't be voided."
        }), 409
    before = _advance_to_dict(advance)
    advance.status = "voided"
    advance.voided_at = datetime.now(timezone.utc)
    advance.voided_by = acting_user().actor_label
    advance.void_reason = reason
    _audit("cash_advance", advance.id, "void", advance.branch_id,
           before=before, after=_advance_to_dict(advance))
    _recalculate_drafts()
    db.session.commit()
    return jsonify(_advance_to_dict(advance))


# --------------------------------------------------------------------------
# Pay runs
# --------------------------------------------------------------------------

def _line_to_dict(line):
    return {
        "id": line.id,
        "employee_id": line.employee_id,
        "employee_name": line.employee_name,
        "position": line.position,
        "daily_rate": _f(line.daily_rate),
        "hours_per_day": _f(line.hours_per_day),
        "days_worked": _f(line.days_worked),
        "overtime_hours": _f(line.overtime_hours),
        "other_earnings": _f(line.other_earnings),
        "other_earnings_note": line.other_earnings_note,
        "other_deductions": _f(line.other_deductions),
        "other_deductions_note": line.other_deductions_note,
        "advance_deduction": _f(line.advance_deduction),
        "advance_overridden": bool(line.advance_overridden),
        "overrides": {str(k): v for k, v in line.override_map.items()},
        "basic_pay": _f(line.basic_pay),
        "overtime_pay": _f(line.overtime_pay),
        "gross_pay": _f(line.gross_pay),
        "taxable_income": _f(line.taxable_income),
        "total_deductions": _f(line.total_deductions),
        "net_pay": _f(line.net_pay),
        "components": line.component_results,
        "paid_at": to_business_iso(line.paid_at),
        "paid_by": line.paid_by,
        "paid_from": line.paid_from,
        "payment_method": line.payment_method,
        "cashier_shift_id": line.cashier_shift_id,
    }


def _run_to_dict(run, *, include_lines=True):
    result = {
        "id": run.id,
        "branch_id": run.branch_id,
        "period_start": run.period_start.isoformat(),
        "period_end": run.period_end.isoformat(),
        "cutoff": run.cutoff,
        "pay_date": run.pay_date.isoformat() if run.pay_date else None,
        "overtime_rate": _f(run.overtime_rate),
        "notes": run.notes,
        "status": run.status,
        "total_gross": _f(run.total_gross),
        "total_deductions": _f(run.total_deductions),
        "total_net": _f(run.total_net),
        "employee_count": len(run.lines),
        "paid_count": sum(1 for line in run.lines if line.paid_at),
        "created_by": run.created_by,
        "finalized_at": to_business_iso(run.finalized_at),
        "finalized_by": run.finalized_by,
        "voided_by": run.voided_by,
        "void_reason": run.void_reason,
        "created_at": to_business_iso(run.created_at),
    }
    if include_lines:
        result["lines"] = [_line_to_dict(line) for line in run.lines]
        if run.component_snapshot:
            result["columns"] = json.loads(run.component_snapshot)
        else:
            result["columns"] = [
                _component_to_dict(c) for c in PayrollComponent.query.filter_by(
                    organization_id=run.organization_id, is_active=True,
                ).order_by(PayrollComponent.sort_order, PayrollComponent.id)
            ]
    return result


def _run_query():
    return PayRun.query.filter_by(organization_id=_org_id())


def _prior_cutoffs(run, employee_ids):
    """Finalized 1st-cutoff payslips in the same month, for monthly true-ups."""
    if run.cutoff != 2 or not employee_ids:
        return {}
    month_start = run.period_start.replace(day=1)
    rows = PayRunLine.query.join(PayRun, PayRun.id == PayRunLine.pay_run_id).filter(
        PayRun.organization_id == run.organization_id,
        PayRun.branch_id == run.branch_id,
        PayRun.status == "finalized",
        PayRun.cutoff == 1,
        PayRun.period_start == month_start,
        PayRunLine.employee_id.in_(employee_ids),
    ).all()
    return {
        line.employee_id: PriorCutoff(
            basic=Decimal(str(line.basic_pay)),
            gross=Decimal(str(line.gross_pay)),
            taxable=Decimal(str(line.taxable_income)),
            amounts={c["id"]: Decimal(str(c["amount"])) for c in line.component_results},
        )
        for line in rows
    }


def _recalculate(run):
    if run.status != "draft":
        return
    specs = [
        ComponentSpec.from_model(c) for c in PayrollComponent.query.filter_by(
            organization_id=run.organization_id, is_active=True,
        )
    ]
    employee_ids = [line.employee_id for line in run.lines]
    employees = {e.id: e for e in Employee.query.filter(Employee.id.in_(employee_ids or [0]))}
    balances = _outstanding_advances(run.organization_id, employee_ids or [0])
    priors = _prior_cutoffs(run, employee_ids)

    totals = {"gross": ZERO, "deductions": ZERO, "net": ZERO}
    for line in run.lines:
        employee = employees.get(line.employee_id)
        result = compute_line(
            LineInput(
                daily_rate=Decimal(str(line.daily_rate)),
                hours_per_day=Decimal(str(line.hours_per_day or 8)),
                days_worked=Decimal(str(line.days_worked or 0)),
                overtime_hours=Decimal(str(line.overtime_hours or 0)),
                other_earnings=Decimal(str(line.other_earnings or 0)),
                other_deductions=Decimal(str(line.other_deductions or 0)),
                advance_deduction=(
                    Decimal(str(line.advance_deduction)) if line.advance_overridden else None
                ),
                outstanding_advance=max(ZERO, balances.get(line.employee_id, ZERO)),
                overrides=line.override_map,
                excluded=employee.excluded_component_ids if employee else set(),
            ),
            specs,
            cutoff=run.cutoff,
            overtime_rate=Decimal(str(run.overtime_rate)),
            prior=priors.get(line.employee_id),
        )
        line.basic_pay = result["basic_pay"]
        line.overtime_pay = result["overtime_pay"]
        line.gross_pay = result["gross_pay"]
        line.taxable_income = result["taxable_income"]
        line.advance_deduction = result["advance_deduction"]
        line.total_deductions = result["total_deductions"]
        line.net_pay = result["net_pay"]
        line.components = json.dumps(result["components"])
        totals["gross"] += result["gross_pay"]
        totals["deductions"] += result["total_deductions"]
        totals["net"] += result["net_pay"]
    run.total_gross = totals["gross"]
    run.total_deductions = totals["deductions"]
    run.total_net = totals["net"]


def _recalculate_drafts():
    for run in PayRun.query.filter_by(organization_id=_org_id(), status="draft"):
        _recalculate(run)


def _line_for(employee, run_id):
    return PayRunLine(
        pay_run_id=run_id,
        organization_id=employee.organization_id,
        branch_id=employee.branch_id,
        employee_id=employee.id,
        employee_name=employee.full_name,
        position=employee.position,
        daily_rate=employee.daily_rate,
        hours_per_day=employee.hours_per_day,
        days_worked=0,
        overtime_hours=0,
        other_earnings=0,
        other_deductions=0,
        advance_deduction=0,
    )


def _period(year, month, cutoff):
    if cutoff == 1:
        return date(year, month, 1), date(year, month, 15)
    return date(year, month, 16), date(year, month, calendar.monthrange(year, month)[1])


@payroll_bp.route("/runs", methods=["GET"])
@jwt_required()
@permission_required("payroll")
def list_runs():
    try:
        query = _branch_filter(_run_query(), PayRun)
    except TenantScopeError as exc:
        return _error(exc)
    if request.args.get("status"):
        query = query.filter(PayRun.status == request.args["status"])
    runs = query.order_by(PayRun.period_start.desc(), PayRun.id.desc()).limit(48).all()
    return jsonify([_run_to_dict(run, include_lines=False) for run in runs])


@payroll_bp.route("/runs", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def create_run():
    membership = current_membership()
    data = request.get_json(silent=True) or {}
    try:
        branch_id = resolve_branch_id(data.get("branch_id"), required=True)
        year, month, cutoff = int(data.get("year")), int(data.get("month")), int(data.get("cutoff"))
        if cutoff not in (1, 2) or not 1 <= month <= 12 or not 2000 <= year <= 2100:
            raise PayrollError("Choose a valid month and cutoff")
        start, end = _period(year, month, cutoff)
        pay_date = _date(data.get("pay_date"), "Pay date", required=False) or end
        overtime_rate = _number(data.get("overtime_rate") or "1.25", "Overtime rate")
        if overtime_rate < 1:
            raise PayrollError("Overtime rate must be at least 1")
    except (PayrollError, TenantScopeError) as exc:
        return _error(exc)
    except (TypeError, ValueError):
        return jsonify({"error": "Choose a valid month and cutoff"}), 400

    existing = _run_query().filter(
        PayRun.branch_id == branch_id,
        PayRun.period_start == start,
        PayRun.status != "voided",
    ).first()
    if existing:
        return jsonify({
            "error": "There is already a pay run for this period.", "pay_run_id": existing.id,
        }), 409

    run = PayRun(
        organization_id=membership.organization_id,
        branch_id=branch_id,
        user_id=business_account_id(),
        created_by_membership_id=membership.id,
        created_by=acting_user().actor_label,
        period_start=start,
        period_end=end,
        cutoff=cutoff,
        pay_date=pay_date,
        overtime_rate=overtime_rate,
        notes=_text(data.get("notes"), "Notes", 500) if data.get("notes") else None,
        status="draft",
    )
    db.session.add(run)
    db.session.flush()
    employees = _employee_query().filter_by(branch_id=branch_id, status="active").all()
    for employee in employees:
        db.session.add(_line_for(employee, run.id))
    db.session.flush()
    db.session.refresh(run)
    _recalculate(run)
    db.session.commit()
    return jsonify(_run_to_dict(run)), 201


def _get_run(run_id, *, lock=False):
    query = _run_query().filter_by(id=run_id)
    if lock:
        query = query.with_for_update()
    return query.first()


@payroll_bp.route("/runs/<int:run_id>", methods=["GET"])
@jwt_required()
@permission_required("payroll")
def get_run(run_id):
    run = _get_run(run_id)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>", methods=["PATCH"])
@jwt_required()
@permission_required("payroll")
def update_run(run_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "draft":
        return jsonify({"error": "Only a draft pay run can be changed"}), 409
    data = request.get_json(silent=True) or {}
    try:
        if "pay_date" in data:
            run.pay_date = _date(data.get("pay_date"), "Pay date")
        if "overtime_rate" in data:
            rate = _number(data.get("overtime_rate"), "Overtime rate")
            if rate < 1:
                raise PayrollError("Overtime rate must be at least 1")
            run.overtime_rate = rate
        if "notes" in data:
            run.notes = _text(data.get("notes"), "Notes", 500)
    except PayrollError as exc:
        db.session.rollback()
        return _error(exc)
    _recalculate(run)
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>/refresh", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def refresh_run(run_id):
    """Pull in new employees and current names/rates, then recalculate."""
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "draft":
        return jsonify({"error": "Only a draft pay run can be refreshed"}), 409
    employees = _employee_query().filter_by(branch_id=run.branch_id).all()
    by_id = {line.employee_id: line for line in run.lines}
    for employee in employees:
        line = by_id.get(employee.id)
        if line:
            line.employee_name = employee.full_name
            line.position = employee.position
            line.daily_rate = employee.daily_rate
            line.hours_per_day = employee.hours_per_day
        elif employee.status == "active":
            db.session.add(_line_for(employee, run.id))
    db.session.flush()
    db.session.refresh(run)
    _recalculate(run)
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>/lines/<int:line_id>", methods=["PATCH"])
@jwt_required()
@permission_required("payroll")
def update_line(run_id, line_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "draft":
        return jsonify({"error": "This pay run is finalized and locked"}), 409
    line = next((l for l in run.lines if l.id == line_id), None)
    if not line:
        return jsonify({"error": "Payslip not found"}), 404
    data = request.get_json(silent=True) or {}
    try:
        for field, label in (
            ("days_worked", "Days worked"),
            ("overtime_hours", "Overtime hours"),
            ("other_earnings", "Other earnings"),
            ("other_deductions", "Other deductions"),
            ("daily_rate", "Daily rate"),
        ):
            if field in data:
                setattr(line, field, _number(data.get(field) or 0, label))
        if line.days_worked > 31:
            raise PayrollError("Days worked can't be more than 31")
        for field, label in (("other_earnings_note", "Note"), ("other_deductions_note", "Note")):
            if field in data:
                setattr(line, field, _text(data.get(field), label, 150))
        if "advance_deduction" in data:
            if data["advance_deduction"] in (None, ""):
                line.advance_overridden = False
            else:
                amount = _number(data["advance_deduction"], "Vale deduction")
                balance = _outstanding_advances(run.organization_id, [line.employee_id]).get(
                    line.employee_id, ZERO)
                if amount > balance:
                    raise PayrollError(f"Only PHP {balance:,.2f} of vale is outstanding")
                line.advance_deduction = amount
                line.advance_overridden = True
        if "overrides" in data:
            raw = data.get("overrides") or {}
            if not isinstance(raw, dict):
                raise PayrollError("overrides must be an object")
            current = line.override_map
            for key, value in raw.items():
                component_id = int(key)
                if value in (None, ""):
                    current.pop(component_id, None)
                else:
                    current[component_id] = str(_number(value, "Column amount"))
            line.overrides = json.dumps({str(k): v for k, v in current.items()})
    except PayrollError as exc:
        db.session.rollback()
        return _error(exc)
    except (TypeError, ValueError):
        db.session.rollback()
        return jsonify({"error": "Invalid payslip details"}), 400
    _recalculate(run)
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>/lines/<int:line_id>", methods=["DELETE"])
@jwt_required()
@permission_required("payroll")
def remove_line(run_id, line_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "draft":
        return jsonify({"error": "This pay run is finalized and locked"}), 409
    line = next((l for l in run.lines if l.id == line_id), None)
    if not line:
        return jsonify({"error": "Payslip not found"}), 404
    db.session.delete(line)
    db.session.flush()
    db.session.refresh(run)
    _recalculate(run)
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>", methods=["DELETE"])
@jwt_required()
@permission_required("payroll")
def delete_draft(run_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "draft":
        return jsonify({"error": "Only a draft can be deleted. Void a finalized pay run instead."}), 409
    for line in list(run.lines):
        db.session.delete(line)
    db.session.delete(run)
    db.session.commit()
    return jsonify({"deleted": True})


@payroll_bp.route("/runs/<int:run_id>/finalize", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def finalize_run(run_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "draft":
        return jsonify({"error": "This pay run is already finalized"}), 409
    _recalculate(run)

    # Empty payslips (nobody worked, nothing owed) are dropped.
    for line in list(run.lines):
        if line.gross_pay == 0 and line.total_deductions == 0:
            db.session.delete(line)
    db.session.flush()
    db.session.refresh(run)
    if not run.lines:
        db.session.rollback()
        return jsonify({"error": "Enter days worked for at least one employee first"}), 400
    balances = _outstanding_advances(run.organization_id, [l.employee_id for l in run.lines])
    over = [
        line.employee_name for line in run.lines
        if line.advance_deduction > max(ZERO, balances.get(line.employee_id, ZERO))
    ]
    if over:
        db.session.rollback()
        return jsonify({
            "error": f"Vale deduction is more than what's outstanding for {', '.join(over)}."
        }), 400
    negative = [line.employee_name for line in run.lines if line.net_pay < 0]
    if negative:
        db.session.rollback()
        return jsonify({
            "error": f"Net pay is below zero for {', '.join(negative)}. Lower a deduction first."
        }), 400

    used_ids = {c["id"] for line in run.lines for c in line.component_results}
    run.component_snapshot = json.dumps([
        _component_to_dict(c) for c in PayrollComponent.query.filter(
            PayrollComponent.id.in_(used_ids or [0])
        ).order_by(PayrollComponent.sort_order, PayrollComponent.id)
    ])
    run.status = "finalized"
    run.finalized_at = datetime.now(timezone.utc)
    run.finalized_by = acting_user().actor_label
    _audit("pay_run", run.id, "finalize", run.branch_id, after=_run_to_dict(run, include_lines=False))
    db.session.flush()
    _recalculate_drafts()   # vale balances moved
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>/void", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def void_run(run_id):
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "A reason is required"}), 400
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "finalized":
        return jsonify({"error": "Only a finalized pay run can be voided"}), 409
    if any(line.paid_at for line in run.lines):
        return jsonify({"error": "Undo the recorded payments first, then void."}), 409
    run.status = "voided"
    run.voided_at = datetime.now(timezone.utc)
    run.voided_by = acting_user().actor_label
    run.void_reason = reason
    _audit("pay_run", run.id, "void", run.branch_id, after={"reason": reason})
    _recalculate_drafts()
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>/lines/<int:line_id>/pay", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def pay_line(run_id, line_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    if run.status != "finalized":
        return jsonify({"error": "Finalize the pay run before recording payments"}), 409
    line = next((l for l in run.lines if l.id == line_id), None)
    if not line:
        return jsonify({"error": "Payslip not found"}), 404
    if line.paid_at:
        return jsonify({"error": "Already marked as paid"}), 409
    if line.net_pay <= 0:
        return jsonify({"error": "Nothing to pay on this payslip"}), 400
    data = request.get_json(silent=True) or {}
    try:
        paid_from, method, shift = _payment(data, run.branch_id, Decimal(str(line.net_pay)))
    except PayrollError as exc:
        db.session.rollback()
        return _error(exc)
    line.paid_at = datetime.now(timezone.utc)
    line.paid_by = acting_user().actor_label
    line.paid_from = paid_from
    line.payment_method = method
    line.terminal_id = shift.terminal_id if shift else None
    line.cashier_shift_id = shift.id if shift else None
    _audit("pay_run_line", line.id, "pay", run.branch_id, after=_line_to_dict(line))
    db.session.commit()
    return jsonify(_run_to_dict(run))


@payroll_bp.route("/runs/<int:run_id>/lines/<int:line_id>/unpay", methods=["POST"])
@jwt_required()
@permission_required("payroll")
def unpay_line(run_id, line_id):
    run = _get_run(run_id, lock=True)
    if not run:
        return jsonify({"error": "Pay run not found"}), 404
    line = next((l for l in run.lines if l.id == line_id), None)
    if not line or not line.paid_at:
        return jsonify({"error": "This payslip isn't marked as paid"}), 404
    if line.paid_from == "drawer" and _shift_is_closed(line.cashier_shift_id):
        return jsonify({"error": "Paid from a drawer whose shift is already closed."}), 409
    before = _line_to_dict(line)
    line.paid_at = None
    line.paid_by = None
    line.paid_from = None
    line.payment_method = None
    line.terminal_id = None
    line.cashier_shift_id = None
    _audit("pay_run_line", line.id, "unpay", run.branch_id, before=before)
    db.session.commit()
    return jsonify(_run_to_dict(run))
