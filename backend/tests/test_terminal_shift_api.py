from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app import create_app
from models.branch import Branch
from models.cashier_shift import CashierShift
from models.db import db
from models.invoice import Invoice
from models.membership import Membership
from models.terminal import Terminal


PASSWORD = "Strong1!"


@pytest.fixture
def terminal_app(monkeypatch):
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


def _register(client, label):
    response = client.post("/api/auth/register", json={
        "email": f"{label}@example.invalid",
        "password": PASSWORD,
        "business_name": f"{label.title()} Store",
    })
    assert response.status_code == 201, response.get_json()
    payload = response.get_json()
    return {
        "user_id": payload["user"]["id"],
        "organization_id": payload["user"]["context"]["organization_id"],
        "membership_id": payload["user"]["context"]["membership_id"],
        "headers": {"Authorization": f"Bearer {payload['access_token']}"},
    }


def _login(client, email, membership_id=None):
    payload = {"email": email, "password": PASSWORD}
    if membership_id is not None:
        payload["membership_id"] = membership_id
    response = client.post("/api/auth/login", json=payload)
    assert response.status_code == 200, response.get_json()
    return {"Authorization": f"Bearer {response.get_json()['access_token']}"}


def test_terminal_crud_is_tenant_scoped_and_preserves_referenced_terminals(terminal_app):
    client = terminal_app.test_client()
    account_a = _register(client, "terminal-a")
    account_b = _register(client, "terminal-b")
    terminal_a = client.get("/api/terminals/", headers=account_a["headers"]).get_json()[0]
    terminal_b = client.get("/api/terminals/", headers=account_b["headers"]).get_json()[0]

    assert client.get(
        f"/api/terminals/{terminal_b['id']}", headers=account_a["headers"]
    ).status_code == 404
    assert client.put(
        f"/api/terminals/{terminal_b['id']}",
        headers=account_a["headers"],
        json={"name": "Cross-tenant mutation"},
    ).status_code == 404
    assert client.delete(
        f"/api/terminals/{terminal_b['id']}", headers=account_a["headers"]
    ).status_code == 404

    created = client.post("/api/terminals/", headers=account_a["headers"], json={
        "code": "POS-002",
        "name": "Counter Two",
        "installation_identifier": "test-installation-a-2",
    })
    assert created.status_code == 201, created.get_json()
    created = created.get_json()
    duplicate = client.post("/api/terminals/", headers=account_a["headers"], json={
        "code": "POS-002",
        "name": "Duplicate Counter",
    })
    assert duplicate.status_code == 409
    updated = client.put(
        f"/api/terminals/{created['id']}",
        headers=account_a["headers"],
        json={"name": "Counter Two Updated", "status": "inactive"},
    )
    assert updated.status_code == 200
    assert updated.get_json()["name"] == "Counter Two Updated"
    assert updated.get_json()["status"] == "inactive"
    assert client.delete(
        f"/api/terminals/{created['id']}", headers=account_a["headers"]
    ).status_code == 200

    # Registration creates a draft MachineRegistration for the default terminal,
    # so its history must be retained; retirement is the supported path.
    assert client.delete(
        f"/api/terminals/{terminal_a['id']}", headers=account_a["headers"]
    ).status_code == 409


def test_shift_close_requires_manager_and_computes_expected_cash_from_bound_sales(terminal_app):
    client = terminal_app.test_client()
    cashier_account = _register(client, "shift-cashier")
    manager_account = _register(client, "shift-manager")

    with terminal_app.app_context():
        cashier_membership = db.session.get(
            Membership, cashier_account["membership_id"]
        )
        branch = Branch.query.filter_by(
            organization_id=cashier_account["organization_id"]
        ).one()
        cashier_membership.role = "cashier"
        cashier_membership.branch_id = branch.id
        manager_membership = Membership(
            organization_id=cashier_account["organization_id"],
            user_id=manager_account["user_id"],
            branch_id=branch.id,
            role="manager",
            status="active",
        )
        db.session.add(manager_membership)
        db.session.commit()
        cashier_membership_id = cashier_membership.id
        manager_membership_id = manager_membership.id

    cashier_headers = _login(
        client, "shift-cashier@example.invalid", cashier_membership_id
    )
    manager_headers = _login(
        client, "shift-manager@example.invalid", manager_membership_id
    )
    terminal = client.get("/api/terminals/", headers=cashier_headers).get_json()[0]

    opened = client.post("/api/cashier-shifts/open", headers=cashier_headers, json={
        "terminal_id": terminal["id"],
        "opening_cash": "100.00",
        "notes": "Opening count verified",
    })
    assert opened.status_code == 201, opened.get_json()
    opened = opened.get_json()
    assert opened["cashier_membership_id"] == cashier_membership_id
    assert opened["opened_by_membership_id"] == cashier_membership_id
    assert opened["expected_cash"] is None
    assert client.post(
        "/api/cashier-shifts/open",
        headers=manager_headers,
        json={
            "terminal_id": terminal["id"],
            "cashier_membership_id": manager_membership_id,
            "opening_cash": "0",
        },
    ).status_code == 409

    product = client.post("/api/products/", headers=manager_headers, json={
        "name": "Shift Sale Product",
        "category": "retail",
        "pricing_type": "fixed",
        "price": "25.00",
        "stock_quantity": "5",
        "unit": "pcs",
    })
    assert product.status_code == 201, product.get_json()
    invoice = client.post("/api/invoices/", headers=cashier_headers, json={
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "cashier_shift_id": opened["id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product.get_json()["id"], "quantity": 1}],
        "cash_tendered": "50.00",
    })
    assert invoice.status_code == 201, invoice.get_json()
    assert invoice.get_json()["terminal_id"] == terminal["id"]
    assert invoice.get_json()["cashier_shift_id"] == opened["id"]

    assert client.post(
        f"/api/cashier-shifts/{opened['id']}/close",
        headers=cashier_headers,
        json={"counted_cash": "130.00"},
    ).status_code == 403
    closed = client.post(
        f"/api/cashier-shifts/{opened['id']}/close",
        headers=manager_headers,
        json={"counted_cash": "130.00", "notes": "Manager approved"},
    )
    assert closed.status_code == 200, closed.get_json()
    closed = closed.get_json()
    assert closed["status"] == "closed"
    assert closed["closed_by_membership_id"] == manager_membership_id
    assert closed["expected_cash"] == 125.0
    assert closed["counted_cash"] == 130.0
    assert closed["cash_variance"] == 5.0
    assert client.post(
        f"/api/cashier-shifts/{opened['id']}/close",
        headers=manager_headers,
        json={"counted_cash": "130.00"},
    ).status_code == 409
    assert client.post("/api/invoices/", headers=cashier_headers, json={
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "cashier_shift_id": opened["id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product.get_json()["id"], "quantity": 1}],
        "cash_tendered": "50.00",
    }).status_code == 409


def test_invoice_requires_an_open_cashier_shift(terminal_app):
    client = terminal_app.test_client()
    account = _register(client, "no-open-shift")
    product = client.post("/api/products/", headers=account["headers"], json={
        "name": "Unshifted Sale Blocked",
        "category": "retail",
        "pricing_type": "fixed",
        "price": "25.00",
        "stock_quantity": "5",
        "unit": "pcs",
    })
    assert product.status_code == 201, product.get_json()

    terminal = client.get(
        "/api/terminals/", headers=account["headers"]
    ).get_json()[0]
    # Without an open shift the POS has no shift to send, and a sale must name one.
    response = client.post("/api/invoices/", headers=account["headers"], json={
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product.get_json()["id"], "quantity": 1}],
        "cash_tendered": "50.00",
    })
    assert response.status_code == 400
    assert response.get_json()["code"] == "CASHIER_SHIFT_ID_REQUIRED"
    with terminal_app.app_context():
        assert Invoice.query.filter_by(
            organization_id=account["organization_id"]
        ).count() == 0


def test_branch_membership_cannot_open_or_close_shift_on_another_branch(terminal_app):
    client = terminal_app.test_client()
    account = _register(client, "branch-shift-manager")
    second_user = _register(client, "second-branch-cashier")

    with terminal_app.app_context():
        membership = db.session.get(Membership, account["membership_id"])
        branch_a = Branch.query.filter_by(
            organization_id=account["organization_id"]
        ).one()
        membership.role = "manager"
        membership.branch_id = branch_a.id
        branch_b = Branch(
            organization_id=account["organization_id"],
            code="SECOND",
            name="Second Branch",
        )
        db.session.add(branch_b)
        db.session.flush()
        terminal_b = Terminal(
            organization_id=account["organization_id"],
            branch_id=branch_b.id,
            code="POS-B",
            name="Branch B Terminal",
        )
        branch_b_cashier = Membership(
            organization_id=account["organization_id"],
            user_id=second_user["user_id"],
            branch_id=branch_b.id,
            role="cashier",
            status="active",
        )
        db.session.add_all([terminal_b, branch_b_cashier])
        db.session.flush()
        foreign_shift = CashierShift(
            organization_id=account["organization_id"],
            branch_id=branch_b.id,
            terminal_id=terminal_b.id,
            cashier_membership_id=branch_b_cashier.id,
            opened_by_membership_id=branch_b_cashier.id,
            business_date=date.today(),
            opening_cash="50.00",
            status="open",
        )
        db.session.add(foreign_shift)
        db.session.commit()
        branch_a_id = branch_a.id
        branch_b_id = branch_b.id
        terminal_b_id = terminal_b.id
        foreign_shift_id = foreign_shift.id

    headers = _login(
        client, "branch-shift-manager@example.invalid", account["membership_id"]
    )
    # Omitting branch_id does not disclose that this terminal exists elsewhere.
    assert client.post("/api/cashier-shifts/open", headers=headers, json={
        "terminal_id": terminal_b_id,
        "opening_cash": "0",
    }).status_code == 404
    # Explicitly requesting a branch outside the membership is rejected first.
    assert client.post("/api/cashier-shifts/open", headers=headers, json={
        "branch_id": branch_b_id,
        "terminal_id": terminal_b_id,
        "opening_cash": "0",
    }).status_code == 403
    assert client.post(
        f"/api/cashier-shifts/{foreign_shift_id}/close",
        headers=headers,
        json={"counted_cash": "50.00"},
    ).status_code == 404
    assert client.post(
        f"/api/cashier-shifts/{foreign_shift_id}/close",
        headers=headers,
        json={"branch_id": branch_b_id, "counted_cash": "50.00"},
    ).status_code == 403
    own_terminals = client.get("/api/terminals/", headers=headers).get_json()
    assert all(terminal["branch_id"] == branch_a_id for terminal in own_terminals)
