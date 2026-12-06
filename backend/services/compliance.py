import hashlib
import json
from datetime import date, datetime
from decimal import Decimal

from flask import has_request_context, request

from models.audit_log import AuditLog
from models.db import db


def _json_default(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unsupported audit value: {type(value)!r}")


def canonical_json(value) -> str:
    return json.dumps(
        value,
        default=_json_default,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def add_audit_event(
    *,
    user_id: int,
    entity_type: str,
    entity_id: int,
    action: str,
    actor: str | None = None,
    terminal_id: str | None = None,
    membership=None,
    branch_id: int | None = None,
    before=None,
    after=None,
) -> AuditLog:
    if membership is None and has_request_context():
        try:
            from services.auth_context import current_membership

            membership = current_membership()
        except (RuntimeError, AttributeError):
            membership = None
    if actor is None or terminal_id is None:
        from models.user import User

        owner = db.session.get(User, user_id)
        # The actor is the person signed in, not the business account the
        # event is recorded against (RMO 24-2023 IV(5)(c): who did what).
        acting = db.session.get(User, membership.user_id) if membership else owner
        actor = actor or (acting.actor_label if acting else None)
        terminal_id = terminal_id or (
            owner.machine_identification_number if owner else None
        )
    previous_query = AuditLog.query.filter(AuditLog.event_hash.isnot(None))
    if membership:
        previous_query = previous_query.filter(
            AuditLog.organization_id == membership.organization_id
        )
    else:
        previous_query = previous_query.filter(AuditLog.user_id == user_id)
    previous = (
        previous_query
        .order_by(AuditLog.id.desc())
        .with_for_update()
        .first()
    )
    previous_hash = previous.event_hash if previous else None
    created_at = datetime.utcnow()
    payload = {
        "user_id": user_id,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "action": action,
        "actor": actor,
        "terminal_id": terminal_id,
        "before": before,
        "after": after,
        "created_at": created_at,
        "previous_hash": previous_hash,
    }
    event_hash = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    entry = AuditLog(
        user_id=user_id,
        organization_id=membership.organization_id if membership else None,
        branch_id=(
            branch_id
            if branch_id is not None
            else (membership.branch_id if membership else None)
        ),
        actor_membership_id=membership.id if membership else None,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        actor=actor,
        terminal_id=terminal_id,
        ip_address=request.remote_addr if has_request_context() else None,
        before_state=canonical_json(before) if before is not None else None,
        after_state=canonical_json(after) if after is not None else None,
        previous_hash=previous_hash,
        event_hash=event_hash,
        created_at=created_at,
    )
    db.session.add(entry)
    return entry


def seller_snapshot(user, terminal=None) -> dict:
    """Seller and machine identity printed on an invoice, frozen at sale time.

    With a terminal, its own series position is recorded, and its active
    machine registration (when filled in) supplies the MIN and PTU, so each
    machine prints its own. Otherwise the account-level values apply.
    """
    registration = terminal.active_registration() if terminal is not None else None
    snapshot = {
        "registered_name": user.registered_name or user.business_name,
        "business_name": user.business_name,
        "business_address": user.business_address,
        "tin": user.tin,
        "branch_code": user.branch_code or "00000",
        "vat_status": user.vat_status,
        "machine_identification_number": user.machine_identification_number,
        "machine_serial_number": user.machine_serial_number,
        "software_license_number": user.software_license_number,
        "accreditation_number": user.accreditation_number,
        "accreditation_date_issued": user.accreditation_date_issued,
        "accreditation_valid_until": user.accreditation_valid_until,
        "ptu_number": user.ptu_number,
        "ptu_date_issued": user.ptu_date_issued,
        "accredited_supplier_name": user.accredited_supplier_name,
        "accredited_supplier_address": user.accredited_supplier_address,
        "accredited_supplier_tin": user.accredited_supplier_tin,
        "accredited_supplier_branch_code": user.accredited_supplier_branch_code,
        "software_version": user.software_version,
        "reset_counter": user.reset_counter or 0,
    }
    if terminal is not None:
        snapshot["terminal_code"] = terminal.code
        snapshot["terminal_name"] = terminal.name
        snapshot["reset_counter"] = terminal.invoice_reset_counter or 0
    if registration is not None:
        if registration.machine_identifier:
            snapshot["machine_identification_number"] = registration.machine_identifier
        if registration.hardware_serial_number:
            snapshot["machine_serial_number"] = registration.hardware_serial_number
        if registration.software_license_number:
            snapshot["software_license_number"] = registration.software_license_number
        if registration.registration_number:
            snapshot["ptu_number"] = registration.registration_number
            snapshot["ptu_date_issued"] = registration.issued_on
    return snapshot


def compliance_readiness(user) -> dict:
    required = {
        "registered_name": user.registered_name,
        "business_name": user.business_name,
        "business_address": user.business_address,
        "tin": user.tin,
        "branch_code": user.branch_code,
        "machine_identification_number": user.machine_identification_number,
        "machine_serial_or_license": (
            user.machine_serial_number or user.software_license_number
        ),
        "accreditation_number": user.accreditation_number,
        "accreditation_date_issued": user.accreditation_date_issued,
        "accreditation_valid_until": user.accreditation_valid_until,
        "ptu_number": user.ptu_number,
        "ptu_date_issued": user.ptu_date_issued,
        "accredited_supplier_name": user.accredited_supplier_name,
        "accredited_supplier_address": user.accredited_supplier_address,
        "accredited_supplier_tin": user.accredited_supplier_tin,
        "accredited_supplier_branch_code": user.accredited_supplier_branch_code,
        "software_version": user.software_version,
    }
    missing = [name for name, value in required.items() if not value]
    return {
        "ready": not missing,
        "missing_fields": missing,
        "status": "registration_complete" if not missing else "configuration_incomplete",
    }
