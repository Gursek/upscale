from io import BytesIO

from tests.test_compliance_expanded import _app, _json, _product, _register
from tests.test_staff_management import _create_staff, _login, _sell


def _context(client, headers):
    terminal = _json(client.get("/api/terminals/", headers=headers), 200)[0]
    shifts = _json(client.get(
        f"/api/cashier-shifts/?branch_id={terminal['branch_id']}", headers=headers
    ), 200)
    shift = next(s for s in shifts if s["status"] == "open")
    return terminal["branch_id"], shift


def _supplier(client, headers, branch_id, name="Bataan Livestock"):
    return _json(client.post("/api/suppliers/", headers=headers, json={
        "branch_id": branch_id, "name": name, "tin": "123-456-789-00000",
    }), 201)


def _expense(client, headers, **payload):
    return client.post("/api/expenses/", headers=headers, json=payload)


def _setup():
    app = _app()
    client = app.test_client()
    _, owner = _register(client)
    branch_id, shift = _context(client, owner)
    return app, client, owner, branch_id, shift


def test_delivery_restocks_items_and_links_supplier():
    _, client, owner, branch_id, _ = _setup()
    product = _product(client, owner, name="Pork Liempo", price="350.00", stock="2")
    supplier = _supplier(client, owner, branch_id)

    created = _json(_expense(
        client, owner,
        branch_id=branch_id,
        category="stock_purchase",
        supplier_id=supplier["id"],
        reference_number="DR-1001",
        amount="5250.00",
        paid_from="separate",
        payment_method="gcash",
        items=[
            {"product_id": product["id"], "quantity": "15", "unit_cost": "350.00"},
            {"description": "Ice blocks", "quantity": "2"},
        ],
    ), 201)

    assert created["supplier_name"] == "Bataan Livestock"
    assert [item["restocked"] for item in created["items"]] == [True, False]
    products = _json(client.get("/api/products/", headers=owner), 200)
    assert next(p for p in products if p["id"] == product["id"])["stock_quantity"] == 17.0

    suppliers = _json(client.get("/api/suppliers/", headers=owner), 200)
    listed = next(s for s in suppliers if s["id"] == supplier["id"])
    assert listed["total_spent"] == 5250.0
    assert listed["expense_count"] == 1
    assert listed["tin"] == "123-456-789-00000"

    by_supplier = _json(client.get(
        f"/api/expenses/?supplier_id={supplier['id']}", headers=owner
    ), 200)
    assert by_supplier["total_count"] == 1
    assert by_supplier["summary"]["by_category"] == {"stock_purchase": 5250.0}


def test_drawer_payout_reduces_expected_cash_at_close_not_sales():
    _, client, owner, branch_id, shift = _setup()
    product = _product(client, owner, price="100.00", stock="10")
    _json(_sell(client, owner, product), 201)

    _json(_expense(
        client, owner,
        branch_id=branch_id, category="delivery_fee", amount="30.00",
        paid_from="drawer", cashier_shift_id=shift["id"],
    ), 201)

    listed = _json(client.get(f"/api/cashier-shifts/{shift['id']}", headers=owner), 200)
    assert listed["drawer_payouts"] == 30.0
    closed = _json(client.post(
        f"/api/cashier-shifts/{shift['id']}/close",
        headers=owner,
        json={"counted_cash": "70.00"},
    ), 200)
    assert closed["expected_cash"] == 70.0
    assert closed["cash_variance"] == 0.0

    invoices = _json(client.get("/api/invoices/?limit=10", headers=owner), 200)
    assert invoices["summary"]["active_total"] == 100.0


def test_drawer_payout_requires_an_open_shift_and_cash():
    _, client, owner, branch_id, shift = _setup()

    missing = _expense(client, owner, branch_id=branch_id, category="transport",
                       amount="50", paid_from="drawer")
    assert missing.status_code == 400

    not_cash = _expense(client, owner, branch_id=branch_id, category="transport",
                        amount="50", paid_from="drawer", payment_method="gcash",
                        cashier_shift_id=shift["id"])
    assert not_cash.status_code == 400

    _json(client.post(
        f"/api/cashier-shifts/{shift['id']}/close", headers=owner, json={"counted_cash": "0"}
    ), 200)
    closed = _expense(client, owner, branch_id=branch_id, category="transport",
                      amount="50", paid_from="drawer", cashier_shift_id=shift["id"])
    assert closed.status_code == 409


def test_drawer_payout_cannot_exceed_cash_in_drawer():
    _, client, owner, branch_id, shift = _setup()
    product = _product(client, owner, price="100.00", stock="10")
    _json(_sell(client, owner, product), 201)

    too_much = _expense(client, owner, branch_id=branch_id, category="delivery_fee",
                        amount="100.01", paid_from="drawer", cashier_shift_id=shift["id"])
    assert too_much.status_code == 409
    assert "100.00" in too_much.get_json()["error"]
    _json(_expense(client, owner, branch_id=branch_id, category="delivery_fee",
                   amount="100.00", paid_from="drawer", cashier_shift_id=shift["id"]), 201)


def test_void_reverses_restock_and_is_blocked_after_drawer_shift_closes():
    _, client, owner, branch_id, shift = _setup()
    product = _product(client, owner, price="100.00", stock="1")
    _json(_sell(client, owner, product), 201)

    separate = _json(_expense(
        client, owner, branch_id=branch_id, category="stock_purchase", amount="500",
        paid_from="separate", items=[{"product_id": product["id"], "quantity": "5"}],
    ), 201)
    drawer = _json(_expense(
        client, owner, branch_id=branch_id, category="delivery_fee", amount="40",
        paid_from="drawer", cashier_shift_id=shift["id"],
    ), 201)

    assert client.post(f"/api/expenses/{separate['id']}/void", headers=owner, json={}).status_code == 400
    voided = _json(client.post(
        f"/api/expenses/{separate['id']}/void", headers=owner, json={"reason": "Wrong supplier"}
    ), 200)
    assert voided["status"] == "voided"
    products = _json(client.get("/api/products/", headers=owner), 200)
    assert next(p for p in products if p["id"] == product["id"])["stock_quantity"] == 0.0

    _json(client.post(
        f"/api/cashier-shifts/{shift['id']}/close", headers=owner, json={"counted_cash": "60"}
    ), 200)
    blocked = client.post(
        f"/api/expenses/{drawer['id']}/void", headers=owner, json={"reason": "Mistake"}
    )
    assert blocked.status_code == 409


def test_void_refuses_when_delivered_stock_was_already_sold():
    _, client, owner, branch_id, _ = _setup()
    product = _product(client, owner, price="10.00", stock="0")
    expense = _json(_expense(
        client, owner, branch_id=branch_id, category="stock_purchase", amount="20",
        paid_from="separate", items=[{"product_id": product["id"], "quantity": "2"}],
    ), 201)
    _json(_sell(client, owner, product), 201)

    response = client.post(
        f"/api/expenses/{expense['id']}/void", headers=owner, json={"reason": "Oops"}
    )
    assert response.status_code == 409
    assert "Not enough" in response.get_json()["error"]


def test_expense_module_access_follows_staff_permissions():
    _, client, owner, branch_id, _ = _setup()
    _json(_create_staff(client, owner, "ana", "cashier"), 201)
    _json(_create_staff(client, owner, "mia", "manager"), 201)
    _, cashier = _login(client, "ana")
    _, manager = _login(client, "mia")

    assert client.get("/api/expenses/", headers=cashier).status_code == 403
    assert client.get("/api/expenses/", headers=manager).status_code == 200

    staff = _json(client.get("/api/staff/", headers=owner), 200)
    ana = next(s for s in staff if s["username"] == "ana")
    _json(client.patch(
        f"/api/staff/{ana['membership_id']}", headers=owner,
        json={"modules": ["pos", "invoices", "expenses"]},
    ), 200)
    created = _expense(client, cashier, branch_id=branch_id, category="supplies",
                       amount="25", paid_from="separate")
    assert created.status_code == 201
    assert created.get_json()["recorded_by"] == "Ana"
    # Expense holders can pick suppliers without the Suppliers module.
    assert client.get("/api/suppliers/", headers=cashier).status_code == 200


def test_receipt_upload_and_signed_url_in_development(tmp_path, monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "testing")
    app, client, owner, branch_id, _ = _setup()
    app.static_folder = str(tmp_path)
    expense = _json(_expense(client, owner, branch_id=branch_id, category="utilities",
                             amount="1200", paid_from="separate"), 201)

    bad = client.post(
        f"/api/expenses/{expense['id']}/receipt", headers=owner,
        data={"receipt": (BytesIO(b"x"), "receipt.pdf")},
        content_type="multipart/form-data",
    )
    assert bad.status_code == 400

    uploaded = _json(client.post(
        f"/api/expenses/{expense['id']}/receipt", headers=owner,
        data={"receipt": (BytesIO(b"\x89PNG fake"), "receipt.png")},
        content_type="multipart/form-data",
    ), 200)
    assert uploaded["has_receipt"] is True

    url = _json(client.get(f"/api/expenses/{expense['id']}/receipt-url", headers=owner), 200)
    assert "/expense-receipts/" in url["receipt_url"]


def test_expenses_are_isolated_between_organizations():
    _, client, owner, branch_id, _ = _setup()
    expense = _json(_expense(client, owner, branch_id=branch_id, category="rent",
                             amount="8000", paid_from="separate"), 201)
    _, other = _register(client, email="other@example.com")

    assert client.get(f"/api/expenses/{expense['id']}", headers=other).status_code == 404
    assert _json(client.get("/api/expenses/", headers=other), 200)["total_count"] == 0


def test_supplier_details_reject_overlong_tin():
    _, client, owner, branch_id, _ = _setup()
    response = client.post("/api/suppliers/", headers=owner, json={
        "branch_id": branch_id, "name": "Too Long", "tin": "1" * 21,
    })
    assert response.status_code == 400
    assert "TIN" in response.get_json()["error"]
