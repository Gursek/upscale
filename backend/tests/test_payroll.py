from decimal import Decimal

from tests.test_compliance_expanded import _app, _json, _product, _register
from tests.test_staff_management import _create_staff, _login, _sell

from services.payroll import (
    COMPONENT_TEMPLATES,
    ComponentSpec,
    LineInput,
    PriorCutoff,
    bracket_amount,
    compute_line,
)

D = Decimal


def _templates(*keys):
    by_key = {t["key"]: t for t in COMPONENT_TEMPLATES}
    return [ComponentSpec.from_dict({**by_key[k], "id": i}) for i, k in enumerate(keys, start=1)]


# ---------------------------------------------------------------- engine


def test_semi_monthly_payslip_with_government_columns():
    specs = _templates("sss", "philhealth", "pagibig", "withholding")
    result = compute_line(
        LineInput(daily_rate=D("600"), days_worked=D("13"), overtime_hours=D("2")),
        specs, cutoff=1, overtime_rate=D("1.25"),
    )
    amounts = {c["name"]: c["amount"] for c in result["components"]}
    assert result["basic_pay"] == D("7800.00")
    assert result["overtime_pay"] == D("187.50")          # 2h x 75/h x 1.25
    assert result["gross_pay"] == D("7987.50")
    # SSS: month est. 15,975 -> MSC 16,000 x 5% = 800, half this cutoff
    assert amounts["SSS"] == 400.0
    # PhilHealth: basic 15,600/month x 2.5% = 390, half
    assert amounts["PhilHealth"] == 195.0
    # Pag-IBIG: capped base 10,000 x 2% = 200, half
    assert amounts["Pag-IBIG"] == 100.0
    assert result["taxable_income"] == D("7292.50")
    assert amounts["Withholding tax"] == 0.0
    assert result["net_pay"] == D("7292.50")


def test_withholding_uses_taxable_income_after_pre_tax_deductions():
    specs = _templates("sss", "philhealth", "pagibig", "withholding")
    result = compute_line(
        LineInput(daily_rate=D("1500"), days_worked=D("13")), specs, cutoff=1, overtime_rate=D("1.25"),
    )
    amounts = {c["name"]: c["amount"] for c in result["components"]}
    assert amounts["SSS"] == 875.0                       # MSC capped at 35,000
    assert amounts["PhilHealth"] == 487.5
    assert result["taxable_income"] == D("18037.50")
    assert amounts["Withholding tax"] == 1211.6           # 937.50 + 20% of 1,370.50
    assert result["net_pay"] == D("16825.90")


def test_second_cutoff_trues_up_monthly_columns():
    specs = _templates("sss")
    first = compute_line(LineInput(daily_rate=D("600"), days_worked=D("13")), specs,
                         cutoff=1, overtime_rate=D("1.25"))
    assert first["components"][0]["amount"] == 387.5      # MSC 15,500 -> 775 / 2
    prior = PriorCutoff(basic=first["basic_pay"], gross=first["gross_pay"],
                        taxable=first["taxable_income"], amounts={1: D("387.50")})
    second = compute_line(LineInput(daily_rate=D("600"), days_worked=D("10")), specs,
                          cutoff=2, overtime_rate=D("1.25"), prior=prior)
    # Real month 13,800 -> MSC 14,000 -> 700; 700 - 387.50 already taken
    assert second["components"][0]["amount"] == 312.5
    estimated = compute_line(LineInput(daily_rate=D("600"), days_worked=D("10")), specs,
                             cutoff=2, overtime_rate=D("1.25"))
    assert estimated["components"][0]["amount"] == 300.0


def test_exclusions_overrides_schedules_and_vale():
    specs = _templates("sss", "withholding") + [
        ComponentSpec(id=10, name="Rice allowance", kind="earning", method="fixed",
                      amount=D("500"), pre_tax=True),
        ComponentSpec(id=11, name="Uniform", kind="deduction", method="fixed",
                      amount=D("150"), schedule="second_cutoff"),
        ComponentSpec(id=12, name="Damages", kind="deduction", method="manual"),
    ]
    result = compute_line(
        LineInput(
            daily_rate=D("500"), days_worked=D("2"), excluded={2},
            overrides={1: "50", 12: "75"}, outstanding_advance=D("5000"),
        ),
        specs, cutoff=1, overtime_rate=D("1.25"),
    )
    amounts = {c["name"]: c for c in result["components"]}
    assert "Withholding tax" not in amounts
    assert amounts["SSS"]["amount"] == 50.0 and amounts["SSS"]["overridden"]
    assert amounts["Uniform"]["amount"] == 0.0           # only on the 2nd cutoff
    assert amounts["Damages"]["amount"] == 75.0
    assert result["gross_pay"] == D("1500.00")
    # Vale takes what's left, never pushing net below zero
    assert result["advance_deduction"] == D("1375.00")
    assert result["net_pay"] == D("0.00")


def test_bracket_amount_edges():
    rows = COMPONENT_TEMPLATES[3]["brackets"]
    assert bracket_amount(rows, D("10416.99")) == 0
    assert bracket_amount(rows, D("10417")) == 0
    assert bracket_amount(rows, D("16667")) == D("937.50")


# ---------------------------------------------------------------- API


def _setup():
    app = _app()
    client = app.test_client()
    _, owner = _register(client)
    terminal = _json(client.get("/api/terminals/", headers=owner), 200)[0]
    shifts = _json(client.get(
        f"/api/cashier-shifts/?branch_id={terminal['branch_id']}", headers=owner), 200)
    shift = next(s for s in shifts if s["status"] == "open")
    return client, owner, terminal["branch_id"], shift


def _employee(client, headers, branch_id, name="Juan Dela Cruz", rate="600"):
    return _json(client.post("/api/payroll/employees", headers=headers, json={
        "branch_id": branch_id, "full_name": name, "daily_rate": rate, "position": "Butcher",
    }), 201)


def _add_templates(client, headers, *keys):
    templates = {t["key"]: t for t in _json(
        client.get("/api/payroll/component-templates", headers=headers), 200)}
    return [
        _json(client.post("/api/payroll/components", headers=headers, json=templates[k]), 201)
        for k in keys
    ]


def _run(client, headers, branch_id, cutoff=1, month=11):
    return _json(client.post("/api/payroll/runs", headers=headers, json={
        "branch_id": branch_id, "year": 2026, "month": month, "cutoff": cutoff,
    }), 201)


def _set_line(client, headers, run, employee_id, **fields):
    line = next(l for l in run["lines"] if l["employee_id"] == employee_id)
    return _json(client.patch(
        f"/api/payroll/runs/{run['id']}/lines/{line['id']}", headers=headers, json=fields), 200)


def _line(run, employee_id):
    return next(l for l in run["lines"] if l["employee_id"] == employee_id)


def test_pay_run_flow_locks_amounts_after_finalize():
    client, owner, branch_id, _ = _setup()
    juan = _employee(client, owner, branch_id)
    idle = _employee(client, owner, branch_id, name="Idle Person")
    sss, *_ = _add_templates(client, owner, "sss", "philhealth", "pagibig", "withholding")

    run = _run(client, owner, branch_id)
    assert (run["period_start"], run["period_end"]) == ("2026-11-01", "2026-11-15")
    assert {l["employee_id"] for l in run["lines"]} == {juan["id"], idle["id"]}
    run = _set_line(client, owner, run, juan["id"], days_worked="13", overtime_hours="2")
    assert _line(run, juan["id"])["net_pay"] == 7292.5

    duplicate = client.post("/api/payroll/runs", headers=owner, json={
        "branch_id": branch_id, "year": 2026, "month": 11, "cutoff": 1})
    assert duplicate.status_code == 409

    finalized = _json(client.post(f"/api/payroll/runs/{run['id']}/finalize", headers=owner), 200)
    assert finalized["status"] == "finalized"
    assert [l["employee_id"] for l in finalized["lines"]] == [juan["id"]]   # empty slip dropped
    assert {c["name"] for c in finalized["columns"]} == {
        "SSS", "PhilHealth", "Pag-IBIG", "Withholding tax"}

    # Editing a column later never changes a finalized run
    _json(client.patch(f"/api/payroll/components/{sss['id']}", headers=owner,
                       json={"rate": "10"}), 200)
    again = _json(client.get(f"/api/payroll/runs/{run['id']}", headers=owner), 200)
    assert _line(again, juan["id"])["net_pay"] == 7292.5
    locked = client.patch(f"/api/payroll/runs/{run['id']}/lines/{_line(again, juan['id'])['id']}",
                          headers=owner, json={"days_worked": "1"})
    assert locked.status_code == 409


def test_columns_can_be_removed_and_employees_excluded():
    client, owner, branch_id, _ = _setup()
    juan = _employee(client, owner, branch_id)
    sss, tax = _add_templates(client, owner, "sss", "withholding")
    run = _run(client, owner, branch_id)
    run = _set_line(client, owner, run, juan["id"], days_worked="13")
    assert {c["name"] for c in _line(run, juan["id"])["components"]} == {"SSS", "Withholding tax"}

    _json(client.patch(f"/api/payroll/employees/{juan['id']}", headers=owner,
                       json={"excluded_components": [tax["id"]]}), 200)
    _json(client.delete(f"/api/payroll/components/{sss['id']}", headers=owner), 200)
    run = _json(client.get(f"/api/payroll/runs/{run['id']}", headers=owner), 200)
    assert _line(run, juan["id"])["components"] == []
    assert _line(run, juan["id"])["net_pay"] == 7800.0


def test_vale_from_drawer_is_deducted_on_next_run():
    client, owner, branch_id, shift = _setup()
    product = _product(client, owner, price="1000.00", stock="10")
    _json(_sell(client, owner, product), 201)
    juan = _employee(client, owner, branch_id)

    too_much = client.post("/api/payroll/advances", headers=owner, json={
        "employee_id": juan["id"], "amount": "1000.01", "paid_from": "drawer",
        "cashier_shift_id": shift["id"]})
    assert too_much.status_code == 409
    vale = _json(client.post("/api/payroll/advances", headers=owner, json={
        "employee_id": juan["id"], "amount": "800", "paid_from": "drawer",
        "cashier_shift_id": shift["id"]}), 201)
    assert _json(client.get(f"/api/cashier-shifts/{shift['id']}", headers=owner),
                 200)["drawer_payouts"] == 800.0

    run = _run(client, owner, branch_id)
    run = _set_line(client, owner, run, juan["id"], days_worked="1")
    line = _line(run, juan["id"])
    assert line["advance_deduction"] == 600.0                # capped by pay
    assert line["net_pay"] == 0.0
    run = _set_line(client, owner, run, juan["id"], advance_deduction="250")
    assert _line(run, juan["id"])["net_pay"] == 350.0
    over = client.patch(f"/api/payroll/runs/{run['id']}/lines/{line['id']}", headers=owner,
                        json={"advance_deduction": "900"})
    assert over.status_code == 400

    _json(client.post(f"/api/payroll/runs/{run['id']}/finalize", headers=owner), 200)
    employees = _json(client.get("/api/payroll/employees", headers=owner), 200)
    assert next(e for e in employees if e["id"] == juan["id"])["outstanding_advance"] == 550.0
    blocked = client.post(f"/api/payroll/advances/{vale['id']}/void", headers=owner,
                          json={"reason": "Mistake"})
    assert blocked.status_code == 409


def test_salary_paid_from_drawer_counts_against_expected_cash():
    client, owner, branch_id, shift = _setup()
    product = _product(client, owner, price="1000.00", stock="10")
    _json(_sell(client, owner, product), 201)
    juan = _employee(client, owner, branch_id, rate="700")
    ana = _employee(client, owner, branch_id, name="Ana", rate="500")
    run = _run(client, owner, branch_id)
    run = _set_line(client, owner, run, juan["id"], days_worked="1")
    run = _set_line(client, owner, run, ana["id"], days_worked="1")
    run = _json(client.post(f"/api/payroll/runs/{run['id']}/finalize", headers=owner), 200)

    paid = _json(client.post(
        f"/api/payroll/runs/{run['id']}/lines/{_line(run, juan['id'])['id']}/pay",
        headers=owner, json={"paid_from": "drawer", "cashier_shift_id": shift["id"]}), 200)
    assert _line(paid, juan["id"])["paid_from"] == "drawer"
    # 1,000 sales - 700 paid out = 300 left; Ana's 500 doesn't fit
    short = client.post(
        f"/api/payroll/runs/{run['id']}/lines/{_line(run, ana['id'])['id']}/pay",
        headers=owner, json={"paid_from": "drawer", "cashier_shift_id": shift["id"]})
    assert short.status_code == 409
    _json(client.post(
        f"/api/payroll/runs/{run['id']}/lines/{_line(run, ana['id'])['id']}/pay",
        headers=owner, json={"paid_from": "separate", "payment_method": "gcash"}), 200)

    assert client.post(f"/api/payroll/runs/{run['id']}/void", headers=owner,
                       json={"reason": "x"}).status_code == 409
    closed = _json(client.post(f"/api/cashier-shifts/{shift['id']}/close", headers=owner,
                               json={"counted_cash": "300"}), 200)
    assert closed["expected_cash"] == 300.0
    undo = client.post(f"/api/payroll/runs/{run['id']}/lines/{_line(run, juan['id'])['id']}/unpay",
                       headers=owner)
    assert undo.status_code == 409


def test_second_cutoff_run_uses_finalized_first_cutoff():
    client, owner, branch_id, _ = _setup()
    juan = _employee(client, owner, branch_id)
    _add_templates(client, owner, "sss")
    first = _run(client, owner, branch_id, cutoff=1)
    first = _set_line(client, owner, first, juan["id"], days_worked="13")
    _json(client.post(f"/api/payroll/runs/{first['id']}/finalize", headers=owner), 200)
    second = _run(client, owner, branch_id, cutoff=2)
    assert (second["period_start"], second["period_end"]) == ("2026-11-16", "2026-11-30")
    second = _set_line(client, owner, second, juan["id"], days_worked="10")
    assert _line(second, juan["id"])["components"][0]["amount"] == 312.5


def test_payroll_access_is_owner_only_by_default():
    client, owner, branch_id, _ = _setup()
    _json(_create_staff(client, owner, "mia", "manager"), 201)
    _, manager = _login(client, "mia")
    assert client.get("/api/payroll/employees", headers=manager).status_code == 403

    staff = _json(client.get("/api/staff/", headers=owner), 200)
    mia = next(s for s in staff if s["username"] == "mia")
    _json(client.patch(f"/api/staff/{mia['membership_id']}", headers=owner,
                       json={"modules": mia["modules"] + ["payroll"]}), 200)
    assert client.get("/api/payroll/employees", headers=manager).status_code == 200

    _json(_create_staff(client, owner, "audrey", "auditor"), 201)
    audrey = next(s for s in _json(client.get("/api/staff/", headers=owner), 200)
                  if s["username"] == "audrey")
    refused = client.patch(f"/api/staff/{audrey['membership_id']}", headers=owner,
                           json={"modules": ["payroll"]})
    assert refused.status_code == 400


def test_payroll_is_isolated_between_organizations():
    client, owner, branch_id, _ = _setup()
    juan = _employee(client, owner, branch_id)
    run = _run(client, owner, branch_id)
    _, other = _register(client, email="other@example.com")
    assert _json(client.get("/api/payroll/employees", headers=other), 200) == []
    assert client.get(f"/api/payroll/runs/{run['id']}", headers=other).status_code == 404
    assert client.patch(f"/api/payroll/employees/{juan['id']}", headers=other,
                        json={"daily_rate": "1"}).status_code == 404
    assert client.post("/api/payroll/advances", headers=other, json={
        "employee_id": juan["id"], "amount": "10", "paid_from": "separate"}).status_code == 404
