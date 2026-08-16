import pytest
from flask_jwt_extended import create_access_token, decode_token

from app import create_app
from models.branch import Branch
from models.db import db
from models.membership import Membership
from models.organization import Organization
from models.user import User


PASSWORD = "Strong1!"


@pytest.fixture
def auth_app(monkeypatch):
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


def register(client, email):
    response = client.post("/api/auth/register", json={
        "email": email,
        "password": PASSWORD,
        "business_name": f"Business for {email}",
    })
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def login(client, email, **selection):
    return client.post("/api/auth/login", json={
        "email": email,
        "password": PASSWORD,
        **selection,
    })


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_single_membership_auto_selects_and_tokens_carry_database_context(auth_app):
    client = auth_app.test_client()
    registered = register(client, "single-context@example.invalid")

    response = login(client, "single-context@example.invalid")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["user"]["context"] == registered["user"]["context"]

    with auth_app.app_context():
        access_claims = decode_token(payload["access_token"])
        refresh_claims = decode_token(payload["refresh_token"])

    expected = registered["user"]["context"]
    for claims in (access_claims, refresh_claims):
        assert claims["membership_id"] == expected["membership_id"]
        assert claims["organization_id"] == expected["organization_id"]
        assert claims["branch_id"] is None
        assert "role" not in claims

    refreshed = client.post(
        "/api/auth/refresh",
        headers=bearer(payload["refresh_token"]),
    )
    assert refreshed.status_code == 200
    with auth_app.app_context():
        refreshed_claims = decode_token(refreshed.get_json()["access_token"])
    assert refreshed_claims["membership_id"] == expected["membership_id"]
    assert refreshed_claims["organization_id"] == expected["organization_id"]


def test_multiple_memberships_require_explicit_selection(auth_app):
    client = auth_app.test_client()
    registered = register(client, "multi-context@example.invalid")
    user_id = registered["user"]["id"]

    with auth_app.app_context():
        organization = Organization(
            slug="second-organization",
            display_name="Second Organization",
        )
        db.session.add(organization)
        db.session.flush()
        second_membership = Membership(
            organization_id=organization.id,
            user_id=user_id,
            role="owner",
            status="active",
        )
        db.session.add(second_membership)
        db.session.commit()
        second_membership_id = second_membership.id
        second_organization_id = organization.id

    selection = login(client, "multi-context@example.invalid")
    assert selection.status_code == 200
    selection_payload = selection.get_json()
    assert selection_payload["requires_context_selection"] is True
    assert len(selection_payload["contexts"]) == 2
    assert "access_token" not in selection_payload
    assert "refresh_token" not in selection_payload

    selected = login(
        client,
        "multi-context@example.invalid",
        membership_id=second_membership_id,
    )
    assert selected.status_code == 200
    assert selected.get_json()["user"]["context"]["organization_id"] == second_organization_id


def test_membership_cannot_be_selected_or_rebound_across_organizations(auth_app):
    client = auth_app.test_client()
    first = register(client, "first-user@example.invalid")
    second = register(client, "second-user@example.invalid")

    rejected_selection = login(
        client,
        "first-user@example.invalid",
        membership_id=second["user"]["context"]["membership_id"],
    )
    assert rejected_selection.status_code == 403

    with auth_app.app_context():
        forged = create_access_token(
            identity=str(first["user"]["id"]),
            additional_claims={
                "membership_id": first["user"]["context"]["membership_id"],
                "organization_id": second["user"]["context"]["organization_id"],
                "branch_id": None,
            },
        )

    rejected_request = client.get("/api/auth/me", headers=bearer(forged))
    assert rejected_request.status_code == 401
    assert "context" in rejected_request.get_json()["error"].lower()


def test_legacy_unscoped_token_requires_reauthentication(auth_app):
    client = auth_app.test_client()
    registered = register(client, "legacy-token@example.invalid")

    with auth_app.app_context():
        legacy_token = create_access_token(identity=str(registered["user"]["id"]))

    response = client.get("/api/auth/me", headers=bearer(legacy_token))
    assert response.status_code == 401


def test_branch_membership_cannot_select_or_act_outside_its_branch(auth_app):
    client = auth_app.test_client()
    registered = register(client, "branch-cashier@example.invalid")

    with auth_app.app_context():
        membership = Membership.query.filter_by(
            user_id=registered["user"]["id"]
        ).one()
        first_branch = Branch.query.filter_by(
            organization_id=membership.organization_id,
            code="MAIN",
        ).one()
        second_branch = Branch(
            organization_id=membership.organization_id,
            code="SECOND",
            name="Second Branch",
        )
        db.session.add(second_branch)
        db.session.flush()
        membership.role = "cashier"
        membership.branch_id = first_branch.id
        db.session.commit()
        membership_id = membership.id
        organization_id = membership.organization_id
        first_branch_id = first_branch.id
        second_branch_id = second_branch.id

    rejected_selection = login(
        client,
        "branch-cashier@example.invalid",
        membership_id=membership_id,
        branch_id=second_branch_id,
    )
    assert rejected_selection.status_code == 403

    selected = login(
        client,
        "branch-cashier@example.invalid",
        membership_id=membership_id,
    )
    assert selected.status_code == 200
    token = selected.get_json()["access_token"]
    assert selected.get_json()["user"]["context"]["branch_id"] == first_branch_id

    # User.role is still owner; the authorization decision must use the current
    # membership role reloaded from the database.
    owner_only = client.post("/api/auth/logout-all", headers=bearer(token))
    assert owner_only.status_code == 403

    with auth_app.app_context():
        forged = create_access_token(
            identity=str(registered["user"]["id"]),
            additional_claims={
                "membership_id": membership_id,
                "organization_id": organization_id,
                "branch_id": second_branch_id,
            },
        )
    rejected_request = client.get("/api/auth/me", headers=bearer(forged))
    assert rejected_request.status_code == 401


def test_deactivated_membership_rejects_an_already_issued_jwt(auth_app):
    client = auth_app.test_client()
    registered = register(client, "revoked-membership@example.invalid")
    token = registered["access_token"]

    with auth_app.app_context():
        membership = Membership.query.filter_by(
            user_id=registered["user"]["id"]
        ).one()
        membership.status = "revoked"
        db.session.commit()

    response = client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 401
    refresh_response = client.post(
        "/api/auth/refresh",
        headers=bearer(registered["refresh_token"]),
    )
    assert refresh_response.status_code == 401


@pytest.mark.parametrize("inactive_record", ["user", "organization", "branch"])
def test_every_request_revalidates_active_context_records(auth_app, inactive_record):
    client = auth_app.test_client()
    registered = register(client, f"inactive-{inactive_record}@example.invalid")

    with auth_app.app_context():
        membership = Membership.query.filter_by(
            user_id=registered["user"]["id"]
        ).one()
        if inactive_record == "branch":
            branch = Branch.query.filter_by(
                organization_id=membership.organization_id,
                code="MAIN",
            ).one()
            membership.role = "cashier"
            membership.branch_id = branch.id
            db.session.commit()
        else:
            branch = None

    if inactive_record == "branch":
        selected = login(client, f"inactive-{inactive_record}@example.invalid")
        assert selected.status_code == 200
        token = selected.get_json()["access_token"]
    else:
        token = registered["access_token"]

    with auth_app.app_context():
        membership = Membership.query.filter_by(
            user_id=registered["user"]["id"]
        ).one()
        if inactive_record == "user":
            User.query.filter_by(id=membership.user_id).one().status = "disabled"
        elif inactive_record == "organization":
            membership.organization.status = "suspended"
        else:
            membership.branch.status = "inactive"
        db.session.commit()

    response = client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 401
