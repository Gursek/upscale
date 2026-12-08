from tests.test_compliance_expanded import _json, _product
from tests.test_expenses import _expense, _setup
from tests.test_staff_management import _create_staff, _hand_over_terminal, _login, _sell


def test_open_shift_shows_the_drawer_breakdown_that_close_will_use():
    _, client, owner, branch_id, shift = _setup()
    product = _product(client, owner, price="100.00", stock="10")
    _json(_sell(client, owner, product), 201)
    _json(_expense(
        client, owner,
        branch_id=branch_id, category="delivery_fee", amount="30.00",
        paid_from="drawer", cashier_shift_id=shift["id"],
    ), 201)

    listed = next(
        s for s in _json(client.get("/api/cashier-shifts/", headers=owner), 200)
        if s["id"] == shift["id"]
    )
    assert listed["drawer_now"] == {
        "opening_cash": 0.0,
        "cash_sales": 100.0,
        "expenses": 30.0,
        "cash_advances": 0.0,
        "salaries": 0.0,
        "refunds": 0.0,
        "payouts": 30.0,
        "expected_cash": 70.0,
    }
    detail = _json(client.get(f"/api/cashier-shifts/{shift['id']}", headers=owner), 200)
    assert detail["drawer_now"]["expected_cash"] == 70.0

    closed = _json(client.post(
        f"/api/cashier-shifts/{shift['id']}/close", headers=owner, json={"counted_cash": "65.00"},
    ), 200)
    assert closed["expected_cash"] == listed["drawer_now"]["expected_cash"]
    assert closed["cash_variance"] == -5.0
    assert "drawer_now" not in closed

    after = _json(client.get(f"/api/cashier-shifts/{shift['id']}", headers=owner), 200)
    assert "drawer_now" not in after


def test_cashiers_do_not_see_the_expected_cash_so_their_count_stays_blind():
    _, client, owner, _, _ = _setup()
    _json(_create_staff(client, owner, "joy", "cashier"), 201)
    _, cashier = _login(client, "joy")
    _hand_over_terminal(client, owner, cashier)

    mine = _json(client.get("/api/cashier-shifts/?status=open", headers=cashier), 200)
    assert mine and all("drawer_now" not in shift for shift in mine)
    detail = _json(client.get(f"/api/cashier-shifts/{mine[0]['id']}", headers=cashier), 200)
    assert "drawer_now" not in detail

    # The owner looking at the same shift does see it.
    seen_by_owner = _json(client.get(f"/api/cashier-shifts/{mine[0]['id']}", headers=owner), 200)
    assert "expected_cash" in seen_by_owner["drawer_now"]
