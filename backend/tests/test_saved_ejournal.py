"""Saved daily e-journals: written at Z, chained per terminal, verifiable."""

import hashlib
from datetime import timedelta

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    PASSWORD,
    _account,
    _payload,
    _product,
    submission_app,
)
from tests.test_terminal_numbering import _second_terminal, _sell
from models.audit_log import AuditLog  # noqa: E402
from models.db import db  # noqa: E402
from models.ejournal import EJournalEntry, SavedJournal  # noqa: E402
from models.user import User  # noqa: E402
from services.business_time import business_today  # noqa: E402


def _z(client, account, **body):
    response = client.post("/api/readings/z", headers=account["headers"], json={
        "password": PASSWORD, "terminal_id": account["terminal_id"], **body,
    })
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _yesterday(app, account):
    with app.app_context():
        cutoff = db.session.get(User, account["user_id"]).business_day_cutoff
    return (business_today(cutoff) - timedelta(days=1)).isoformat()


def test_z_reading_saves_that_terminals_journal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "savedjournal")
    till2 = _second_terminal(client, till1)
    product = _product(client, till1)
    mine = _sell(client, till1, product["id"])
    _sell(client, till2, product["id"])

    z = _z(client, till1)
    saved = z["saved_journal"]
    assert saved["terminal_code"] == "POS-001"
    assert saved["entry_count"] == 2  # the sale and the Z itself

    download = client.get(
        f"/api/readings/ejournal/saved/{saved['id']}/download", headers=till1["headers"]
    )
    assert download.status_code == 200
    text = download.get_data(as_text=True)
    assert download.headers["X-Content-SHA256"] == saved["content_sha256"]
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == saved["content_sha256"]
    assert "Terminal: POS-001" in text
    assert "Closed by Z-Reading #1" in text
    assert f"POS-001 {mine['display_invoice_number']}" in text
    assert "POS-002" not in text
    assert "[Z-READING] POS-001 #1" in text

    listed = client.get("/api/readings/ejournal/saved", headers=till1["headers"]).get_json()
    assert [j["id"] for j in listed] == [saved["id"]]
    with submission_app.app_context():
        assert AuditLog.query.filter_by(
            entity_type="e_journal_file", action="download"
        ).count() == 1


def test_journals_chain_day_to_day_and_verify(submission_app):
    client = submission_app.test_client()
    account = _account(client, "journalchain")
    product = _product(client, account)

    first = _z(client, account, date=_yesterday(submission_app, account))["saved_journal"]
    _sell(client, account, product["id"])
    second = _z(client, account)["saved_journal"]

    with submission_app.app_context():
        older = db.session.get(SavedJournal, first["id"])
        newer = db.session.get(SavedJournal, second["id"])
        assert older.previous_chain_sha256 is None
        assert newer.previous_chain_sha256 == older.chain_sha256

    check = client.get("/api/compliance/ejournal-integrity", headers=account["headers"])
    assert check.status_code == 200, check.get_json()
    assert check.get_json() == {"valid": True, "checked_journals": 2, "problems": []}
    with submission_app.app_context():
        assert AuditLog.query.filter_by(entity_type="integrity_check").count() == 1


def test_integrity_check_finds_edited_entries_files_and_missing_days(submission_app):
    # SQLite has no append-only triggers; this simulates someone who got past them.
    client = submission_app.test_client()
    account = _account(client, "journaltamper")
    product = _product(client, account)
    first = _z(client, account, date=_yesterday(submission_app, account))["saved_journal"]
    sale = _sell(client, account, product["id"])
    second = _z(client, account)["saved_journal"]

    with submission_app.app_context():
        entry = EJournalEntry.query.filter_by(entry_type="invoice", reference_id=sale["id"]).one()
        entry.snapshot_json = entry.snapshot_json.replace('"total_amount": 25.0', '"total_amount": 2.5')
        db.session.commit()
    problems = client.get(
        "/api/compliance/ejournal-integrity", headers=account["headers"]
    ).get_json()["problems"]
    assert [p["problem"] for p in problems] == [
        "Journal entries for this day were changed, added or removed after closing"
    ]

    with submission_app.app_context():
        saved = db.session.get(SavedJournal, second["id"])
        saved.content = saved.content.replace("25.00", "2.50")
        db.session.delete(db.session.get(SavedJournal, first["id"]))
        db.session.commit()
    response = client.get("/api/compliance/ejournal-integrity", headers=account["headers"])
    assert response.status_code == 409
    found = {p["problem"] for p in response.get_json()["problems"]}
    assert "The saved file was changed after closing" in found
    assert "The chain to the previous day is broken" in found


def test_no_x_reading_after_the_terminal_is_closed(submission_app):
    client = submission_app.test_client()
    account = _account(client, "xafterz")
    _z(client, account)
    late = client.post("/api/readings/x", headers=account["headers"], json={})
    assert late.status_code == 409
    assert "journal is saved" in late.get_json()["error"]


def test_z_for_a_past_date_lands_in_that_days_journal(submission_app):
    client = submission_app.test_client()
    account = _account(client, "pastz")
    yesterday = _yesterday(submission_app, account)
    z = _z(client, account, date=yesterday)
    with submission_app.app_context():
        entry = EJournalEntry.query.filter_by(entry_type="z_reading", reference_id=z["id"]).one()
        assert entry.entry_date.isoformat() == yesterday
    assert z["saved_journal"]["business_date"] == yesterday
    assert z["saved_journal"]["entry_count"] == 1
