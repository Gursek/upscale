"""X and Z readings per terminal: each machine closes its own day."""

from datetime import timedelta

from models.db import db
from models.ejournal import ZReading
from services.business_time import business_today
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    PASSWORD,
    _account,
    _payload,
    _product,
    submission_app,
)
from tests.test_terminal_numbering import _second_terminal, _sell


def _z(client, account, **body):
    return client.post("/api/readings/z", headers=account["headers"], json={
        "password": PASSWORD, **body,
    })


def test_z_reading_closes_only_its_own_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "zpertill")
    till2 = _second_terminal(client, till1)
    product = _product(client, till1)
    _sell(client, till1, product["id"])
    _sell(client, till2, product["id"])
    _sell(client, till2, product["id"])

    first = _z(client, till1, terminal_id=till1["terminal_id"])
    assert first.status_code == 201, first.get_json()
    body = first.get_json()
    assert body["terminal_code"] == "POS-001"
    assert body["z_counter"] == 1
    assert body["transaction_count"] == 1
    assert body["total_sales"] == 25.0
    assert (body["starting_invoice_no"], body["ending_invoice_no"]) == ("000001", "000001")

    blocked = client.post(
        "/api/invoices/", headers=till1["headers"], json=_payload(till1, product["id"])
    )
    assert blocked.status_code == 409
    assert "this terminal" in blocked.get_json()["error"]
    _sell(client, till2, product["id"])  # the other till keeps selling

    again = _z(client, till1, terminal_id=till1["terminal_id"])
    assert again.status_code == 409

    second = _z(client, till2, terminal_id=till2["terminal_id"])
    assert second.status_code == 201, second.get_json()
    body = second.get_json()
    assert body["terminal_code"] == "POS-002"
    assert body["z_counter"] == 1
    assert body["transaction_count"] == 3
    assert body["total_sales"] == 75.0
    assert body["net_total"] == 75.0


def test_terminal_choice_is_required_only_with_several_terminals(submission_app):
    client = submission_app.test_client()
    account = _account(client, "choosetill")

    single = client.post("/api/readings/x", headers=account["headers"], json={})
    assert single.status_code == 201, single.get_json()
    assert single.get_json()["terminal_id"] == account["terminal_id"]

    second = _second_terminal(client, account)
    unsure = client.post("/api/readings/x", headers=account["headers"], json={})
    assert unsure.status_code == 400
    assert unsure.get_json()["code"] == "TERMINAL_REQUIRED"
    assert _z(client, account).status_code == 400

    # A chosen terminal is enough; its branch comes with it.
    chosen = client.post("/api/readings/x", headers=account["headers"], json={
        "terminal_id": second["terminal_id"],
    })
    assert chosen.status_code == 201, chosen.get_json()
    assert chosen.get_json()["terminal_code"] == "POS-002"

    listed = client.get(
        f"/api/readings/x?terminal_id={second['terminal_id']}", headers=account["headers"]
    ).get_json()
    assert [r["terminal_code"] for r in listed] == ["POS-002"]


def test_z_counter_and_grand_total_run_per_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "grandtotal")
    till2 = _second_terminal(client, till1)
    product = _product(client, till1)
    with submission_app.app_context():
        from models.user import User

        cutoff = db.session.get(User, till1["user_id"]).business_day_cutoff
    yesterday = (business_today(cutoff) - timedelta(days=1)).isoformat()

    assert _z(client, till1, terminal_id=till1["terminal_id"], date=yesterday).status_code == 201
    _sell(client, till1, product["id"])
    _sell(client, till2, product["id"])

    today1 = _z(client, till1, terminal_id=till1["terminal_id"]).get_json()
    today2 = _z(client, till2, terminal_id=till2["terminal_id"]).get_json()
    assert (today1["z_counter"], today1["accumulated_grand_total"]) == (2, 25.0)
    assert (today2["z_counter"], today2["accumulated_grand_total"]) == (1, 25.0)


def test_void_is_blocked_only_on_the_closed_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "voidtill")
    till2 = _second_terminal(client, till1)
    product = _product(client, till1)
    sale1 = _sell(client, till1, product["id"])
    sale2 = _sell(client, till2, product["id"])

    assert _z(client, till1, terminal_id=till1["terminal_id"]).status_code == 201

    closed = client.post(
        f"/api/invoices/{sale1['id']}/void", headers=till1["headers"],
        json={"reason": "Wrong item", "password": PASSWORD},
    )
    assert closed.status_code == 409
    still_open = client.post(
        f"/api/invoices/{sale2['id']}/void", headers=till1["headers"],
        json={"reason": "Wrong item", "password": PASSWORD},
    )
    assert still_open.status_code == 200, still_open.get_json()


def test_branch_wide_z_from_before_still_closes_every_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "legacyz")
    till2 = _second_terminal(client, till1)
    product = _product(client, till1)
    with submission_app.app_context():
        from models.user import User

        cutoff = db.session.get(User, till1["user_id"]).business_day_cutoff
        db.session.add(ZReading(
            user_id=till1["user_id"],
            organization_id=till1["organization_id"],
            branch_id=till1["branch_id"],
            terminal_id=None,
            business_date=business_today(cutoff),
        ))
        db.session.commit()

    blocked = client.post(
        "/api/invoices/", headers=till2["headers"], json=_payload(till2, product["id"])
    )
    assert blocked.status_code == 409
    assert _z(client, till2, terminal_id=till2["terminal_id"]).status_code == 409
