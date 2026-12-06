from tests.test_compliance_expanded import _app, _json, _register
from tests.test_staff_management import _create_staff, _login

from models.branch import Branch
from models.db import db


def _second_branch(app, client, headers, name="Balanga"):
    org_id = _json(client.get("/api/auth/me", headers=headers), 200)["context"]["organization_id"]
    with app.app_context():
        branch = Branch(organization_id=org_id, code=name.upper()[:6], name=name)
        db.session.add(branch)
        db.session.commit()
        return branch.id


def test_single_branch_owner_sees_one_branch():
    app = _app()
    client = app.test_client()
    _, owner = _register(client)
    data = _json(client.get("/api/branches/", headers=owner), 200)
    assert len(data["branches"]) == 1
    assert data["fixed_branch_id"] is None


def test_org_wide_owner_picks_a_branch_in_a_multi_branch_org():
    app = _app()
    client = app.test_client()
    _, owner = _register(client)
    main_id = _json(client.get("/api/branches/", headers=owner), 200)["branches"][0]["id"]
    second_id = _second_branch(app, client, owner)

    ids = {b["id"] for b in _json(client.get("/api/branches/", headers=owner), 200)["branches"]}
    assert ids == {main_id, second_id}

    # Without a branch the server can't choose; with one it records there.
    missing = client.post("/api/suppliers/", headers=owner, json={"name": "No Branch"})
    assert missing.status_code == 400
    created = _json(client.post("/api/suppliers/", headers=owner, json={
        "name": "Picked", "branch_id": second_id}), 201)
    assert created["branch_id"] == second_id
    employee = _json(client.post("/api/payroll/employees", headers=owner, json={
        "full_name": "Ana", "daily_rate": "500", "branch_id": second_id}), 201)
    assert employee["branch_id"] == second_id
    run = _json(client.post("/api/payroll/runs", headers=owner, json={
        "year": 2026, "month": 11, "cutoff": 1, "branch_id": second_id}), 201)
    assert [l["employee_id"] for l in run["lines"]] == [employee["id"]]


def test_branch_tied_staff_only_see_their_branch():
    app = _app()
    client = app.test_client()
    _, owner = _register(client)
    second_id = _second_branch(app, client, owner)
    _json(_create_staff(client, owner, "mia", "manager", branch_id=second_id), 201)
    _, manager = _login(client, "mia")

    data = _json(client.get("/api/branches/", headers=manager), 200)
    assert [b["id"] for b in data["branches"]] == [second_id]
    assert data["fixed_branch_id"] == second_id


def test_branches_are_isolated_between_organizations():
    app = _app()
    client = app.test_client()
    _, owner = _register(client)
    _second_branch(app, client, owner)
    _, other = _register(client, email="other@example.com")
    mine = {b["id"] for b in _json(client.get("/api/branches/", headers=owner), 200)["branches"]}
    theirs = {b["id"] for b in _json(client.get("/api/branches/", headers=other), 200)["branches"]}
    assert len(theirs) == 1 and not mine & theirs
