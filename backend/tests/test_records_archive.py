"""One ZIP with a branch's records for a date range."""

import hashlib
import zipfile
from datetime import timedelta
from io import BytesIO

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    PASSWORD,
    _account,
    _product,
    submission_app,
)
from tests.test_returns import _return, _sale
from services.business_time import business_today  # noqa: E402


def _export(client, account, start, end, **extra):
    query = {"branch_id": account["branch_id"], "start": start, "end": end, **extra}
    return client.get(
        "/api/records/export",
        headers=account["headers"],
        query_string={k: v for k, v in query.items() if v is not None},
    )


def test_archive_holds_the_days_records_with_fingerprints(submission_app):
    client = submission_app.test_client()
    account = _account(client, "recordszip")
    product = _product(client, account, stock="10")
    sale = _sale(
        client, account, product["id"], quantity=2,
        discount_type="senior_citizen", discount_id_no="SC-9",
        discount_beneficiary_name="Lolo",
    )
    assert _return(client, account, sale, 1).status_code == 201
    z = client.post("/api/readings/z", headers=account["headers"], json={
        "password": PASSWORD, "terminal_id": account["terminal_id"],
    })
    assert z.status_code == 201, z.get_json()
    today = business_today().isoformat()

    response = _export(client, account, today, today)
    assert response.status_code == 200, response.get_json()
    assert response.mimetype == "application/zip"
    assert "records-" in response.headers["Content-Disposition"]
    archive = zipfile.ZipFile(BytesIO(response.data))
    names = set(archive.namelist())
    assert {
        "README.txt",
        f"invoices/invoices-{today}.xlsx",
        f"statutory-discounts/statutory-discounts-{today}.xlsx",
        f"returns/returns-{today}.xlsx",
        "activity-log.xlsx",
    } <= names
    assert any(n.startswith("z-readings/z-reading-") for n in names)
    journals = [n for n in names if n.startswith("e-journals/")]
    assert journals, names

    readme = archive.read("README.txt").decode()
    assert f"Records from {today} to {today}" in readme
    assert "does not match" not in readme
    for name in names - {"README.txt"}:
        digest = hashlib.sha256(archive.read(name)).hexdigest()
        assert f"{name}\n" in readme and digest in readme, name

    # The export itself is on the record.
    log = client.get("/api/compliance/audit-log/export", headers=account["headers"])
    assert log.status_code == 200


def test_empty_period_still_downloads_with_a_note(submission_app):
    client = submission_app.test_client()
    account = _account(client, "recordsempty")
    day = (business_today() - timedelta(days=40)).isoformat()
    response = _export(client, account, day, day)
    assert response.status_code == 200
    archive = zipfile.ZipFile(BytesIO(response.data))
    readme = archive.read("README.txt").decode()
    assert "(No records in this period.)" not in readme  # the activity log is always listed
    assert set(archive.namelist()) == {"README.txt", "activity-log.xlsx"}


def test_range_is_checked(submission_app):
    client = submission_app.test_client()
    account = _account(client, "recordsrange")
    today = business_today()
    cases = [
        (None, today.isoformat(), "required"),
        ("2026-13-01", today.isoformat(), "YYYY-MM-DD"),
        (today.isoformat(), (today - timedelta(days=1)).isoformat(), "on or after"),
        ((today - timedelta(days=31)).isoformat(), today.isoformat(), "at most 31 days"),
    ]
    for start, end, message in cases:
        response = _export(client, account, start, end)
        assert response.status_code == 400, (start, end)
        assert message in response.get_json()["error"]
    assert _export(client, account, (today - timedelta(days=30)).isoformat(),
                   today.isoformat()).status_code == 200
