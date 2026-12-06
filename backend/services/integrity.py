"""Record integrity checks: the audit-log hash chain and the saved e-journals.

They run on a daily schedule (services.integrity_scheduler), catch up when the
last run is stale, and can be started by hand. Every run is stored in
``integrity_check_runs`` so the dashboard can warn when something fails.
"""

import hashlib
import json
from datetime import datetime, timedelta

from sqlalchemy import text

from models.audit_log import AuditLog
from models.db import db
from models.integrity_check import IntegrityCheckRun
from models.organization import Organization
from models.terminal import Terminal
from services.compliance import canonical_json
from services.ejournal import verify_saved_journals

# A run older than this is stale: the schedule missed it (e.g. the server was
# asleep), so the next status request runs the checks itself.
STALE_AFTER = timedelta(hours=26)
# Automatic runs closer together than this are duplicates (several workers,
# or a catch-up right after the schedule) and are skipped.
AUTOMATIC_MIN_GAP = timedelta(hours=20)
# pg_try_advisory_xact_lock(class, organization_id): one run per org at a time.
LOCK_CLASS = 7241


def verify_audit_chain(organization_id) -> dict:
    """Recompute each audit event's hash and its link to the previous one."""
    entries = AuditLog.query.filter_by(organization_id=organization_id).order_by(AuditLog.id)
    previous_hash = None
    checked = 0
    for entry in entries:
        if not entry.event_hash:
            continue
        payload = {
            "user_id": entry.user_id,
            "entity_type": entry.entity_type,
            "entity_id": entry.entity_id,
            "action": entry.action,
            "actor": entry.actor,
            "terminal_id": entry.terminal_id,
            "before": json.loads(entry.before_state) if entry.before_state else None,
            "after": json.loads(entry.after_state) if entry.after_state else None,
            "created_at": entry.created_at,
            "previous_hash": entry.previous_hash,
        }
        expected = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
        if entry.previous_hash != previous_hash or entry.event_hash != expected:
            return {"valid": False, "failed_event_id": entry.id, "checked_events": checked}
        previous_hash = entry.event_hash
        checked += 1
    return {"valid": True, "checked_events": checked}


def _journal_problems(organization_id, problems):
    codes = dict(
        db.session.query(Terminal.id, Terminal.code)
        .filter(Terminal.organization_id == organization_id).all()
    )
    return [
        {
            "subject": "e_journal",
            "problem": p["problem"],
            "business_date": p["business_date"],
            "terminal_code": codes.get(p["terminal_id"]),
            "saved_journal_id": p["id"],
        }
        for p in problems
    ]


def check_organization(organization_id, trigger, membership_id=None) -> IntegrityCheckRun:
    """Run both checks and add the result to the session (the caller commits)."""
    audit = verify_audit_chain(organization_id)
    journals = verify_saved_journals(organization_id)
    problems = []
    if not audit["valid"]:
        problems.append({
            "subject": "audit_log",
            "problem": "The hash chain breaks here: this entry or one before it was changed or removed",
            "event_id": audit["failed_event_id"],
        })
    problems += _journal_problems(organization_id, journals["problems"])
    run = IntegrityCheckRun(
        organization_id=organization_id,
        trigger=trigger,
        requested_by_membership_id=membership_id,
        ran_at=datetime.utcnow(),
        valid=not problems,
        audit_events_checked=audit["checked_events"],
        audit_failed_event_id=audit.get("failed_event_id"),
        journals_checked=journals["checked_journals"],
        problems_json=json.dumps(problems),
    )
    db.session.add(run)
    db.session.flush()
    return run


def latest_run(organization_id):
    return IntegrityCheckRun.query.filter_by(organization_id=organization_id).order_by(
        IntegrityCheckRun.ran_at.desc(), IntegrityCheckRun.id.desc()
    ).first()


def _lock_organization(organization_id) -> bool:
    """Transaction-scoped lock so two workers never check one org at once.

    Transaction-scoped (not session) because production goes through a
    transaction pooler. SQLite (tests) has no advisory locks and one writer.
    """
    if db.engine.dialect.name != "postgresql":
        return True
    return bool(db.session.execute(
        text("SELECT pg_try_advisory_xact_lock(:cls, :org)"),
        {"cls": LOCK_CLASS, "org": organization_id},
    ).scalar())


def run_automatic_check(organization_id, trigger, now=None):
    """Check one org unless another worker is on it or it ran recently.

    Commits on success. Returns the new run, or None when skipped.
    """
    now = now or datetime.utcnow()
    if not _lock_organization(organization_id):
        db.session.rollback()
        return None
    recent = IntegrityCheckRun.query.filter(
        IntegrityCheckRun.organization_id == organization_id,
        IntegrityCheckRun.trigger.in_(("scheduled", "catch_up")),
        IntegrityCheckRun.ran_at > now - AUTOMATIC_MIN_GAP,
    ).first()
    if recent is not None:
        db.session.rollback()
        return None
    run = check_organization(organization_id, trigger)
    db.session.commit()
    return run


def run_scheduled_checks(now=None) -> dict:
    """The daily job: check every active organization, one at a time."""
    counts = {"checked": 0, "skipped": 0, "failed": 0, "errors": 0}
    org_ids = [
        org_id for (org_id,) in db.session.query(Organization.id)
        .filter(Organization.status == "active").order_by(Organization.id).all()
    ]
    db.session.rollback()
    for org_id in org_ids:
        try:
            run = run_automatic_check(org_id, "scheduled", now=now)
        except Exception:  # one broken org must not stop the rest
            db.session.rollback()
            counts["errors"] += 1
            continue
        if run is None:
            counts["skipped"] += 1
        else:
            counts["checked"] += 1
            counts["failed"] += 0 if run.valid else 1
    return counts


def ensure_recent_run(organization_id, now=None):
    """The latest run, first running a catch-up if none is recent enough."""
    now = now or datetime.utcnow()
    run = latest_run(organization_id)
    if run is None or run.ran_at < now - STALE_AFTER:
        fresh = run_automatic_check(organization_id, "catch_up", now=now)
        run = fresh or latest_run(organization_id)
    return run


def run_to_dict(run, now=None):
    if run is None:
        return None
    now = now or datetime.utcnow()
    return {
        "id": run.id,
        "trigger": run.trigger,
        "ran_at": run.ran_at.isoformat() + "Z",
        "valid": run.valid,
        "stale": run.ran_at < now - STALE_AFTER,
        "audit_events_checked": run.audit_events_checked,
        "audit_failed_event_id": run.audit_failed_event_id,
        "journals_checked": run.journals_checked,
        "problems": json.loads(run.problems_json or "[]"),
    }
