"""One download with a branch's records for a date range.

For handing books to the BIR or an accountant without exporting each report
separately. The files are the same ones the individual export buttons give;
saved e-journals go in exactly as they were sealed at Z.
"""

import hashlib
import zipfile
from datetime import date, datetime, timedelta
from io import BytesIO

from flask import Blueprint, jsonify, request, send_file
from flask_jwt_extended import jwt_required
from sqlalchemy.orm import selectinload

from models.audit_log import AuditLog
from models.branch import Branch
from models.db import db
from models.ejournal import SavedJournal, ZReading
from models.invoice import Invoice
from models.sales_document import ReturnDocument
from models.terminal import Terminal
from models.user import User
from routes.compliance import build_audit_log_workbook
from routes.invoices import build_invoice_register
from routes.readings import build_statutory_discount_book, build_z_reading_workbook
from routes.returns import build_returns_report
from services.auth_context import acting_user, business_account_id, current_membership
from services.business_time import business_day_utc_bounds, business_now
from services.compliance import add_audit_event
from services.permissions import has_permission
from services.rbac import permission_required
from services.tenant_scope import TenantScopeError, resolve_branch_id

records_bp = Blueprint("records", __name__)

MAX_DAYS = 31


def _parse_range(args):
    try:
        start = datetime.strptime(args.get("start") or "", "%Y-%m-%d").date()
        end = datetime.strptime(args.get("end") or "", "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("start and end are required and must use YYYY-MM-DD format") from exc
    if end < start:
        raise ValueError("end must be on or after start")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValueError(f"Choose at most {MAX_DAYS} days at a time")
    return start, end


def _days(start: date, end: date):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _safe(text) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in str(text))


@records_bp.route("/export", methods=["GET"])
@jwt_required()
@permission_required("reports")
def export_records():
    membership = current_membership()
    try:
        branch_id = resolve_branch_id(request.args.get("branch_id"), required=True)
        start, end = _parse_range(request.args)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    user = db.session.get(User, business_account_id())
    branch = db.session.get(Branch, branch_id)
    org_id = membership.organization_id
    terminals = {
        t.id: t for t in Terminal.query.filter_by(organization_id=org_id, branch_id=branch_id).all()
    }
    files: list[tuple[str, bytes, str]] = []  # (path, content, what it is)

    for day in _days(start, end):
        start_dt, end_dt = business_day_utc_bounds(day, user.business_day_cutoff)
        stamp = day.isoformat()

        invoices = Invoice.query.filter(
            Invoice.organization_id == org_id,
            Invoice.branch_id == branch_id,
            Invoice.date_time >= start_dt,
            Invoice.date_time <= end_dt,
        ).options(selectinload(Invoice.items)).order_by(Invoice.date_time).all()
        if invoices:
            files.append((
                f"invoices/invoices-{stamp}.xlsx",
                build_invoice_register(user, day, invoices).getvalue(),
                f"Invoice and void register, {stamp}",
            ))
            if any(invoice.discount_amount and invoice.discount_amount > 0 for invoice in invoices):
                discounted = [i for i in invoices if i.discount_amount and i.discount_amount > 0]
                files.append((
                    f"statutory-discounts/statutory-discounts-{stamp}.xlsx",
                    build_statutory_discount_book(user, day, discounted).getvalue(),
                    f"SC/PWD/NAAC/Solo Parent sales book, {stamp}",
                ))

        returns = ReturnDocument.query.filter(
            ReturnDocument.organization_id == org_id,
            ReturnDocument.branch_id == branch_id,
            ReturnDocument.created_at >= start_dt,
            ReturnDocument.created_at <= end_dt,
        ).order_by(
            ReturnDocument.terminal_id, ReturnDocument.reset_counter, ReturnDocument.document_number
        ).all()
        if returns:
            files.append((
                f"returns/returns-{stamp}.xlsx",
                build_returns_report(user, day, returns).getvalue(),
                f"Returns and refunds, {stamp}",
            ))

    readings = ZReading.query.filter(
        ZReading.organization_id == org_id,
        ZReading.branch_id == branch_id,
        ZReading.business_date >= start,
        ZReading.business_date <= end,
    ).order_by(ZReading.business_date, ZReading.terminal_id, ZReading.z_counter).all()
    for reading in readings:
        terminal = terminals.get(reading.terminal_id)
        code = _safe(terminal.code) if terminal else "all-terminals"
        files.append((
            f"z-readings/z-reading-{reading.business_date.isoformat()}-{code}-{reading.z_counter}.xlsx",
            build_z_reading_workbook(user, reading).getvalue(),
            f"Z-Reading #{reading.z_counter}, {reading.business_date.isoformat()}",
        ))

    journals = SavedJournal.query.filter(
        SavedJournal.organization_id == org_id,
        SavedJournal.branch_id == branch_id,
        SavedJournal.business_date >= start,
        SavedJournal.business_date <= end,
    ).order_by(SavedJournal.business_date, SavedJournal.terminal_id).all()
    for journal in journals:
        terminal = terminals.get(journal.terminal_id)
        code = _safe(terminal.code) if terminal else f"terminal-{journal.terminal_id}"
        content = journal.content.encode("utf-8")
        files.append((
            f"e-journals/ejournal-{journal.business_date.isoformat()}-{code}.txt",
            content,
            "Saved e-journal as sealed at Z"
            + ("" if hashlib.sha256(content).hexdigest() == journal.content_sha256
               else " (WARNING: does not match its saved fingerprint)"),
        ))

    included_activity = has_permission(membership, "compliance")
    if included_activity:
        range_start, _ = business_day_utc_bounds(start, user.business_day_cutoff)
        _, range_end = business_day_utc_bounds(end, user.business_day_cutoff)
        entries = AuditLog.query.filter(
            AuditLog.organization_id == org_id,
            AuditLog.branch_id == branch_id,
            AuditLog.created_at >= range_start,
            AuditLog.created_at <= range_end,
        ).order_by(AuditLog.id).all()
        files.append((
            "activity-log.xlsx",
            build_audit_log_workbook(entries).getvalue(),
            "Activity log (audit trail)",
        ))

    generated = business_now().strftime("%Y-%m-%d %H:%M:%S")
    readme = [
        f"Business: {user.business_name or ''}",
        f"TIN: {user.tin or ''}",
        f"Branch: {branch.name} ({branch.code})" if branch else f"Branch: {branch_id}",
        f"Records from {start.isoformat()} to {end.isoformat()}",
        f"Generated {generated} (Asia/Manila) by {acting_user().actor_label}",
        "",
        "Days with no sales, returns or readings have no files.",
        "Each file's SHA-256 is listed so copies can be checked against this download.",
    ]
    if not included_activity:
        readme.append("The activity log is not included: this login cannot view it.")
    readme += ["", "FILES", ""]
    if not files:
        readme.append("(No records in this period.)")
    for path, content, what in files:
        readme.append(f"{path}\n  {what}\n  SHA-256 {hashlib.sha256(content).hexdigest()}")

    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", "\n".join(readme) + "\n")
        for path, content, _ in files:
            archive.writestr(path, content)
    output.seek(0)

    add_audit_event(
        user_id=user.id,
        entity_type="records_archive",
        entity_id=int(start.strftime("%Y%m%d")),
        action="export",
        branch_id=branch_id,
        after={
            "format": "zip",
            "start": start,
            "end": end,
            "files": len(files),
            "activity_log": included_activity,
        },
    )
    db.session.commit()
    code = _safe(branch.code) if branch else str(branch_id)
    return send_file(
        output,
        as_attachment=True,
        download_name=f"records-{code}-{start.isoformat()}-to-{end.isoformat()}.zip",
        mimetype="application/zip",
    )
