from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app import create_app
from models.audit_log import AuditLog
from models.cashier_shift import CashierShift
from models.cashier_shift_adjustment import CashierShiftAdjustment
from models.db import db
from models.ejournal import EJournalEntry


PASSWORD = "Strong1!"


@pytest.fixture
def reconciliation_app(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "test")
    monkeypatch.setenv("AUTO_CREATE_DB", "false")
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "SECRET_KEY": "test-app-secret-that-is-at-least-32-bytes",
        "JWT_SECRET_KEY": "test-jwt-secret-that-is-at-least-32-bytes",
    })
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _setup_sale(client, label):
    registered = client.post("/api/auth/register", json={
        "email": f"{label}@example.invalid",
        "password": PASSWORD,
        "business_name": f"{label.title()} Store",
    })
    assert registered.status_code == 201, registered.get_json()
    body = registered.get_json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    terminal = client.get("/api/terminals/", headers=headers).get_json()[0]
    shift = client.post("/api/cashier-shifts/open", headers=headers, json={
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "opening_cash": "100.00",
    })
    assert shift.status_code == 201, shift.get_json()
    shift = shift.get_json()
    product = client.post("/api/products/", headers=headers, json={
        "name": "Reconciliation product",
        "category": "retail",
        "pricing_type": "fixed",
        "price": "25.00",
        "stock_quantity": "10",
        "unit": "pcs",
    })
    assert product.status_code == 201, product.get_json()
    product = product.get_json()
    invoice = client.post("/api/invoices/", headers=headers, json={
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "cashier_shift_id": shift["id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product["id"], "quantity": 1}],
        "cash_tendered": "50.00",
    })
    assert invoice.status_code == 201, invoice.get_json()
    return {
        "headers": headers,
        "organization_id": body["user"]["context"]["organization_id"],
        "branch_id": terminal["branch_id"],
        "shift_id": shift["id"],
        "invoice_id": invoice.get_json()["id"],
        "product_id": product["id"],
    }


def test_post_close_void_preserves_snapshot_and_appends_reconciliation(
    reconciliation_app,
):
    client = reconciliation_app.test_client()
    sale = _setup_sale(client, "post-close-void")
    closed = client.post(
        f"/api/cashier-shifts/{sale['shift_id']}/close",
        headers=sale["headers"],
        json={"branch_id": sale["branch_id"], "counted_cash": "130.00"},
    )
    assert closed.status_code == 200, closed.get_json()
    assert closed.get_json()["expected_cash"] == 125.0
    assert closed.get_json()["cash_variance"] == 5.0

    voided = client.post(
        f"/api/invoices/{sale['invoice_id']}/void",
        headers=sale["headers"],
        json={
            "branch_id": sale["branch_id"],
            "reason": "Offline sale attached to the wrong cashier shift",
        },
    )
    assert voided.status_code == 200, voided.get_json()
    body = voided.get_json()
    assert body["shift_adjustment"]["amount_delta"] == -25.0
    assert body["shift_adjustment"]["source_event_key"] == (
        f"invoice:void:{sale['invoice_id']}"
    )
    assert body["shift_reconciliation"] == {
        "expected_cash_at_close": 125.0,
        "counted_cash_at_close": 130.0,
        "cash_variance_at_close": 5.0,
        "post_close_adjustment_total": -25.0,
        "reconciled_expected_cash": 100.0,
        "reconciled_cash_variance": 30.0,
        "adjustment_count": 1,
        "adjustments": [body["shift_adjustment"]],
    }

    detail = client.get(
        f"/api/cashier-shifts/{sale['shift_id']}?branch_id={sale['branch_id']}",
        headers=sale["headers"],
    )
    assert detail.status_code == 200, detail.get_json()
    detail = detail.get_json()
    assert detail["expected_cash"] == 125.0
    assert detail["cash_variance"] == 5.0
    assert detail["reconciliation"]["reconciled_expected_cash"] == 100.0
    assert detail["reconciliation"]["reconciled_cash_variance"] == 30.0
    assert len(detail["reconciliation"]["adjustments"]) == 1

    duplicate = client.post(
        f"/api/invoices/{sale['invoice_id']}/void",
        headers=sale["headers"],
        json={"branch_id": sale["branch_id"], "reason": "Duplicate"},
    )
    assert duplicate.status_code == 409

    with reconciliation_app.app_context():
        shift = db.session.get(CashierShift, sale["shift_id"])
        assert float(shift.expected_cash) == 125.0
        assert float(shift.counted_cash) == 130.0
        assert float(shift.cash_variance) == 5.0
        assert CashierShiftAdjustment.query.filter_by(
            organization_id=sale["organization_id"],
            cashier_shift_id=sale["shift_id"],
        ).count() == 1
        journal = EJournalEntry.query.filter_by(
            entry_type="void", reference_id=sale["invoice_id"]
        ).one()
        assert journal.cashier_shift_id == sale["shift_id"]
        assert journal.terminal_id is not None
        assert AuditLog.query.filter_by(
            entity_type="cashier_shift_adjustment"
        ).count() == 1


def test_void_during_open_shift_needs_no_post_close_adjustment(reconciliation_app):
    client = reconciliation_app.test_client()
    sale = _setup_sale(client, "open-shift-void")
    voided = client.post(
        f"/api/invoices/{sale['invoice_id']}/void",
        headers=sale["headers"],
        json={"branch_id": sale["branch_id"], "reason": "Cancelled before close"},
    )
    assert voided.status_code == 200, voided.get_json()
    assert voided.get_json()["shift_adjustment"] is None
    assert voided.get_json()["shift_reconciliation"][
        "post_close_adjustment_total"
    ] == 0.0

    closed = client.post(
        f"/api/cashier-shifts/{sale['shift_id']}/close",
        headers=sale["headers"],
        json={"branch_id": sale["branch_id"], "counted_cash": "100.00"},
    )
    assert closed.status_code == 200, closed.get_json()
    assert closed.get_json()["expected_cash"] == 100.0
    assert closed.get_json()["cash_variance"] == 0.0
    assert closed.get_json()["reconciliation"]["adjustment_count"] == 0
    with reconciliation_app.app_context():
        assert CashierShiftAdjustment.query.count() == 0
