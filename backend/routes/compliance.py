from datetime import datetime
from io import BytesIO

from flask import Blueprint, jsonify, request, send_file
from flask_jwt_extended import get_jwt_identity, jwt_required
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from models.audit_log import AuditLog
from models.terminal import Terminal
from models.user import User
from services.compliance import add_audit_event, compliance_readiness
from services.ejournal import verify_saved_journals
from services.integrity import (
    check_organization, ensure_recent_run, run_to_dict, verify_audit_chain,
)
from models.db import db
from services.business_time import business_day_utc_bounds, to_business_datetime
from services.rbac import permission_required, roles_required
from services.auth_context import current_membership, acting_user, business_account_id
from services.tenant_scope import TenantScopeError, resolve_branch_id


compliance_bp = Blueprint("compliance", __name__)


@compliance_bp.route("/readiness", methods=["GET"])
@jwt_required()
@permission_required("compliance", "settings.manage")
def readiness():
    user_id = business_account_id()
    user = User.query.get(user_id)
    result = compliance_readiness(user)
    result["software_version"] = user.software_version
    terminals = Terminal.query.filter_by(
        organization_id=current_membership().organization_id
    ).order_by(Terminal.branch_id, Terminal.code).all()
    result["reset_counter"] = max(
        [t.invoice_reset_counter or 0 for t in terminals], default=user.reset_counter or 0
    )
    result["terminals"] = [
        {
            "id": t.id,
            "branch_id": t.branch_id,
            "code": t.code,
            "name": t.name,
            "status": t.status,
            "reset_counter": t.invoice_reset_counter or 0,
            "last_invoice_number": str(t.last_invoice_number or 0).zfill(6),
        }
        for t in terminals
    ]
    return jsonify(result), 200


@compliance_bp.route("/audit-integrity", methods=["GET"])
@jwt_required()
@permission_required("compliance")
def audit_integrity():
    result = verify_audit_chain(current_membership().organization_id)
    _record_check("audit_log", result)
    return jsonify(result), 200 if result["valid"] else 409


def _record_check(subject, result):
    """Integrity checks are logged too: who looked, when, and what they found."""
    add_audit_event(
        user_id=business_account_id(),
        entity_type="integrity_check",
        entity_id=0,
        action="verify",
        actor=acting_user().actor_label,
        after={"subject": subject, **result},
    )
    db.session.commit()


@compliance_bp.route("/ejournal-integrity", methods=["GET"])
@jwt_required()
@permission_required("compliance", "reports")
def ejournal_integrity():
    """Re-check every saved daily journal against its file, entries and chain."""
    result = verify_saved_journals(current_membership().organization_id)
    _record_check("e_journal", {
        "valid": result["valid"],
        "checked_journals": result["checked_journals"],
        "problem_count": len(result["problems"]),
    })
    return jsonify(result), 200 if result["valid"] else 409


@compliance_bp.route("/integrity-status", methods=["GET"])
@jwt_required()
@permission_required("compliance", "reports")
def integrity_status():
    """Latest integrity check run; runs one first if the last is over a day old."""
    run = ensure_recent_run(current_membership().organization_id)
    return jsonify({"last_run": run_to_dict(run)}), 200


@compliance_bp.route("/integrity-checks", methods=["POST"])
@jwt_required()
@permission_required("compliance", "reports")
def run_integrity_checks_now():
    """"Check now": run both checks for this organization and keep the result."""
    membership = current_membership()
    run = check_organization(membership.organization_id, "manual", membership_id=membership.id)
    result = run_to_dict(run)
    _record_check("all", {
        "valid": result["valid"],
        "run_id": run.id,
        "problem_count": len(result["problems"]),
    })
    return jsonify({"last_run": result}), 201


def build_audit_log_workbook(entries) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Activity Log"
    headers = [
        "Event ID", "Date/Time Manila", "Actor", "Terminal", "IP Address",
        "Entity", "Entity ID", "Action", "Before", "After",
        "Previous Hash", "Event Hash",
    ]
    fill = PatternFill("solid", fgColor="7F1D2D")
    for column, value in enumerate(headers, start=1):
        cell = ws.cell(1, column, value)
        cell.fill = fill
        cell.font = Font(color="FFFFFF", bold=True)
    for row, entry in enumerate(entries, start=2):
        values = [
            entry.id,
            to_business_datetime(entry.created_at).strftime("%Y-%m-%d %H:%M:%S"),
            entry.actor or "",
            entry.terminal_id or "",
            entry.ip_address or "",
            entry.entity_type,
            entry.entity_id,
            entry.action,
            entry.before_state or "",
            entry.after_state or "",
            entry.previous_hash or "",
            entry.event_hash or "",
        ]
        for column, value in enumerate(values, start=1):
            ws.cell(row, column, value)
    widths = (10, 22, 28, 18, 16, 18, 12, 18, 45, 45, 68, 68)
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width
    ws.freeze_panes = "A2"

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


@compliance_bp.route("/audit-log/export", methods=["GET"])
@jwt_required()
@permission_required("compliance")
def export_audit_log():
    user_id = business_account_id()
    membership = current_membership()
    date_value = request.args.get("date")
    try:
        branch_id = resolve_branch_id(request.args.get("branch_id"), required=False)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    query = AuditLog.query.filter_by(organization_id=membership.organization_id)
    if branch_id is not None:
        query = query.filter_by(branch_id=branch_id)
    if date_value:
        try:
            selected_date = datetime.strptime(date_value, "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "date must use YYYY-MM-DD format"}), 400
        user = User.query.get(user_id)
        start_dt, end_dt = business_day_utc_bounds(selected_date, user.business_day_cutoff)
        query = query.filter(
            AuditLog.created_at >= start_dt,
            AuditLog.created_at <= end_dt,
        )
    entries = query.order_by(AuditLog.id).all()

    output = build_audit_log_workbook(entries)
    suffix = date_value or "all"
    add_audit_event(
        user_id=user_id,
        entity_type="activity_log",
        entity_id=int(date_value.replace("-", "")) if date_value else 0,
        action="export",
        branch_id=branch_id,
        after={"format": "xlsx", "business_date": date_value or "all"},
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=f"activity-log-{suffix}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
