"""Numbered void slips, returns and refunds."""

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
from services.permissions import has_permission  # noqa: E402


def _sale(client, account, product_id, quantity=1, **changes):
    payload = _payload(account, product_id, **changes)
    payload["items"] = [{"product_id": product_id, "quantity": quantity}]
    payload["cash_tendered"] = "1000.00"
    response = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _stock(app, account, product_id):
    with app.app_context():
        return float(BranchProduct.query.filter_by(
            organization_id=account["organization_id"],
            branch_id=account["branch_id"],
            product_id=product_id,
        ).one().stock_quantity)


def _void(client, account, invoice_id):
    return client.post(
        f"/api/invoices/{invoice_id}/void", headers=account["headers"],
        json={"reason": "Rang up twice"},
    )


def _return(client, account, invoice, quantity, **body):
    item = invoice["items"][0]
    payload = {
        "invoice_id": invoice["id"],
        "reason": "Customer changed mind",
        "lines": [{"invoice_item_id": item["id"], "quantity": quantity, "restock": True}],
        "paid_from": "drawer",
        "cashier_shift_id": account["shift_id"],
    }
    payload.update(body)
    return client.post("/api/returns/", headers=account["headers"], json=payload)


def _invoice_detail(client, account, invoice_id):
    response = client.get(f"/api/invoices/{invoice_id}", headers=account["headers"])
    assert response.status_code == 200
    return response.get_json()


def test_void_issues_numbered_slip_in_terminal_series(submission_app):
    client = submission_app.test_client()
    account = _account(client, "voidslip")
    product = _product(client, account)
    first = _sale(client, account, product["id"])
    second = _sale(client, account, product["id"])

    voided = _void(client, account, first["id"])
    assert voided.status_code == 200, voided.get_json()
    slip = voided.get_json()["void_document"]
    assert slip["display_void_number"] == "00-000001"
    assert slip["terminal_code"] == "POS-001"
    assert slip["amount"] == 25.0
    assert _void(client, account, second["id"]).get_json()["void_document"][
        "display_void_number"
    ] == "00-000002"

    detail = _invoice_detail(client, account, first["id"])
    assert detail["void_document"]["void_number"] == "000001"

    page = client.get(
        f"/api/invoices/{first['id']}/void-slip", headers=account["headers"]
    ).get_data(as_text=True)
    assert "VOID SLIP" in page and "00-000001" in page
    assert "NOT VALID FOR CLAIM OF INPUT TAX" in page
    assert "POS-001 00-000001" in page  # the voided invoice


def test_partial_returns_refund_restock_and_stop_at_quantity_sold(submission_app):
    client = submission_app.test_client()
    account = _account(client, "partialreturn")
    product = _product(client, account, stock="10")
    sale = _sale(client, account, product["id"], quantity=3)
    assert _stock(submission_app, account, product["id"]) == 7.0

    first = _return(client, account, sale, 1)
    assert first.status_code == 201, first.get_json()
    slip = first.get_json()
    assert slip["display_return_number"] == "00-000001"
    assert slip["refund_amount"] == 25.0
    assert slip["paid_from"] == "drawer"
    assert slip["invoice_register_label"] == "POS-001 00-000001"
    assert _stock(submission_app, account, product["id"]) == 8.0

    too_many = _return(client, account, sale, 3)
    assert too_many.status_code == 400
    assert "can still be returned" in too_many.get_json()["error"]

    # Spoiled: refunded but not put back on the shelf.
    rest = _return(client, account, sale, 2, lines=[{
        "invoice_item_id": sale["items"][0]["id"], "quantity": 2, "restock": False,
    }])
    assert rest.status_code == 201, rest.get_json()
    assert rest.get_json()["display_return_number"] == "00-000002"
    assert rest.get_json()["lines"][0]["restocked"] is False
    assert _stock(submission_app, account, product["id"]) == 8.0

    detail = _invoice_detail(client, account, sale["id"])
    assert detail["items"][0]["returned_quantity"] == 3.0
    assert detail["refunded_total"] == 75.0
    assert [r["return_number"] for r in detail["returns"]] == ["000001", "000002"]

    assert _return(client, account, sale, 1).status_code == 400
    assert _void(client, account, sale["id"]).status_code == 409

    shift = client.get("/api/cashier-shifts/", headers=account["headers"]).get_json()
    mine = next(s for s in (shift if isinstance(shift, list) else shift.get("items", []))
                if s["id"] == account["shift_id"])
    assert mine["drawer_payouts"] == 75.0


def test_discounted_sale_refunds_what_was_paid(submission_app):
    client = submission_app.test_client()
    account = _account(client, "discountreturn")
    product = _product(client, account, stock="10")
    sale = _sale(
        client, account, product["id"], quantity=4,
        discount_type="senior_citizen", discount_id_no="SC-1",
        discount_beneficiary_name="Lola",
    )
    paid = sale["total_amount"]
    assert paid < sale["subtotal"]

    one = _return(client, account, sale, 1).get_json()
    assert one["gross_amount"] == 25.0
    assert one["refund_amount"] == round(25.0 * paid / sale["subtotal"], 2)
    assert one["discount_amount"] == round(25.0 - one["refund_amount"], 2)

    rest = _return(client, account, sale, 3).get_json()
    assert round(one["refund_amount"] + rest["refund_amount"], 2) == paid
    for field in ("sspt_sales", "percentage_tax_amount", "vat_exempt_sales"):
        assert round(one[field] + rest[field], 2) == sale[field]


def test_drawer_refund_is_capped_and_separate_fund_needs_a_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "refundcap")
    product = _product(client, till1, stock="20")
    sale = _sale(client, till1, product["id"], quantity=10)  # PHP 250
    till2 = _second_terminal(client, till1)                  # drawer: PHP 100

    capped = _return(client, till2, sale, 10)
    assert capped.status_code == 409
    assert "separate fund" in capped.get_json()["error"]

    unsure = _return(client, till1, sale, 10, paid_from="separate",
                     payment_method="gcash", cashier_shift_id=None)
    assert unsure.status_code == 400
    assert "terminal" in unsure.get_json()["error"]

    done = _return(client, till1, sale, 10, paid_from="separate", payment_method="gcash",
                   cashier_shift_id=None, terminal_id=till2["terminal_id"])
    assert done.status_code == 201, done.get_json()
    body = done.get_json()
    assert (body["terminal_code"], body["payment_method"], body["cashier_shift_id"]) == (
        "POS-002", "gcash", None
    )


def test_return_after_the_sale_day_is_closed_lands_on_an_open_terminal(submission_app):
    client = submission_app.test_client()
    till1 = _account(client, "closedreturn")
    product = _product(client, till1)
    sale = _sale(client, till1, product["id"], quantity=2)
    till2 = _second_terminal(client, till1)

    z = client.post("/api/readings/z", headers=till1["headers"], json={
        "password": PASSWORD, "terminal_id": till1["terminal_id"],
    })
    assert z.status_code == 201
    blocked = _return(client, till1, sale, 1)
    assert blocked.status_code == 409
    assert "Z-Reading" in blocked.get_json()["error"]

    moved = _return(client, till2, sale, 1)
    assert moved.status_code == 201, moved.get_json()
    assert moved.get_json()["terminal_code"] == "POS-002"


def test_readings_report_void_and_return_slips(submission_app):
    client = submission_app.test_client()
    account = _account(client, "readingdocs")
    product = _product(client, account, stock="10")
    sale = _sale(client, account, product["id"], quantity=2)
    other = _sale(client, account, product["id"])
    assert _void(client, account, other["id"]).status_code == 200
    assert _return(client, account, sale, 1).status_code == 201

    reading = client.post("/api/readings/x", headers=account["headers"], json={}).get_json()
    assert reading["void_amount"] == 25.0
    assert (reading["starting_void_no"], reading["ending_void_no"]) == ("00-000001", "00-000001")
    assert reading["return_count"] == 1
    assert reading["return_amount"] == 25.0
    assert reading["starting_return_no"] == "00-000001"
    assert reading["net_sales_after_returns"] == reading["total_sales"] - 25.0

    journal = client.get(
        f"/api/readings/ejournal/export?date={reading['shift_date']}",
        headers=account["headers"],
    ).get_data(as_text=True)
    assert "[RETURN]" in journal and "Void slip POS-001 00-000001" in journal

    report = client.get(
        f"/api/returns/export?date={reading['shift_date']}", headers=account["headers"]
    )
    assert report.status_code == 200
    listed = client.get(
        f"/api/returns/?invoice_id={sale['id']}", headers=account["headers"]
    ).get_json()
    assert [r["display_return_number"] for r in listed] == ["00-000001"]
    printed = client.get(
        f"/api/returns/{listed[0]['id']}/print", headers=account["headers"]
    ).get_data(as_text=True)
    assert "RETURN SLIP" in printed and "NOT VALID FOR CLAIM OF INPUT TAX" in printed


def test_only_managers_and_owner_may_process_returns():
    for role, allowed in (("owner", True), ("manager", True), ("cashier", False),
                          ("stock_counter", False), ("auditor", False)):
        membership = SimpleNamespace(role=role, module_grants=None)
        assert has_permission(membership, "sales.return") is allowed, role


def test_voided_sale_cannot_be_returned(submission_app):
    client = submission_app.test_client()
    account = _account(client, "voidthenreturn")
    product = _product(client, account)
    sale = _sale(client, account, product["id"])
    assert _void(client, account, sale["id"]).status_code == 200
    assert _return(client, account, sale, 1).status_code == 409
