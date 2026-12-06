from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app import create_app
from models.branch_product import BranchProduct
from models.db import db
from models.invoice import Invoice
from models.user import User


PASSWORD = "Strong1!"


@pytest.fixture
def submission_app(monkeypatch):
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


def _account(client, label):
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
    return {
        "headers": headers,
        "user_id": body["user"]["id"],
        "organization_id": body["user"]["context"]["organization_id"],
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "shift_id": shift.get_json()["id"],
    }


def _product(client, account, *, stock="10"):
    response = client.post("/api/products/", headers=account["headers"], json={
        "name": "Replay-safe product",
        "category": "retail",
        "pricing_type": "fixed",
        "price": "25.00",
        "stock_quantity": stock,
        "unit": "pcs",
    })
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _payload(account, product_id, **changes):
    payload = {
        "branch_id": account["branch_id"],
        "terminal_id": account["terminal_id"],
        "cashier_shift_id": account["shift_id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product_id, "quantity": 1}],
        "payment_mode": "cash",
        "cash_tendered": "50.00",
    }
    payload.update(changes)
    return payload


def _stock(app, account, product_id):
    with app.app_context():
        return float(BranchProduct.query.filter_by(
            organization_id=account["organization_id"],
            branch_id=account["branch_id"],
            product_id=product_id,
        ).one().stock_quantity)


def test_exact_shift_submission_and_same_payload_replay_are_idempotent(submission_app):
    client = submission_app.test_client()
    account = _account(client, "idempotent")
    product = _product(client, account)
    payload = _payload(account, product["id"])

    created = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert created.status_code == 201, created.get_json()
    created_body = created.get_json()
    assert created_body["cashier_shift_id"] == account["shift_id"]
    assert created_body["client_transaction_id"] == payload["client_transaction_id"]
    assert created_body["client_captured_at"].endswith("Z")
    assert created_body["submission_status"] == "confirmed"
    assert created_body["idempotent_replay"] is False
    assert _stock(submission_app, account, product["id"]) == 9.0

    replay = client.post("/api/invoices/", headers=account["headers"], json={
        **payload,
        # Semantically identical numeric and line-order representation.
        "cash_tendered": 50,
        "items": [
            {"product_id": product["id"], "quantity": "0.5"},
            {"product_id": product["id"], "quantity": "0.50"},
        ],
    })
    assert replay.status_code == 200, replay.get_json()
    replay_body = replay.get_json()
    assert replay_body["id"] == created_body["id"]
    assert replay_body["invoice_number"] == created_body["invoice_number"]
    assert replay_body["submission_status"] == "already_confirmed"
    assert replay_body["idempotent_replay"] is True
    assert _stock(submission_app, account, product["id"]) == 9.0
    with submission_app.app_context():
        assert Invoice.query.filter_by(
            organization_id=account["organization_id"]
        ).count() == 1


def test_reusing_uuid_with_changed_payload_returns_identity_conflict(submission_app):
    client = submission_app.test_client()
    account = _account(client, "conflict")
    product = _product(client, account)
    payload = _payload(account, product["id"])
    created = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert created.status_code == 201, created.get_json()

    conflict = client.post("/api/invoices/", headers=account["headers"], json={
        **payload,
        "items": [{"product_id": product["id"], "quantity": 2}],
    })
    assert conflict.status_code == 409
    assert conflict.get_json()["code"] == "IDENTITY_CONFLICT"
    assert _stock(submission_app, account, product["id"]) == 9.0


def test_closed_original_shift_is_rejected_even_after_replacement_shift_opens(
    submission_app,
):
    client = submission_app.test_client()
    account = _account(client, "closed-original")
    product = _product(client, account)
    queued_payload = _payload(account, product["id"])

    closed = client.post(
        f"/api/cashier-shifts/{account['shift_id']}/close",
        headers=account["headers"],
        json={"branch_id": account["branch_id"], "counted_cash": "100.00"},
    )
    assert closed.status_code == 200, closed.get_json()
    replacement = client.post(
        "/api/cashier-shifts/open",
        headers=account["headers"],
        json={
            "branch_id": account["branch_id"],
            "terminal_id": account["terminal_id"],
            "opening_cash": "200.00",
        },
    )
    assert replacement.status_code == 201, replacement.get_json()
    replacement_id = replacement.get_json()["id"]

    rejected = client.post(
        "/api/invoices/", headers=account["headers"], json=queued_payload
    )
    assert rejected.status_code == 409, rejected.get_json()
    assert rejected.get_json()["code"] == "CASHIER_SHIFT_CLOSED"
    assert rejected.get_json()["manager_review_required"] is True
    assert _stock(submission_app, account, product["id"]) == 10.0
    with submission_app.app_context():
        assert Invoice.query.filter_by(
            organization_id=account["organization_id"]
        ).count() == 0
        assert Invoice.query.filter_by(cashier_shift_id=replacement_id).count() == 0
        assert db.session.get(User, account["user_id"]).last_invoice_number == 0


def test_confirmed_replay_succeeds_after_its_shift_closes(submission_app):
    client = submission_app.test_client()
    account = _account(client, "confirmed-before-close")
    product = _product(client, account)
    payload = _payload(account, product["id"])
    created = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert created.status_code == 201, created.get_json()

    closed = client.post(
        f"/api/cashier-shifts/{account['shift_id']}/close",
        headers=account["headers"],
        json={"branch_id": account["branch_id"], "counted_cash": "125.00"},
    )
    assert closed.status_code == 200, closed.get_json()
    replay = client.post("/api/invoices/", headers=account["headers"], json=payload)
    assert replay.status_code == 200, replay.get_json()
    assert replay.get_json()["id"] == created.get_json()["id"]
    assert _stock(submission_app, account, product["id"]) == 9.0


def test_submission_validation_returns_400_and_inaccessible_shift_returns_404(
    submission_app,
):
    client = submission_app.test_client()
    account_a = _account(client, "validation-a")
    account_b = _account(client, "validation-b")
    product = _product(client, account_a)
    valid = _payload(account_a, product["id"])

    missing_uuid = client.post("/api/invoices/", headers=account_a["headers"], json={
        **valid,
        "client_transaction_id": None,
    })
    assert missing_uuid.status_code == 400
    assert missing_uuid.get_json()["code"] == "CLIENT_TRANSACTION_ID_REQUIRED"

    missing_shift = client.post("/api/invoices/", headers=account_a["headers"], json={
        **valid,
        "cashier_shift_id": None,
    })
    assert missing_shift.status_code == 400
    assert missing_shift.get_json()["code"] == "CASHIER_SHIFT_ID_REQUIRED"

    naive_timestamp = client.post(
        "/api/invoices/",
        headers=account_a["headers"],
        json={**valid, "client_captured_at": "2026-08-19T10:00:00"},
    )
    assert naive_timestamp.status_code == 400
    assert naive_timestamp.get_json()["code"] == "INVALID_CLIENT_CAPTURED_AT"

    mismatch = client.post("/api/invoices/", headers=account_a["headers"], json={
        **valid,
        "terminal_id": account_a["terminal_id"] + 1000,
    })
    assert mismatch.status_code == 400
    assert mismatch.get_json()["code"] == "SHIFT_TERMINAL_MISMATCH"

    hidden = client.post("/api/invoices/", headers=account_a["headers"], json={
        **valid,
        "cashier_shift_id": account_b["shift_id"],
    })
    assert hidden.status_code == 404
    assert hidden.get_json()["code"] == "CASHIER_SHIFT_NOT_FOUND"
    assert _stock(submission_app, account_a, product["id"]) == 10.0


def test_checkout_requires_the_full_sale_identity(submission_app):
    """Every sale carries its shift, a client transaction id and capture time.

    The old shape without them (and any partial mix) is refused before
    anything is written, so a sale can never be guessed onto a shift.
    """
    client = submission_app.test_client()
    account = _account(client, "strict-contract")
    product = _product(client, account)
    identity = {"cashier_shift_id", "client_transaction_id", "client_captured_at"}

    old_shape = {
        key: value for key, value in _payload(account, product["id"]).items()
        if key not in identity
    }
    response = client.post("/api/invoices/", headers=account["headers"], json=old_shape)
    assert response.status_code == 400
    assert response.get_json()["code"] == "CLIENT_TRANSACTION_ID_REQUIRED"

    for missing, code in (
        ("client_captured_at", "CLIENT_CAPTURED_AT_REQUIRED"),
        ("cashier_shift_id", "CASHIER_SHIFT_ID_REQUIRED"),
    ):
        partial = _payload(account, product["id"])
        partial.pop(missing)
        response = client.post("/api/invoices/", headers=account["headers"], json=partial)
        assert response.status_code == 400, missing
        assert response.get_json()["code"] == code

    with submission_app.app_context():
        assert Invoice.query.filter_by(
            organization_id=account["organization_id"]
        ).count() == 0
    assert _stock(submission_app, account, product["id"]) == 10.0

    complete = client.post(
        "/api/invoices/", headers=account["headers"], json=_payload(account, product["id"])
    )
    assert complete.status_code == 201, complete.get_json()
