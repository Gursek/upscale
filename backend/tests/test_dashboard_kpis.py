"""Today's figures on the Dashboard: voids, refunds, discounts and drawer cash."""

from datetime import timedelta

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    _account,
    _product,
    submission_app,
)
from tests.test_returns import _return, _sale, _void
from tests.test_staff_management import _create_staff, _login
from models.db import db  # noqa: E402
from models.invoice import Invoice  # noqa: E402


def _dashboard(client, headers):
    response = client.get("/api/dashboard/", headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_dashboard_counts_todays_voids_refunds_and_discounts(submission_app):
    client = submission_app.test_client()
    account = _account(client, "dashkpis")
    product = _product(client, account, stock="50")

    kept = _sale(client, account, product["id"], quantity=2)  # PHP 50
    voided = _sale(client, account, product["id"], quantity=1)  # PHP 25
    assert _void(client, account, voided["id"]).status_code == 200
    senior = _sale(
        client, account, product["id"], quantity=4,
        discount_type="senior_citizen", discount_id_no="SC-9", discount_beneficiary_name="Lola",
    )
    refund = _return(client, account, kept, 1).get_json()

    payload = _dashboard(client, account["headers"])

    assert payload["voids_today"] == {"count": 1, "amount": 25.0}
    assert payload["refunds_today"] == {"count": 1, "amount": refund["refund_amount"]}
    discounts = payload["discounts_today"]
    assert discounts["count"] == 1
    assert discounts["amount"] == senior["discount_amount"]
    assert [entry["label"] for entry in discounts["by_type"]] == ["SC 20%"]
    # Voided sales leave today's total; the void is counted on its own.
    assert payload["today_sales"] == round(kept["total_amount"] + senior["total_amount"], 2)
    assert payload["transaction_count"] == 2
    assert payload["yesterday_sales"] == 0.0
    assert payload["sales_series"][-1]["count"] == 2


def test_dashboard_reports_yesterdays_sales(submission_app):
    client = submission_app.test_client()
    account = _account(client, "dashyesterday")
    product = _product(client, account, stock="20")
    old = _sale(client, account, product["id"], quantity=2)
    with submission_app.app_context():
        invoice = db.session.get(Invoice, old["id"])
        invoice.date_time = invoice.date_time - timedelta(days=1)
        db.session.commit()
    _sale(client, account, product["id"], quantity=1)

    payload = _dashboard(client, account["headers"])

    assert payload["yesterday_sales"] == old["total_amount"]
    assert payload["transaction_count"] == 1


def test_drawer_cash_is_for_people_who_may_close_shifts(submission_app):
    client = submission_app.test_client()
    account = _account(client, "dashdrawer")
    product = _product(client, account, stock="20")
    _sale(client, account, product["id"], quantity=2)  # PHP 50 cash on a PHP 100 float

    owner_view = _dashboard(client, account["headers"])
    drawer = owner_view["drawer_cash"]
    assert drawer["total"] == 150.0
    assert len(drawer["open_shifts"]) == 1
    assert drawer["open_shifts"][0]["expected_cash"] == 150.0
    assert drawer["open_shifts"][0]["terminal_code"]

    created = _create_staff(client, account["headers"], "dashcashier", "cashier")
    assert created.status_code == 201, created.get_json()
    _, cashier_headers = _login(client, "dashcashier")
    cashier_view = _dashboard(client, cashier_headers)
    assert "drawer_cash" not in cashier_view
    assert cashier_view["today_sales"] == owner_view["today_sales"]
