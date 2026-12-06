from datetime import datetime, timezone
from uuid import uuid4

from tests.test_compliance_expanded import _app, _json, _product, _register
from models.audit_log import AuditLog
from models.invoice import Invoice


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _create_staff(client, owner_headers, username, role, **extra):
    payload = {
        "display_name": extra.pop("display_name", username.title()),
        "username": username,
        "role": role,
        "temporary_password": "Temp1234!",
        **extra,
    }
    return client.post("/api/staff/", headers=owner_headers, json=payload)


def _login(client, username, password="Temp1234!"):
    body = _json(client.post("/api/auth/login", json={
        "username": username, "password": password,
    }), 200)
    return body, _bearer(body["access_token"])


def _sell(client, headers, product):
    terminal = _json(client.get("/api/terminals/", headers=headers), 200)[0]
    shifts = _json(client.get(
        f"/api/cashier-shifts/?branch_id={terminal['branch_id']}", headers=headers
    ), 200)
    shift = next(s for s in shifts if s["status"] == "open")
    return client.post("/api/invoices/", headers=headers, json={
        "branch_id": terminal["branch_id"],
        "terminal_id": terminal["id"],
        "cashier_shift_id": shift["id"],
        "client_transaction_id": str(uuid4()),
        "client_captured_at": datetime.now(timezone.utc).isoformat(),
        "items": [{"product_id": product["id"], "quantity": 1}],
        "cash_tendered": "1000.00",
    })


def _hand_over_terminal(client, owner_headers, cashier_headers):
    terminal = _json(client.get("/api/terminals/", headers=owner_headers), 200)[0]
    shifts = _json(client.get(
        f"/api/cashier-shifts/?branch_id={terminal['branch_id']}", headers=owner_headers
    ), 200)
    open_shift = next(s for s in shifts if s["status"] == "open")
    _json(client.post(
        f"/api/cashier-shifts/{open_shift['id']}/close",
        headers=owner_headers,
        json={"counted_cash": "0.00"},
    ), 200)
    _json(client.post("/api/cashier-shifts/open", headers=cashier_headers, json={
        "terminal_id": terminal["id"],
        "branch_id": terminal["branch_id"],
        "opening_cash": "0.00",
    }), 201)


def _setup():
    app = _app()
    client = app.test_client()
    _, owner_headers = _register(client)
    return app, client, owner_headers


def test_owner_creates_cashier_who_logs_in_with_username_and_preset_modules():
    _, client, owner = _setup()

    created = _json(_create_staff(client, owner, "ana", "cashier", display_name="Ana"), 201)
    assert created["modules"] == ["invoices", "pos"]
    assert created["uses_role_preset"] is True

    body, _ = _login(client, "ANA")
    user = body["user"]
    assert user["must_change_password"] is True
    assert user["display_name"] == "Ana"
    assert user["role"] == "cashier"
    assert user["permissions"] == ["invoices", "pos"]
    assert user["business_name"] == "Compliance Store"


def test_staff_sales_use_the_shop_invoice_series_and_record_the_cashier():
    app, client, owner = _setup()
    product = _product(client, owner, price="10.00", stock="10")
    first = _json(_sell(client, owner, product), 201)

    _json(_create_staff(client, owner, "ana", "cashier", display_name="Ana"), 201)
    _, cashier = _login(client, "ana")
    _hand_over_terminal(client, owner, cashier)
    second = _json(_sell(client, cashier, product), 201)

    assert int(second["invoice_number"]) == int(first["invoice_number"]) + 1
    assert second["seller"] == first["seller"]
    assert second["cashier_name"] == "Ana"
    with app.app_context():
        invoice = Invoice.query.get(second["id"])
        assert invoice.user_id == Invoice.query.get(first["id"]).user_id
        sale_event = (
            AuditLog.query.filter_by(entity_type="invoice", entity_id=second["id"])
            .order_by(AuditLog.id.desc()).first()
        )
        assert sale_event.actor == "Ana"


def test_void_is_locked_to_owner_and_manager_roles():
    _, client, owner = _setup()
    product = _product(client, owner, price="10.00", stock="10")
    sale = _json(_sell(client, owner, product), 201)
    _json(_create_staff(client, owner, "ana", "cashier"), 201)
    _json(_create_staff(client, owner, "mia", "manager"), 201)
    _, cashier = _login(client, "ana")
    _, manager = _login(client, "mia")

    denied = client.post(f"/api/invoices/{sale['id']}/void", headers=cashier, json={
        "reason": "Customer changed mind",
    })
    assert denied.status_code == 403
    _json(client.post(f"/api/invoices/{sale['id']}/void", headers=manager, json={
        "reason": "Customer changed mind",
    }), 200)


def test_module_toggles_grant_and_remove_access():
    _, client, owner = _setup()
    product = _product(client, owner, stock="5")
    staff = _json(_create_staff(client, owner, "ana", "cashier"), 201)
    _, cashier = _login(client, "ana")

    assert client.post("/api/inventory/restock", headers=cashier, json={
        "product_id": product["id"], "quantity": "1", "notes": "Delivery",
    }).status_code == 403

    updated = _json(client.patch(
        f"/api/staff/{staff['membership_id']}",
        headers=owner,
        json={"modules": ["pos", "inventory"]},
    ), 200)
    assert updated["modules"] == ["inventory", "pos"]
    assert updated["uses_role_preset"] is False

    assert client.get("/api/invoices/", headers=cashier).status_code == 403
    restock = client.post("/api/inventory/restock", headers=cashier, json={
        "product_id": product["id"], "quantity": "1", "notes": "Delivery",
    })
    assert restock.status_code == 200, restock.get_json()


def test_stock_counter_preset_and_auditor_module_limits():
    _, client, owner = _setup()
    product = _product(client, owner)
    _json(_create_staff(client, owner, "sam", "stock_counter"), 201)
    _, counter = _login(client, "sam")

    assert client.post("/api/invoices/", headers=counter, json={}).status_code == 403
    assert client.get("/api/dashboard/", headers=counter).status_code == 403
    assert client.post("/api/inventory/adjust", headers=counter, json={
        "product_id": product["id"], "new_quantity": "8", "reason": "Count",
    }).status_code in (200, 400)  # allowed through the guard

    refused = _create_staff(client, owner, "aud", "auditor", modules=["pos"])
    assert refused.status_code == 400
    assert "cannot be given" in refused.get_json()["error"]


def test_only_owner_manages_staff():
    _, client, owner = _setup()
    _json(_create_staff(client, owner, "mia", "manager"), 201)
    _, manager = _login(client, "mia")

    assert client.get("/api/staff/", headers=manager).status_code == 403
    assert _create_staff(client, manager, "eve", "cashier").status_code == 403


def test_suspending_staff_ends_their_session_immediately():
    _, client, owner = _setup()
    staff = _json(_create_staff(client, owner, "ana", "cashier"), 201)
    _, cashier = _login(client, "ana")
    assert client.get("/api/auth/me", headers=cashier).status_code == 200

    _json(client.patch(
        f"/api/staff/{staff['membership_id']}", headers=owner, json={"status": "suspended"}
    ), 200)

    assert client.get("/api/auth/me", headers=cashier).status_code == 401
    assert client.post("/api/auth/login", json={
        "username": "ana", "password": "Temp1234!",
    }).status_code == 403


def test_change_password_clears_the_forced_change_flag():
    _, client, owner = _setup()
    _json(_create_staff(client, owner, "ana", "cashier"), 201)
    _, cashier = _login(client, "ana")

    _json(client.post("/api/auth/change-password", headers=cashier, json={
        "current_password": "Temp1234!", "new_password": "Mine5678!",
    }), 200)

    body, _ = _login(client, "ana", "Mine5678!")
    assert body["user"]["must_change_password"] is False


def test_pin_switch_hands_terminal_to_colleague_and_locks_after_five_misses():
    _, client, owner = _setup()
    _json(_create_staff(client, owner, "ana", "cashier", pin="4321"), 201)
    _json(_create_staff(client, owner, "ben", "cashier", pin="1111"), 201)

    switched = _json(client.post("/api/auth/pin-switch", headers=owner, json={
        "username": "ana", "pin": "4321",
    }), 200)
    assert switched["user"]["display_name"] == "Ana"
    assert switched["user"]["role"] == "cashier"

    for _ in range(5):
        assert client.post("/api/auth/pin-switch", headers=owner, json={
            "username": "ben", "pin": "0000",
        }).status_code == 401
    locked = client.post("/api/auth/pin-switch", headers=owner, json={
        "username": "ben", "pin": "1111",
    })
    assert locked.status_code == 429


def test_pin_switch_cannot_reach_another_organization():
    _, client, owner = _setup()
    _json(_create_staff(client, owner, "ana", "cashier", pin="4321"), 201)
    _, other_owner = _register(client, email="other@example.com")

    response = client.post("/api/auth/pin-switch", headers=other_owner, json={
        "username": "ana", "pin": "4321",
    })
    assert response.status_code == 401
