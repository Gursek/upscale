from tests.test_compliance_expanded import _json
from tests.test_staff_management import _create_staff, _login, _setup
from models.audit_log import AuditLog


def test_owner_sets_a_display_name_and_it_replaces_the_email():
    app, client, owner = _setup()
    me = _json(client.get("/api/auth/me", headers=owner), 200)
    assert me["display_name"] == "owner@example.com"

    body = _json(client.put("/api/auth/me/profile", headers=owner, json={
        "display_name": "  Nena   Cruz ",
    }), 200)
    assert body["display_name"] == "Nena Cruz"
    assert _json(client.get("/api/auth/me", headers=owner), 200)["display_name"] == "Nena Cruz"

    with app.app_context():
        entry = AuditLog.query.filter_by(entity_type="user", action="update_profile").one()
        assert "owner@example.com" in entry.before_state
        assert "Nena Cruz" in entry.after_state


def test_staff_can_rename_themselves_without_settings_access():
    app, client, owner = _setup()
    _json(_create_staff(client, owner, "joy", "cashier"), 201)
    _, cashier = _login(client, "joy")

    body = _json(client.put("/api/auth/me/profile", headers=cashier, json={
        "display_name": "Joy Santos",
    }), 200)
    assert body["display_name"] == "Joy Santos"
    # The owner still has their own name.
    assert _json(client.get("/api/auth/me", headers=owner), 200)["display_name"] == "owner@example.com"


def test_blank_or_overlong_names_are_refused_and_saving_the_same_name_logs_nothing():
    app, client, owner = _setup()
    assert client.put("/api/auth/me/profile", headers=owner, json={"display_name": "   "}).status_code == 400
    assert client.put("/api/auth/me/profile", headers=owner, json={}).status_code == 400
    assert client.put("/api/auth/me/profile", headers=owner, json={"display_name": "x" * 151}).status_code == 400

    _json(client.put("/api/auth/me/profile", headers=owner, json={"display_name": "Nena"}), 200)
    _json(client.put("/api/auth/me/profile", headers=owner, json={"display_name": "Nena"}), 200)
    with app.app_context():
        assert AuditLog.query.filter_by(action="update_profile").count() == 1


def test_profile_needs_a_sign_in():
    _, client, _ = _setup()
    assert client.put("/api/auth/me/profile", json={"display_name": "Nobody"}).status_code == 401
