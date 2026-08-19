from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app import create_app
from models.branch import Branch
from models.cashier_shift import CashierShift
from models.db import db
from models.invoice import Invoice
from models.membership import Membership
from models.scale_reading import ScaleReading
from models.terminal import Terminal


PASSWORD = "Strong1!"


@pytest.fixture
def tenant_app(monkeypatch):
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
    account = {
        "user_id": payload["user"]["id"],
        "organization_id": payload["user"]["context"]["organization_id"],
        "membership_id": payload["user"]["context"]["membership_id"],
        "headers": {"Authorization": f"Bearer {payload['access_token']}"},
    }
    terminal = client.get("/api/terminals/", headers=account["headers"]).get_json()[0]
    opened = client.post("/api/cashier-shifts/open", headers=account["headers"], json={
        "terminal_id": terminal["id"],
        "branch_id": terminal["branch_id"],
        "opening_cash": "0.00",
    })
    assert opened.status_code == 201, opened.get_json()
    account["terminal_id"] = terminal["id"]
    account["branch_id"] = terminal["branch_id"]
    account["shift_id"] = opened.get_json()["id"]
    return account


def _product(client, account, name, stock="10", price="25.00"):
    response = client.post("/api/products/", headers=account["headers"], json={
        "name": name,
        "category": "retail",
        "pricing_type": "fixed",
        "price": price,
        "stock_quantity": stock,
        "unit": "pcs",
    })
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _invoice(client, account, product):
    response = client.post("/api/invoices/", headers=account["headers"], json={
        "branch_id": account["branch_id"],
        "items": [{"product_id": product["id"], "quantity": 1}],
        "terminal_id": account["terminal_id"],
        "cashier_shift_id": account["shift_id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "payment_mode": "cash",
        "cash_tendered": "100.00",
    })
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _two_tenants(app):
    client = app.test_client()
    return client, _register(client, "tenant-a"), _register(client, "tenant-b")


def test_product_routes_do_not_read_or_mutate_another_organization(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    product_a = _product(client, account_a, "A Product")
    product_b = _product(client, account_b, "B Product")

    visible = client.get("/api/products/", headers=account_a["headers"])
    assert visible.status_code == 200
    assert [item["id"] for item in visible.get_json()] == [product_a["id"]]

    update = client.put(
        f"/api/products/{product_b['id']}",
        headers=account_a["headers"],
        json={"name": "Stolen Product"},
    )
    archive = client.post(
        f"/api/products/{product_b['id']}/archive",
        headers=account_a["headers"],
        json={},
    )
    assert update.status_code == 404
    assert archive.status_code == 404


def test_invoice_routes_do_not_read_mutate_or_sell_another_organizations_product(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    product_a = _product(client, account_a, "A Invoice Product")
    product_b = _product(client, account_b, "B Invoice Product")
    invoice_a = _invoice(client, account_a, product_a)
    invoice_b = _invoice(client, account_b, product_b)

    visible = client.get("/api/invoices/", headers=account_a["headers"])
    assert visible.status_code == 200
    assert [item["id"] for item in visible.get_json()] == [invoice_a["id"]]
    assert client.get(
        f"/api/invoices/{invoice_b['id']}", headers=account_a["headers"]
    ).status_code == 404
    assert client.post(
        f"/api/invoices/{invoice_b['id']}/void",
        headers=account_a["headers"],
        json={"reason": "cross-tenant attempt"},
    ).status_code == 404
    assert client.post(
        "/api/invoices/",
        headers=account_a["headers"],
        json={
            "branch_id": account_a["branch_id"],
            "terminal_id": account_a["terminal_id"],
            "cashier_shift_id": account_a["shift_id"],
            "client_transaction_id": str(uuid4()),
            "client_captured_at": datetime.now(timezone.utc).isoformat(),
            "items": [{"product_id": product_b["id"], "quantity": 1}],
            "cash_tendered": "100.00",
        },
    ).status_code == 404


def test_dashboard_totals_recent_sales_and_inventory_are_tenant_scoped(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    product_a = _product(client, account_a, "A Low Stock", stock="1", price="25.00")
    product_b = _product(client, account_b, "B Low Stock", stock="1", price="75.00")
    invoice_a = _invoice(client, account_a, product_a)
    _invoice(client, account_b, product_b)

    dashboard = client.get("/api/dashboard/", headers=account_a["headers"])
    assert dashboard.status_code == 200
    payload = dashboard.get_json()
    assert payload["today_sales"] == invoice_a["total_amount"]
    assert payload["transaction_count"] == 1
    assert [item["id"] for item in payload["recent_transactions"]] == [invoice_a["id"]]
    assert all(item["name"] != "B Low Stock" for item in payload["low_stock_products"])


def test_inventory_routes_do_not_adjust_or_disclose_another_organizations_product(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    product_a = _product(client, account_a, "A Inventory Product")
    product_b = _product(client, account_b, "B Inventory Product")
    restock_b = client.post(
        "/api/inventory/restock",
        headers=account_b["headers"],
        json={"product_id": product_b["id"], "quantity": 2, "notes": "delivery"},
    )
    assert restock_b.status_code == 200

    cross_restock = client.post(
        "/api/inventory/restock",
        headers=account_a["headers"],
        json={"product_id": product_b["id"], "quantity": 3, "notes": "attempt"},
    )
    assert cross_restock.status_code == 404
    history = client.get("/api/inventory/history", headers=account_a["headers"])
    assert history.status_code == 200
    assert all(item["product_id"] != product_b["id"] for item in history.get_json())

    own_adjustment = client.post(
        "/api/inventory/adjust",
        headers=account_a["headers"],
        json={"product_id": product_a["id"], "new_quantity": 4, "reason": "count"},
    )
    assert own_adjustment.status_code == 200


def test_supplier_routes_do_not_read_or_mutate_another_organization(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    supplier_a = client.post(
        "/api/suppliers/", headers=account_a["headers"], json={"name": "A Supplier"}
    )
    supplier_b = client.post(
        "/api/suppliers/", headers=account_b["headers"], json={"name": "B Supplier"}
    )
    assert supplier_a.status_code == supplier_b.status_code == 201
    supplier_a = supplier_a.get_json()
    supplier_b = supplier_b.get_json()

    visible = client.get("/api/suppliers/", headers=account_a["headers"])
    assert visible.status_code == 200
    assert [item["id"] for item in visible.get_json()] == [supplier_a["id"]]
    assert client.put(
        f"/api/suppliers/{supplier_b['id']}",
        headers=account_a["headers"],
        json={"name": "Stolen Supplier"},
    ).status_code == 404
    assert client.post(
        f"/api/suppliers/{supplier_b['id']}/archive",
        headers=account_a["headers"],
        json={},
    ).status_code == 404


def test_reading_routes_do_not_read_or_export_another_organization(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    reading_a = client.post("/api/readings/x", headers=account_a["headers"], json={})
    reading_b = client.post("/api/readings/z", headers=account_b["headers"], json={
        "password": PASSWORD,
    })
    assert reading_a.status_code == reading_b.status_code == 201

    visible_x = client.get("/api/readings/x", headers=account_a["headers"])
    visible_z = client.get("/api/readings/z", headers=account_a["headers"])
    assert [item["id"] for item in visible_x.get_json()] == [reading_a.get_json()["id"]]
    assert visible_z.get_json() == []
    assert client.get(
        f"/api/readings/z/{reading_b.get_json()['id']}/export",
        headers=account_a["headers"],
    ).status_code == 404


def test_scale_read_endpoint_only_uses_the_active_organization(tenant_app):
    client, account_a, account_b = _two_tenants(tenant_app)
    with tenant_app.app_context():
        membership_a = db.session.get(Membership, account_a["membership_id"])
        membership_b = db.session.get(Membership, account_b["membership_id"])
        branch_a = Branch.query.filter_by(
            organization_id=account_a["organization_id"]
        ).one()
        branch_b = Branch.query.filter_by(
            organization_id=account_b["organization_id"]
        ).one()
        captured_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.add_all([
            ScaleReading(
                user_id=membership_a.user_id,
                organization_id=membership_a.organization_id,
                branch_id=branch_a.id,
                device_id="scale-a",
                weight_kg="1.250",
                captured_at=captured_at,
                received_at=captured_at,
            ),
            ScaleReading(
                user_id=membership_b.user_id,
                organization_id=membership_b.organization_id,
                branch_id=branch_b.id,
                device_id="scale-b",
                weight_kg="9.750",
                captured_at=captured_at,
                received_at=captured_at,
            ),
        ])
        db.session.commit()

    reading = client.get("/api/scale/read", headers=account_a["headers"])
    assert reading.status_code == 200
    assert reading.get_json()["device_id"] == "scale-a"
    assert reading.get_json()["weight_kg"] == 1.25


def test_branch_membership_is_enforced_across_all_converted_resources(tenant_app):
    client = tenant_app.test_client()
    account = _register(client, "branch-manager")
    with tenant_app.app_context():
        membership = db.session.get(Membership, account["membership_id"])
        branch_a = Branch.query.filter_by(
            organization_id=account["organization_id"]
        ).one()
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
            name="Second Branch Counter",
        )
        db.session.add(terminal_b)
        db.session.flush()
        shift_b = CashierShift(
            organization_id=account["organization_id"],
            branch_id=branch_b.id,
            terminal_id=terminal_b.id,
            cashier_membership_id=membership.id,
            opened_by_membership_id=membership.id,
            business_date=datetime.now(timezone.utc).date(),
            opening_cash="0.00",
            status="open",
        )
        db.session.add(shift_b)
        db.session.commit()
        branch_a_id = branch_a.id
        branch_b_id = branch_b.id
        terminal_b_id = terminal_b.id
        shift_b_id = shift_b.id

    def create_product(name, branch_id):
        response = client.post("/api/products/", headers=account["headers"], json={
            "branch_id": branch_id,
            "name": name,
            "category": "retail",
            "pricing_type": "fixed",
            "price": "20.00",
            "stock_quantity": "5",
            "unit": "pcs",
        })
        assert response.status_code == 201, response.get_json()
        return response.get_json()

    product_a = create_product("Branch A Product", branch_a_id)
    product_b = create_product("Branch B Product", branch_b_id)
    invoice_a = client.post("/api/invoices/", headers=account["headers"], json={
        "branch_id": branch_a_id,
        "terminal_id": account["terminal_id"],
        "cashier_shift_id": account["shift_id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product_a["id"], "quantity": 1}],
        "cash_tendered": "50.00",
    })
    invoice_b = client.post("/api/invoices/", headers=account["headers"], json={
        "branch_id": branch_b_id,
        "terminal_id": terminal_b_id,
        "cashier_shift_id": shift_b_id,
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product_b["id"], "quantity": 1}],
        "cash_tendered": "50.00",
    })
    assert invoice_a.status_code == invoice_b.status_code == 201
    supplier_a = client.post("/api/suppliers/", headers=account["headers"], json={
        "branch_id": branch_a_id,
        "name": "Branch A Supplier",
    })
    supplier_b = client.post("/api/suppliers/", headers=account["headers"], json={
        "branch_id": branch_b_id,
        "name": "Branch B Supplier",
    })
    assert supplier_a.status_code == supplier_b.status_code == 201
    reading_a = client.post("/api/readings/x", headers=account["headers"], json={
        "branch_id": branch_a_id,
    })
    reading_b = client.post("/api/readings/x", headers=account["headers"], json={
        "branch_id": branch_b_id,
    })
    assert reading_a.status_code == reading_b.status_code == 201

    with tenant_app.app_context():
        membership = db.session.get(Membership, account["membership_id"])
        membership.role = "manager"
        membership.branch_id = branch_a_id
        captured_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.add_all([
            ScaleReading(
                user_id=account["user_id"],
                organization_id=account["organization_id"],
                branch_id=branch_a_id,
                device_id="branch-a-scale",
                weight_kg="2.000",
                captured_at=captured_at,
                received_at=captured_at,
            ),
            ScaleReading(
                user_id=account["user_id"],
                organization_id=account["organization_id"],
                branch_id=branch_b_id,
                device_id="branch-b-scale",
                weight_kg="8.000",
                captured_at=captured_at,
                received_at=captured_at,
            ),
        ])
        db.session.commit()

    login = client.post("/api/auth/login", json={
        "email": "branch-manager@example.invalid",
        "password": PASSWORD,
        "membership_id": account["membership_id"],
    })
    assert login.status_code == 200, login.get_json()
    headers = {"Authorization": f"Bearer {login.get_json()['access_token']}"}

    products = client.get("/api/products/", headers=headers).get_json()
    invoices = client.get("/api/invoices/", headers=headers).get_json()
    suppliers = client.get("/api/suppliers/", headers=headers).get_json()
    readings = client.get("/api/readings/x", headers=headers).get_json()
    dashboard = client.get("/api/dashboard/", headers=headers).get_json()
    scale = client.get("/api/scale/read", headers=headers).get_json()
    assert [item["id"] for item in products] == [product_a["id"]]
    assert [item["id"] for item in invoices] == [invoice_a.get_json()["id"]]
    assert [item["id"] for item in suppliers] == [supplier_a.get_json()["id"]]
    assert [item["id"] for item in readings] == [reading_a.get_json()["id"]]
    assert [item["id"] for item in dashboard["recent_transactions"]] == [
        invoice_a.get_json()["id"]
    ]
    assert scale["device_id"] == "branch-a-scale"

    forbidden_urls = [
        f"/api/products/?branch_id={branch_b_id}",
        f"/api/invoices/?branch_id={branch_b_id}",
        f"/api/dashboard/?branch_id={branch_b_id}",
        f"/api/suppliers/?branch_id={branch_b_id}",
        f"/api/readings/x?branch_id={branch_b_id}",
    ]
    for url in forbidden_urls:
        assert client.get(url, headers=headers).status_code == 403
    assert client.post(
        "/api/inventory/restock",
        headers=headers,
        json={
            "branch_id": branch_b_id,
            "product_id": product_b["id"],
            "quantity": 1,
            "notes": "forbidden branch",
        },
    ).status_code == 403
