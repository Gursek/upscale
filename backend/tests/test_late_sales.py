"""Offline sales that arrive after their shift or terminal day has closed."""

import json
from types import SimpleNamespace

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    PASSWORD,
    _account,
    _payload,
    _product,
    submission_app,
)
from tests.test_terminal_numbering import _second_terminal
from models.branch_product import BranchProduct  # noqa: E402
from models.db import db  # noqa: E402
from models.ejournal import EJournalEntry  # noqa: E402
from services.permissions import has_permission  # noqa: E402


def _close_shift(client, account, counted="125.00"):
    response = client.post(
        f"/api/cashier-shifts/{account['shift_id']}/close", headers=account["headers"],
        json={"branch_id": account["branch_id"], "counted_cash": counted},
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _z(client, account):
    response = client.post("/api/readings/z", headers=account["headers"], json={
        "password": PASSWORD, "terminal_id": account["terminal_id"],
    })
    assert response.status_code == 201, response.get_json()


def _submit(client, account, payload):
    return client.post("/api/late-sales/", headers=account["headers"], json=payload)


def _stock(app, account, product_id):
    with app.app_context():
        return float(BranchProduct.query.filter_by(
            branch_id=account["branch_id"], product_id=product_id
        ).one().stock_quantity)


def _shift(client, account, shift_id):
    response = client.get(
        f"/api/cashier-shifts/{shift_id}?branch_id={account['branch_id']}",
        headers=account["headers"],
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_sale_after_its_shift_closed_is_handed_over_and_recorded_late(submission_app):
    client = submission_app.test_client()
    account = _account(client, "lateshift")
    product = _product(client, account, stock="10")
    payload = _payload(account, product["id"])  # rung up offline, PHP 25 cash
    # The drawer held the PHP 25 when it was counted: opening 100 + 25.
    _close_shift(client, account, counted="125.00")

    refused = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert refused.status_code == 409
    assert refused.get_json()["code"] == "CASHIER_SHIFT_CLOSED"

    handed = _submit(client, account, payload)
    assert handed.status_code == 201, handed.get_json()
    late = handed.get_json()
    assert late["status"] == "pending" and late["refusal_code"] == "CASHIER_SHIFT_CLOSED"
    assert late["estimated_total"] == 25.0 and late["items"][0]["name"] == product["name"]
    # Retrying the hand-over is safe; reusing the id for another sale is not.
    assert _submit(client, account, payload).get_json()["id"] == late["id"]
    other = {**payload, "items": [{"product_id": product["id"], "quantity": 2}]}
    assert _submit(client, account, other).status_code == 409

    listed = client.get("/api/late-sales/", headers=account["headers"]).get_json()
    assert [row["id"] for row in listed] == [late["id"]]

    recorded = client.post(
        f"/api/late-sales/{late['id']}/record", headers=account["headers"], json={}
    )
    assert recorded.status_code == 201, recorded.get_json()
    invoice = recorded.get_json()["invoice"]
    assert invoice["terminal_code"] == "POS-001"
    assert invoice["cashier_shift_id"] == account["shift_id"]
    assert invoice["client_transaction_id"] == payload["client_transaction_id"]
    assert recorded.get_json()["late_sale"]["status"] == "recorded"
    assert _stock(submission_app, account, product["id"]) == 9.0

    # The closed shift's figures stay as counted; the reconciliation adds the sale.
    shift = _shift(client, account, account["shift_id"])
    assert shift["expected_cash"] == 100.0
    assert shift["reconciliation"]["reconciled_expected_cash"] == 125.0
    assert shift["reconciliation"]["reconciled_cash_variance"] == 0.0

    detail = client.get(f"/api/invoices/{invoice['id']}", headers=account["headers"]).get_json()
    assert detail["late_entry"]["late_sale_id"] == late["id"]
    with submission_app.app_context():
        entry = EJournalEntry.query.filter_by(entry_type="invoice", reference_id=invoice["id"]).one()
        assert json.loads(entry.snapshot_json)["late_entry"]["original_terminal_code"] == "POS-001"

    # Once recorded: no second invoice, and the device's retry finds the invoice.
    again = client.post(f"/api/late-sales/{late['id']}/record", headers=account["headers"], json={})
    assert again.status_code == 409
    replay = _submit(client, account, payload)
    assert replay.status_code == 200 and replay.get_json()["status"] == "already_recorded"


def test_sale_after_the_terminal_day_closed_goes_on_another_open_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "lateday")
    product = _product(client, till1, stock="10")
    till2 = _second_terminal(client, till1)
    payload = _payload(till1, product["id"])
    _z(client, till1)

    refused = client.post("/api/invoices/", headers=till1["headers"], json=payload)
    assert refused.status_code == 409
    assert refused.get_json()["code"] == "TERMINAL_DAY_CLOSED"
    late = _submit(client, till1, payload).get_json()
    assert late["refusal_code"] == "TERMINAL_DAY_CLOSED"

    url = f"/api/late-sales/{late['id']}/record"
    still_open = client.post(url, headers=till1["headers"], json={})
    assert still_open.status_code == 409
    assert still_open.get_json()["code"] == "ORIGINAL_SHIFT_OPEN"

    _close_shift(client, till1)
    needs_choice = client.post(url, headers=till1["headers"], json={})
    assert needs_choice.status_code == 409
    assert needs_choice.get_json()["code"] == "TERMINAL_DAY_CLOSED"
    closed_too = client.post(url, headers=till1["headers"], json={"terminal_id": till1["terminal_id"]})
    assert closed_too.status_code == 409

    moved = client.post(url, headers=till1["headers"], json={"terminal_id": till2["terminal_id"]})
    assert moved.status_code == 201, moved.get_json()
    invoice = moved.get_json()["invoice"]
    assert invoice["terminal_code"] == "POS-002"
    assert invoice["cashier_shift_id"] is None  # a shift belongs to its own terminal
    # The cash is in POS-001's drawer, so its shift is the one reconciled.
    shift = _shift(client, till1, till1["shift_id"])
    assert shift["reconciliation"]["post_close_adjustment_total"] == 25.0
    assert _shift(client, till2, till2["shift_id"])["reconciliation"]["adjustment_count"] == 0


def test_a_sale_that_can_still_sync_is_not_taken(submission_app):
    client = submission_app.test_client()
    account = _account(client, "stillopen")
    product = _product(client, account)
    response = _submit(client, account, _payload(account, product["id"]))
    assert response.status_code == 409
    assert response.get_json()["code"] == "SALE_CAN_SYNC"


def test_discard_needs_a_reason_and_leaves_stock_alone(submission_app):
    client = submission_app.test_client()
    account = _account(client, "latediscard")
    product = _product(client, account, stock="10")
    payload = _payload(account, product["id"])
    _close_shift(client, account)
    late = _submit(client, account, payload).get_json()

    url = f"/api/late-sales/{late['id']}/discard"
    assert client.post(url, headers=account["headers"], json={"reason": " "}).status_code == 400
    done = client.post(url, headers=account["headers"], json={"reason": "Customer returned it"})
    assert done.status_code == 200, done.get_json()
    assert done.get_json()["status"] == "discarded"
    assert done.get_json()["resolution_note"] == "Customer returned it"
    assert _stock(submission_app, account, product["id"]) == 10.0
    assert client.get("/api/late-sales/", headers=account["headers"]).get_json() == []
    assert client.post(
        f"/api/late-sales/{late['id']}/record", headers=account["headers"], json={}
    ).status_code == 409


def test_recording_reports_a_stock_problem_and_keeps_the_sale_pending(submission_app):
    client = submission_app.test_client()
    account = _account(client, "latestock")
    product = _product(client, account, stock="1")
    payload = _payload(account, product["id"])
    _close_shift(client, account)
    late = _submit(client, account, payload).get_json()
    with submission_app.app_context():
        BranchProduct.query.filter_by(product_id=product["id"]).one().stock_quantity = 0
        db.session.commit()

    response = client.post(f"/api/late-sales/{late['id']}/record", headers=account["headers"], json={})
    assert response.status_code == 400
    assert "Insufficient stock" in response.get_json()["error"]
    listed = client.get("/api/late-sales/", headers=account["headers"]).get_json()
    assert [row["status"] for row in listed] == ["pending"]


def test_only_managers_and_owner_resolve_late_sales():
    for role, allowed in (("owner", True), ("manager", True), ("cashier", False),
                          ("stock_counter", False), ("auditor", False)):
        membership = SimpleNamespace(role=role, module_grants=None)
        assert has_permission(membership, "sales.late") is allowed, role


def _set_stock(app, product_id, value):
    with app.app_context():
        BranchProduct.query.filter_by(product_id=product_id).one().stock_quantity = value
        db.session.commit()


def test_a_sale_the_server_refuses_goes_to_managers_and_can_join_its_open_shift(submission_app):
    client = submission_app.test_client()
    account = _account(client, "refusedstock")
    product = _product(client, account, stock="1")
    payload = _payload(account, product["id"])
    _set_stock(submission_app, product["id"], 0)  # sold out before the queued sale synced

    refused = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert refused.status_code == 400
    assert refused.get_json()["code"] == "SALE_REFUSED"

    handed = _submit(client, account, payload)
    assert handed.status_code == 201, handed.get_json()
    late = handed.get_json()
    assert late["refusal_code"] == "SALE_REFUSED"
    assert "Insufficient stock" in late["refusal_detail"]
    # The server's own check ran in a savepoint: nothing it did is kept.
    with submission_app.app_context():
        from models.invoice import Invoice
        assert Invoice.query.count() == 0
    assert _stock(submission_app, account, product["id"]) == 0.0

    # Shift still open: recording is allowed once the cause is fixed, and the
    # sale simply joins that shift, with no post-close adjustment.
    _set_stock(submission_app, product["id"], 5)
    recorded = client.post(f"/api/late-sales/{late['id']}/record", headers=account["headers"], json={})
    assert recorded.status_code == 201, recorded.get_json()
    invoice = recorded.get_json()["invoice"]
    assert invoice["cashier_shift_id"] == account["shift_id"]
    assert invoice["display_invoice_number"].endswith("000001")  # the check used no number
    assert _shift(client, account, account["shift_id"])["reconciliation"]["adjustment_count"] == 0
    assert _stock(submission_app, account, product["id"]) == 4.0


def test_a_malformed_tin_is_handed_over_and_can_only_be_discarded(submission_app):
    client = submission_app.test_client()
    account = _account(client, "refusedtin")
    product = _product(client, account)
    payload = _payload(account, product["id"], buyer_tin="12345")

    refused = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert refused.get_json()["code"] == "BUYER_TIN_INVALID"
    late = _submit(client, account, payload).get_json()
    assert late["refusal_code"] == "SALE_REFUSED" and "Buyer TIN" in late["refusal_detail"]

    url = f"/api/late-sales/{late['id']}"
    still_bad = client.post(f"{url}/record", headers=account["headers"], json={})
    assert still_bad.status_code == 400 and "Buyer TIN" in still_bad.get_json()["error"]
    done = client.post(f"{url}/discard", headers=account["headers"], json={"reason": "Re-rung with the right TIN"})
    assert done.status_code == 200
