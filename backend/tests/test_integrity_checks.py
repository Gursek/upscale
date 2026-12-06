"""Scheduled, catch-up and on-demand record integrity checks."""

import sys
from datetime import datetime, timedelta

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    PASSWORD,
    _account,
    _product,
    submission_app,
)
from tests.test_terminal_numbering import _sell
from models.audit_log import AuditLog  # noqa: E402
from models.db import db  # noqa: E402
from models.ejournal import SavedJournal  # noqa: E402
from models.integrity_check import IntegrityCheckRun  # noqa: E402
from models.organization import Organization  # noqa: E402
from services import integrity_scheduler  # noqa: E402
from services.integrity import run_scheduled_checks  # noqa: E402


def _status(client, account):
    response = client.get("/api/compliance/integrity-status", headers=account["headers"])
    assert response.status_code == 200, response.get_json()
    return response.get_json()["last_run"]


def _runs(app, account):
    with app.app_context():
        return IntegrityCheckRun.query.filter_by(
            organization_id=account["organization_id"]
        ).order_by(IntegrityCheckRun.id).all()


def test_status_catches_up_once_when_nothing_has_run(submission_app):
    client = submission_app.test_client()
    account = _account(client, "catchup")

    first = _status(client, account)
    assert first["trigger"] == "catch_up"
    assert first["valid"] is True and first["stale"] is False
    assert first["audit_events_checked"] > 0
    assert first["problems"] == []

    again = _status(client, account)
    assert again["id"] == first["id"]
    assert len(_runs(submission_app, account)) == 1


def test_stale_run_triggers_a_new_check(submission_app):
    client = submission_app.test_client()
    account = _account(client, "stalecheck")
    with submission_app.app_context():
        db.session.add(IntegrityCheckRun(
            organization_id=account["organization_id"], trigger="scheduled",
            ran_at=datetime.utcnow() - timedelta(hours=27), valid=True,
        ))
        db.session.commit()

    latest = _status(client, account)
    assert latest["trigger"] == "catch_up"
    assert [r.trigger for r in _runs(submission_app, account)] == ["scheduled", "catch_up"]


def test_schedule_checks_each_active_org_once_a_day(submission_app):
    client = submission_app.test_client()
    one = _account(client, "scheduleone")
    two = _account(client, "scheduletwo")
    dormant = _account(client, "scheduledormant")
    with submission_app.app_context():
        db.session.get(Organization, dormant["organization_id"]).status = "suspended"
        db.session.commit()

        now = datetime.utcnow()
        assert run_scheduled_checks(now=now) == {
            "checked": 2, "skipped": 0, "failed": 0, "errors": 0,
        }
        # A second worker firing at the same time does nothing.
        assert run_scheduled_checks(now=now)["skipped"] == 2
        # Tomorrow's run checks again.
        tomorrow = run_scheduled_checks(now=now + timedelta(hours=24))
        assert tomorrow["checked"] == 2

    assert [r.trigger for r in _runs(submission_app, one)] == ["scheduled", "scheduled"]
    assert len(_runs(submission_app, two)) == 2
    assert _runs(submission_app, dormant) == []


def test_changed_records_show_as_problems(submission_app):
    # SQLite has no append-only triggers; this simulates someone who got past them.
    client = submission_app.test_client()
    account = _account(client, "tamperwatch")
    product = _product(client, account)
    _sell(client, account, product["id"])
    z = client.post("/api/readings/z", headers=account["headers"], json={
        "password": PASSWORD, "terminal_id": account["terminal_id"],
    })
    assert z.status_code == 201
    assert _status(client, account)["valid"] is True

    with submission_app.app_context():
        event = AuditLog.query.filter_by(organization_id=account["organization_id"]).order_by(
            AuditLog.id
        ).first()
        event.actor = "someone else"
        saved = SavedJournal.query.filter_by(organization_id=account["organization_id"]).one()
        saved.content = saved.content.replace("25.00", "2.50")
        db.session.commit()
        event_id = event.id

    response = client.post("/api/compliance/integrity-checks", headers=account["headers"])
    assert response.status_code == 201
    run = response.get_json()["last_run"]
    assert run["trigger"] == "manual" and run["valid"] is False
    assert run["audit_failed_event_id"] == event_id
    subjects = {(p["subject"], p.get("terminal_code")) for p in run["problems"]}
    assert subjects == {("audit_log", None), ("e_journal", "POS-001")}
    assert any(p["problem"] == "The saved file was changed after closing" for p in run["problems"])

    # The dashboard keeps showing the failed run.
    assert _status(client, account)["id"] == run["id"]
    with submission_app.app_context():
        logged = AuditLog.query.filter_by(
            organization_id=account["organization_id"], entity_type="integrity_check"
        ).count()
    assert logged == 1


def test_audit_check_endpoint_still_reports_the_chain(submission_app):
    client = submission_app.test_client()
    account = _account(client, "auditendpoint")
    response = client.get("/api/compliance/audit-integrity", headers=account["headers"])
    assert response.status_code == 200
    body = response.get_json()
    assert body["valid"] is True and body["checked_events"] > 0


def test_cli_command_runs_the_checks(submission_app):
    client = submission_app.test_client()
    account = _account(client, "clicheck")
    result = submission_app.test_cli_runner().invoke(args=["integrity-check"])
    assert result.exit_code == 0, result.output
    assert "'checked': 1" in result.output
    assert [r.trigger for r in _runs(submission_app, account)] == ["scheduled"]


def test_scheduler_stays_off_in_tests_and_cli_commands(submission_app, monkeypatch):
    assert integrity_scheduler.init_integrity_scheduler(submission_app) is None

    monkeypatch.setattr(sys, "argv", ["/venv/bin/flask", "db", "upgrade"])
    assert integrity_scheduler._is_cli_command() is True
    monkeypatch.setattr(sys, "argv", ["/venv/bin/flask", "run", "--port", "5055"])
    assert integrity_scheduler._is_cli_command() is False
    monkeypatch.setattr(sys, "argv", ["/venv/bin/gunicorn", "wsgi:app"])
    assert integrity_scheduler._is_cli_command() is False
