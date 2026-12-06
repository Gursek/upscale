"""Per-terminal invoice series: each machine numbers its own invoices."""

import json

from models.db import db
from models.invoice import Invoice
from models.machine_registration import MachineRegistration
from models.terminal import Terminal
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    _account,
    _payload,
    _product,
    submission_app,
)


def _second_terminal(client, account, code="POS-002"):
    created = client.post("/api/terminals/", headers=account["headers"], json={
        "branch_id": account["branch_id"],
        "code": code,
        "name": "Counter 2",
    })
    assert created.status_code == 201, created.get_json()
    terminal = created.get_json()
    shift = client.post("/api/cashier-shifts/open", headers=account["headers"], json={
        "branch_id": account["branch_id"],
        "terminal_id": terminal["id"],
        "opening_cash": "100.00",
    })
    assert shift.status_code == 201, shift.get_json()
    return {**account, "terminal_id": terminal["id"], "shift_id": shift.get_json()["id"]}


def _sell(client, account, product_id):
    response = client.post(
        "/api/invoices/", headers=account["headers"], json=_payload(account, product_id)
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def test_each_terminal_numbers_its_own_invoices(submission_app):
    client = submission_app.test_client()
    first = _account(client, "twotills")
    second = _second_terminal(client, first)
    product = _product(client, first)

    a1 = _sell(client, first, product["id"])
    b1 = _sell(client, second, product["id"])
    a2 = _sell(client, first, product["id"])

    assert (a1["invoice_number"], a2["invoice_number"]) == ("000001", "000002")
    assert b1["invoice_number"] == "000001"
    assert a1["display_invoice_number"] == "00-000001"
    assert a1["terminal_code"] == "POS-001"
    assert b1["terminal_code"] == "POS-002"
    assert b1["seller"]["terminal_code"] == "POS-002"

    with submission_app.app_context():
        positions = {
            t.code: t.last_invoice_number
            for t in Terminal.query.filter_by(organization_id=first["organization_id"])
        }
    assert positions == {"POS-001": 2, "POS-002": 1}


def test_series_rolls_over_to_the_next_reset_counter(submission_app):
    client = submission_app.test_client()
    account = _account(client, "rollover")
    product = _product(client, account)
    first = _sell(client, account, product["id"])

    with submission_app.app_context():
        terminal = db.session.get(Terminal, account["terminal_id"])
        terminal.last_invoice_number = 999999
        db.session.commit()

    rolled = _sell(client, account, product["id"])
    assert rolled["invoice_number"] == first["invoice_number"] == "000001"
    assert rolled["reset_counter"] == 1
    assert rolled["display_invoice_number"] == "01-000001"
    assert rolled["seller"]["reset_counter"] == 1

    with submission_app.app_context():
        terminal = db.session.get(Terminal, account["terminal_id"])
        assert (terminal.invoice_reset_counter, terminal.last_invoice_number) == (1, 1)
        stored = db.session.get(Invoice, rolled["id"])
        assert stored.reset_counter == 1

    reading = client.post("/api/readings/x", headers=account["headers"], json={
        "branch_id": account["branch_id"],
    })
    assert reading.status_code == 201, reading.get_json()
    assert reading.get_json()["reset_counter"] == 1


def test_active_machine_registration_supplies_min_and_ptu(submission_app):
    client = submission_app.test_client()
    account = _account(client, "registered")
    product = _product(client, account)

    with submission_app.app_context():
        registration = MachineRegistration.query.filter_by(
            terminal_id=account["terminal_id"]
        ).one()
        registration.status = "active"
        registration.machine_identifier = "MIN-TILL-1"
        registration.registration_number = "PTU-0001"
        db.session.commit()

    invoice = _sell(client, account, product["id"])
    assert invoice["seller"]["machine_identification_number"] == "MIN-TILL-1"
    assert invoice["seller"]["ptu_number"] == "PTU-0001"

    receipt = client.get(
        f"/api/invoices/{invoice['id']}/print", headers=account["headers"]
    )
    assert receipt.status_code == 200
    page = receipt.get_data(as_text=True)
    assert "MIN-TILL-1" in page
    assert "Terminal: POS-001" in page
    assert "00-000001" in page


def test_readiness_lists_each_terminal_position(submission_app):
    client = submission_app.test_client()
    account = _account(client, "readiness")
    _second_terminal(client, account)
    product = _product(client, account)
    _sell(client, account, product["id"])

    response = client.get("/api/compliance/readiness", headers=account["headers"])
    assert response.status_code == 200, response.get_json()
    terminals = {t["code"]: t for t in response.get_json()["terminals"]}
    assert terminals["POS-001"]["last_invoice_number"] == "000001"
    assert terminals["POS-002"]["last_invoice_number"] == "000000"


def test_invoice_rows_store_the_series_key(submission_app):
    client = submission_app.test_client()
    account = _account(client, "serieskey")
    product = _product(client, account)
    invoice = _sell(client, account, product["id"])
    with submission_app.app_context():
        stored = db.session.get(Invoice, invoice["id"])
        assert (stored.terminal_id, stored.reset_counter, stored.invoice_number) == (
            account["terminal_id"], 0, "000001"
        )
        assert stored.register_label == "POS-001 00-000001"
        assert json.loads(stored.seller_snapshot_json)["terminal_name"]
