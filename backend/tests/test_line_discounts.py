"""Statutory discounts apply only to the lines that qualify."""

from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    _account,
    _payload,
    _product,
    submission_app,
)
from tests.test_returns import _invoice_detail
from models.db import db  # noqa: E402
from models.invoice import InvoiceItem  # noqa: E402
from services.discounts import NoEligibleItemsError, compute_line_discounts  # noqa: E402

SENIOR = {
    "discount_type": "senior_citizen",
    "discount_id_no": "SC-1",
    "discount_beneficiary_name": "Lola",
}


def _excluded_product(client, account, price="40.00"):
    response = client.post("/api/products/", headers=account["headers"], json={
        "name": "Excluded item",
        "category": "retail",
        "pricing_type": "fixed",
        "price": price,
        "stock_quantity": "10",
        "unit": "pcs",
        "statutory_discount_eligible": False,
    })
    assert response.status_code == 201, response.get_json()
    assert response.get_json()["statutory_discount_eligible"] is False
    return response.get_json()


def _mixed_sale(client, account, eligible_id, excluded_id, **changes):
    payload = _payload(account, eligible_id, **SENIOR, **changes)
    payload["items"] = [
        {"product_id": eligible_id, "quantity": 4},   # PHP 100
        {"product_id": excluded_id, "quantity": 1},   # PHP 40
    ]
    payload["cash_tendered"] = "1000.00"
    return client.post("/api/invoices/", headers=account["headers"], json=payload)


def _return_lines(client, account, invoice, lines):
    return client.post("/api/returns/", headers=account["headers"], json={
        "invoice_id": invoice["id"],
        "reason": "Customer changed mind",
        "lines": [
            {"invoice_item_id": item_id, "quantity": qty, "restock": True}
            for item_id, qty in lines
        ],
        "paid_from": "drawer",
        "cashier_shift_id": account["shift_id"],
    })


def test_line_shares_split_the_discount_to_the_cent():
    lines = [
        {"line_total": Decimal("33.33"), "tax_line_classification": "sspt", "eligible": True},
        {"line_total": Decimal("33.33"), "tax_line_classification": "sspt", "eligible": True},
        {"line_total": Decimal("33.34"), "tax_line_classification": "sspt", "eligible": True},
        {"line_total": Decimal("50.00"), "tax_line_classification": "sspt", "eligible": False},
    ]
    result = compute_line_discounts("solo_parent", lines)
    assert result["discount_amount"] == Decimal("10.00")
    assert result["discount_base"] == Decimal("100.00")
    assert sum(result["line_deductions"]) == result["total_deduction"]
    assert result["line_deductions"][3] == Decimal("0.00")

    vat = compute_line_discounts("pwd", [
        {"line_total": Decimal("112.00"), "tax_line_classification": "vatable", "eligible": True},
        {"line_total": Decimal("50.00"), "tax_line_classification": "vatable", "eligible": False},
    ])
    assert (vat["discount_amount"], vat["vat_deduction"]) == (Decimal("20.00"), Decimal("12.00"))
    assert vat["line_deductions"] == [Decimal("32.00"), Decimal("0.00")]

    with pytest.raises(NoEligibleItemsError):
        compute_line_discounts("naac", lines[3:])
    assert compute_line_discounts(None, lines[3:])["line_deductions"] == [Decimal("0.00")]


def test_discount_skips_excluded_lines_and_receipt_marks_the_rest(submission_app):
    client = submission_app.test_client()
    account = _account(client, "linediscount")
    eligible = _product(client, account)
    assert eligible["statutory_discount_eligible"] is True
    excluded = _excluded_product(client, account)

    response = _mixed_sale(client, account, eligible["id"], excluded["id"])
    assert response.status_code == 201, response.get_json()
    sale = response.get_json()
    assert sale["subtotal"] == 140.0
    assert sale["discount_base"] == 100.0
    assert sale["discount_amount"] == 20.0
    assert sale["total_amount"] == 120.0
    by_product = {item["product_id"]: item for item in sale["items"]}
    assert by_product[eligible["id"]]["statutory_discount_eligible"] is True
    assert by_product[eligible["id"]]["discount_deduction"] == 20.0
    assert by_product[excluded["id"]]["statutory_discount_eligible"] is False
    assert by_product[excluded["id"]]["discount_deduction"] == 0.0

    html = client.get(f"/api/invoices/{sale['id']}/print", headers=account["headers"]).get_data(as_text=True)
    assert "Replay-safe product *" in html
    assert "Excluded item *" not in html
    assert "Discount-Eligible Sales" in html and "PHP 100.00" in html
    assert "Item qualifies for the discount" in html

    # Unticking the product later does not change the sale already made.
    changed = client.put(f"/api/products/{eligible['id']}", headers=account["headers"],
                         json={"statutory_discount_eligible": False})
    assert changed.status_code == 200, changed.get_json()
    assert changed.get_json()["statutory_discount_eligible"] is False
    assert _invoice_detail(client, account, sale["id"])["discount_amount"] == 20.0


def test_sale_with_no_qualifying_items_is_refused(submission_app):
    client = submission_app.test_client()
    account = _account(client, "noeligible")
    excluded = _excluded_product(client, account)
    payload = _payload(account, excluded["id"], **SENIOR)
    response = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert response.status_code == 400
    assert "qualify" in response.get_json()["error"]


def test_product_flag_must_be_a_boolean(submission_app):
    client = submission_app.test_client()
    account = _account(client, "flagcheck")
    product = _product(client, account)
    bad = client.put(f"/api/products/{product['id']}", headers=account["headers"],
                     json={"statutory_discount_eligible": "no"})
    assert bad.status_code == 400
    assert "statutory_discount_eligible" in bad.get_json()["error"]


def test_returns_refund_each_lines_own_share(submission_app):
    client = submission_app.test_client()
    account = _account(client, "linereturn")
    eligible = _product(client, account)
    excluded = _excluded_product(client, account)
    sale = _mixed_sale(client, account, eligible["id"], excluded["id"]).get_json()
    by_product = {item["product_id"]: item for item in sale["items"]}

    # The excluded item was paid in full, so it is refunded in full.
    full = _return_lines(client, account, sale, [(by_product[excluded["id"]]["id"], 1)])
    assert full.status_code == 201, full.get_json()
    assert full.get_json()["refund_amount"] == 40.0
    assert full.get_json()["discount_amount"] == 0.0

    one = _return_lines(client, account, sale, [(by_product[eligible["id"]]["id"], 1)]).get_json()
    assert one["refund_amount"] == 20.0  # 25 less its 5.00 share of the discount
    rest = _return_lines(client, account, sale, [(by_product[eligible["id"]]["id"], 3)]).get_json()
    assert rest["refund_amount"] == 60.0
    assert round(full.get_json()["refund_amount"] + one["refund_amount"] + rest["refund_amount"], 2) \
        == sale["total_amount"]


def test_older_invoices_without_line_shares_refund_by_ratio(submission_app):
    client = submission_app.test_client()
    account = _account(client, "legacyreturn")
    eligible = _product(client, account)
    excluded = _excluded_product(client, account)
    sale = _mixed_sale(client, account, eligible["id"], excluded["id"]).get_json()
    with submission_app.app_context():
        for item in InvoiceItem.query.filter_by(invoice_id=sale["id"]).all():
            item.discount_deduction = None
            item.statutory_discount_eligible = None
        db.session.commit()
    excluded_item = next(i for i in sale["items"] if i["product_id"] == excluded["id"])

    refund = _return_lines(client, account, sale, [(excluded_item["id"], 1)]).get_json()
    assert refund["refund_amount"] == round(40.0 * 120.0 / 140.0, 2)

    html = client.get(f"/api/invoices/{sale['id']}/print", headers=account["headers"]).get_data(as_text=True)
    assert " *" not in html.split("<tbody>")[1].split("</tbody>")[0]


def test_sales_book_lists_eligible_sales_and_vat_deduction(submission_app):
    client = submission_app.test_client()
    account = _account(client, "salesbook")
    eligible = _product(client, account)
    excluded = _excluded_product(client, account)
    sale = _mixed_sale(client, account, eligible["id"], excluded["id"]).get_json()

    response = client.get(
        f"/api/readings/statutory-discounts/export?branch_id={account['branch_id']}",
        headers=account["headers"],
    )
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.data))["Senior Citizen"]
    headers = [cell.value for cell in sheet[4]]
    assert headers == [
        "Invoice No.", "Date/Time", "Beneficiary", "TIN", "ID No.", "Gross Sales",
        "Eligible Sales", "Discount", "VAT Deduction", "Net Sales", "Status",
    ]
    row = [cell.value for cell in sheet[5]]
    assert row[5:10] == [140.0, 100.0, 20.0, 0.0, sale["total_amount"]]
