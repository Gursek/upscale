from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from app import create_app
from models.branch import Branch
from models.branch_product import BranchProduct
from models.cashier_shift import CashierShift
from models.db import db
from models.machine_registration import MachineRegistration
from models.membership import Membership
from models.organization import Organization
from models.product import Product
from models.terminal import Terminal
from models.user import User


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
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        db.create_all()
        assert db.session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        yield app
        db.session.remove()
        db.drop_all()


def make_organization(slug):
    organization = Organization(
        slug=slug,
        display_name=f"{slug.title()} Demo Organization",
        legal_name=f"{slug.title()} Demo Organization OPC",
    )
    db.session.add(organization)
    db.session.flush()
    return organization


def make_branch(organization, code="MAIN"):
    branch = Branch(
        organization_id=organization.id,
        code=code,
        name=f"{code} Branch",
    )
    db.session.add(branch)
    db.session.flush()
    return branch


def make_user(email):
    user = User(
        email=email,
        password_hash="not-a-real-password-hash",
        business_name="Legacy Compatibility Business",
        created_at=datetime.now(timezone.utc),
    )
    db.session.add(user)
    db.session.flush()
    return user


def make_membership(organization, user, role="owner", branch=None):
    membership = Membership(
        organization_id=organization.id,
        user_id=user.id,
        branch_id=branch.id if branch else None,
        role=role,
        status="active",
    )
    db.session.add(membership)
    db.session.flush()
    return membership


def make_terminal(organization, branch, code="POS-001"):
    terminal = Terminal(
        organization_id=organization.id,
        branch_id=branch.id,
        code=code,
        name=f"{code} Terminal",
    )
    db.session.add(terminal)
    db.session.flush()
    return terminal


def test_complete_tenant_graph_and_branch_inventory(tenant_app):
    with tenant_app.app_context():
        organization = make_organization("tenant-a")
        branch = make_branch(organization)
        user = make_user("owner-a@example.invalid")
        membership = make_membership(organization, user)
        terminal = make_terminal(organization, branch)
        registration = MachineRegistration(
            organization_id=organization.id,
            branch_id=branch.id,
            terminal_id=terminal.id,
            authority="Generic registration authority",
            registration_type="software",
            software_license_number="TEST-LICENSE-A",
            status="active",
        )
        product = Product(
            user_id=user.id,
            organization_id=organization.id,
            name="Synthetic Product",
            category="retail",
            pricing_type="fixed",
            price="125.00",
            stock_quantity="10",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.session.add_all([registration, product])
        db.session.flush()
        branch_product = BranchProduct(
            organization_id=organization.id,
            branch_id=branch.id,
            product_id=product.id,
            stock_quantity="10",
            low_stock_threshold="2",
        )
        shift = CashierShift(
            organization_id=organization.id,
            branch_id=branch.id,
            terminal_id=terminal.id,
            cashier_membership_id=membership.id,
            opened_by_membership_id=membership.id,
            business_date=date(2026, 8, 16),
            opening_cash="1000.00",
        )
        db.session.add_all([branch_product, shift])
        db.session.commit()

        assert branch.organization is organization
        assert membership.user is user
        assert terminal.branch is branch
        assert registration.terminal is terminal
        assert branch_product.product is product
        assert shift.cashier_membership is membership


def test_partial_unique_membership_indexes(tenant_app):
    with tenant_app.app_context():
        organization = make_organization("membership-tenant")
        branch = make_branch(organization)
        user = make_user("member@example.invalid")
        make_membership(organization, user, role="manager")
        make_membership(organization, user, role="cashier", branch=branch)
        db.session.commit()

        db.session.add(Membership(
            organization_id=organization.id,
            user_id=user.id,
            role="auditor",
            status="active",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        db.session.add(Membership(
            organization_id=organization.id,
            user_id=user.id,
            branch_id=branch.id,
            role="cashier",
            status="active",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()


def test_owner_membership_must_be_organization_scoped(tenant_app):
    with tenant_app.app_context():
        organization = make_organization("owner-scope")
        branch = make_branch(organization)
        user = make_user("scoped-owner@example.invalid")
        db.session.add(Membership(
            organization_id=organization.id,
            user_id=user.id,
            branch_id=branch.id,
            role="owner",
            status="active",
        ))

        with pytest.raises(IntegrityError):
            db.session.commit()


def test_identity_and_branch_state_constraints(tenant_app):
    with tenant_app.app_context():
        organization = make_organization("state-constraints")
        db.session.commit()
        invalid_user = User(
            email="disabled-state@example.invalid",
            password_hash="not-a-real-password-hash",
            business_name="Legacy Compatibility Business",
            status="unknown",
            created_at=datetime.now(timezone.utc),
        )
        db.session.add(invalid_user)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        db.session.add(Branch(
            organization_id=organization.id,
            code="INVALID-CUTOFF",
            name="Invalid Cutoff Branch",
            business_day_cutoff="24:00",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()


@pytest.mark.parametrize("model_name", ["membership", "terminal"])
def test_branch_and_organization_must_match(tenant_app, model_name):
    with tenant_app.app_context():
        organization_a = make_organization(f"{model_name}-org-a")
        organization_b = make_organization(f"{model_name}-org-b")
        branch_a = make_branch(organization_a)
        user = make_user(f"{model_name}@example.invalid")

        if model_name == "membership":
            invalid = Membership(
                organization_id=organization_b.id,
                user_id=user.id,
                branch_id=branch_a.id,
                role="cashier",
                status="active",
            )
        else:
            invalid = Terminal(
                organization_id=organization_b.id,
                branch_id=branch_a.id,
                code="INVALID",
                name="Cross-tenant terminal",
            )
        db.session.add(invalid)

        with pytest.raises(IntegrityError):
            db.session.commit()


def test_machine_registration_enforces_terminal_tenant_and_one_active(tenant_app):
    with tenant_app.app_context():
        organization_a = make_organization("machine-org-a")
        organization_b = make_organization("machine-org-b")
        branch_a = make_branch(organization_a)
        branch_b = make_branch(organization_b)
        terminal_a = make_terminal(organization_a, branch_a)
        db.session.add(MachineRegistration(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            status="active",
        ))
        db.session.add(MachineRegistration(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            status="draft",
        ))
        db.session.commit()

        db.session.add(MachineRegistration(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            status="active",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        db.session.add(MachineRegistration(
            organization_id=organization_b.id,
            branch_id=branch_b.id,
            terminal_id=terminal_a.id,
            status="draft",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()


def test_cashier_shift_enforces_tenant_and_single_open_shift(tenant_app):
    with tenant_app.app_context():
        organization_a = make_organization("shift-org-a")
        organization_b = make_organization("shift-org-b")
        branch_a = make_branch(organization_a)
        branch_b = make_branch(organization_b)
        user_a = make_user("shift-a@example.invalid")
        user_b = make_user("shift-b@example.invalid")
        member_a = make_membership(organization_a, user_a)
        member_b = make_membership(organization_b, user_b)
        terminal_a = make_terminal(organization_a, branch_a)
        db.session.commit()

        opened_at = datetime(2026, 8, 16, 1, 0, tzinfo=timezone.utc)
        db.session.add(CashierShift(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            cashier_membership_id=member_a.id,
            opened_by_membership_id=member_a.id,
            business_date=date(2026, 8, 16),
            opened_at=opened_at,
            status="open",
        ))
        db.session.add(CashierShift(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            cashier_membership_id=member_a.id,
            opened_by_membership_id=member_a.id,
            closed_by_membership_id=member_a.id,
            business_date=date(2026, 8, 15),
            opened_at=opened_at - timedelta(days=1),
            closed_at=opened_at - timedelta(hours=12),
            status="closed",
        ))
        db.session.commit()

        db.session.add(CashierShift(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            cashier_membership_id=member_a.id,
            opened_by_membership_id=member_a.id,
            business_date=date(2026, 8, 16),
            status="open",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        db.session.add(CashierShift(
            organization_id=organization_a.id,
            branch_id=branch_a.id,
            terminal_id=terminal_a.id,
            cashier_membership_id=member_b.id,
            opened_by_membership_id=member_b.id,
            business_date=date(2026, 8, 17),
            status="closed",
            closed_at=datetime(2026, 8, 17, 10, 0, tzinfo=timezone.utc),
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()


def test_branch_product_requires_product_and_branch_in_same_tenant(tenant_app):
    with tenant_app.app_context():
        organization_a = make_organization("inventory-org-a")
        organization_b = make_organization("inventory-org-b")
        branch_b = make_branch(organization_b)
        user_a = make_user("inventory-a@example.invalid")
        product_a = Product(
            user_id=user_a.id,
            organization_id=organization_a.id,
            name="Tenant A Product",
            category="retail",
            pricing_type="fixed",
            price="50.00",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.session.add(product_a)
        db.session.commit()

        db.session.add(BranchProduct(
            organization_id=organization_b.id,
            branch_id=branch_b.id,
            product_id=product_a.id,
            stock_quantity="5",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
