from datetime import date, datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateIndex

from app import create_app
from models.branch import Branch
from models.cashier_shift import CashierShift
from models.cashier_shift_adjustment import CashierShiftAdjustment
from models.db import db
from models.invoice import Invoice
from models.membership import Membership
from models.organization import Organization
from models.terminal import Terminal
from models.user import User


@pytest.fixture
def accounting_app(monkeypatch):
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
        yield app
        db.session.remove()
        db.drop_all()


def make_tenant(slug):
    organization = Organization(slug=slug, display_name=f"{slug} organization")
    db.session.add(organization)
    db.session.flush()
    branch = Branch(
        organization_id=organization.id,
        code="MAIN",
        name="Main Branch",
    )
    user = User(
        email=f"{slug}@example.invalid",
        password_hash="not-a-real-password-hash",
        business_name=f"{slug} business",
        created_at=datetime.now(timezone.utc),
    )
    db.session.add_all([branch, user])
    db.session.flush()
    membership = Membership(
        organization_id=organization.id,
        user_id=user.id,
        role="owner",
        status="active",
    )
    terminal = Terminal(
        organization_id=organization.id,
        branch_id=branch.id,
        code="POS-001",
        name="Default terminal",
    )
    db.session.add_all([membership, terminal])
    db.session.flush()
    shift = CashierShift(
        organization_id=organization.id,
        branch_id=branch.id,
        terminal_id=terminal.id,
        cashier_membership_id=membership.id,
        opened_by_membership_id=membership.id,
        closed_by_membership_id=membership.id,
        business_date=date(2026, 8, 19),
        status="closed",
        opened_at=datetime(2026, 8, 19, 8, 0, tzinfo=timezone.utc),
        closed_at=datetime(2026, 8, 19, 9, 0, tzinfo=timezone.utc),
        opening_cash="0.00",
        expected_cash="24.00",
        counted_cash="24.00",
        cash_variance="0.00",
    )
    db.session.add(shift)
    db.session.flush()
    return organization, branch, user, membership, terminal, shift


def make_invoice(tenant, number, client_transaction_id=None):
    organization, branch, user, membership, terminal, shift = tenant
    invoice = Invoice(
        user_id=user.id,
        organization_id=organization.id,
        branch_id=branch.id,
        terminal_id=terminal.id,
        cashier_shift_id=shift.id,
        created_by_membership_id=membership.id,
        client_transaction_id=client_transaction_id,
        client_captured_at=datetime(2026, 8, 19, 8, 30, tzinfo=timezone.utc),
        request_fingerprint="a" * 64 if client_transaction_id else None,
        invoice_number=number,
        seller_snapshot_json="{}",
        subtotal="24.00",
        total_amount="24.00",
        status="voided",
        voided_at=datetime(2026, 8, 19, 9, 5, tzinfo=timezone.utc),
        voided_reason="Post-close test void",
    )
    db.session.add(invoice)
    db.session.flush()
    return invoice


def make_adjustment(tenant, invoice, event_key="invoice:void:test"):
    organization, branch, _user, membership, terminal, shift = tenant
    return CashierShiftAdjustment(
        organization_id=organization.id,
        branch_id=branch.id,
        terminal_id=terminal.id,
        cashier_shift_id=shift.id,
        created_by_membership_id=membership.id,
        source_invoice_id=invoice.id,
        adjustment_type="void",
        source_event_key=event_key,
        amount_delta="-24.00",
        reason="Post-close test void",
        occurred_at=datetime(2026, 8, 19, 9, 5, tzinfo=timezone.utc),
        snapshot_json='{"test": true}',
    )


def test_client_transaction_id_is_unique_within_organization(accounting_app):
    with accounting_app.app_context():
        tenant_a = make_tenant("idempotency-a")
        tenant_b = make_tenant("idempotency-b")
        transaction_id = "11111111-1111-4111-8111-111111111111"
        make_invoice(tenant_a, "000001", transaction_id)
        db.session.commit()

        with pytest.raises(IntegrityError):
            make_invoice(tenant_a, "000002", transaction_id)
        db.session.rollback()

        make_invoice(tenant_b, "000001", transaction_id)
        db.session.commit()


def test_shift_adjustment_is_tenant_bound_and_event_unique(accounting_app):
    with accounting_app.app_context():
        tenant_a = make_tenant("adjustment-a")
        tenant_b = make_tenant("adjustment-b")
        invoice = make_invoice(tenant_a, "000001")
        adjustment = make_adjustment(tenant_a, invoice)
        db.session.add(adjustment)
        db.session.commit()

        db.session.add(make_adjustment(tenant_a, invoice))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        cross_tenant = make_adjustment(tenant_a, invoice, "invoice:void:cross-tenant")
        cross_tenant.organization_id = tenant_b[0].id
        db.session.add(cross_tenant)
        with pytest.raises(IntegrityError):
            db.session.commit()


def test_client_transaction_partial_index_compiles_for_supported_databases():
    index = next(
        item
        for item in Invoice.__table__.indexes
        if item.name == "uq_invoice_org_client_transaction"
    )
    postgres_sql = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
    sqlite_sql = str(CreateIndex(index).compile(dialect=sqlite.dialect()))

    assert "WHERE client_transaction_id IS NOT NULL" in postgres_sql
    assert "WHERE client_transaction_id IS NOT NULL" in sqlite_sql


def load_migration_module():
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "a4d6e8f0b2c3_add_offline_identity_and_shift_adjustments.py"
    )
    spec = spec_from_file_location("offline_shift_migration", path)
    module = module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_migration_backfills_only_post_close_voids():
    engine = sa.create_engine("sqlite:///:memory:")
    metadata = sa.MetaData()
    sa.Table(
        "cashier_shifts",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organization_id", sa.Integer, nullable=False),
        sa.Column("branch_id", sa.Integer, nullable=False),
        sa.Column("terminal_id", sa.Integer, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("expected_cash", sa.Numeric(14, 2)),
        sa.Column("counted_cash", sa.Numeric(14, 2)),
        sa.Column("cash_variance", sa.Numeric(14, 2)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
    )
    sa.Table(
        "invoices",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organization_id", sa.Integer, nullable=False),
        sa.Column("branch_id", sa.Integer, nullable=False),
        sa.Column("terminal_id", sa.Integer, nullable=False),
        sa.Column("cashier_shift_id", sa.Integer, nullable=False),
        sa.Column("created_by_membership_id", sa.Integer),
        sa.Column("payment_mode", sa.String(20)),
        sa.Column("total_amount", sa.Numeric(14, 2)),
        sa.Column("status", sa.String(20)),
        sa.Column("voided_at", sa.DateTime(timezone=True)),
        sa.Column("voided_reason", sa.Text),
    )
    adjustments = sa.Table(
        "cashier_shift_adjustments",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organization_id", sa.Integer, nullable=False),
        sa.Column("branch_id", sa.Integer, nullable=False),
        sa.Column("terminal_id", sa.Integer, nullable=False),
        sa.Column("cashier_shift_id", sa.Integer, nullable=False),
        sa.Column("created_by_membership_id", sa.Integer),
        sa.Column("source_invoice_id", sa.Integer, nullable=False),
        sa.Column("adjustment_type", sa.String(30), nullable=False),
        sa.Column("source_event_key", sa.String(100), nullable=False),
        sa.Column("amount_delta", sa.Numeric(14, 2), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot_json", sa.Text, nullable=False),
    )
    metadata.create_all(engine)

    closed_at = datetime(2026, 8, 19, 9, 0, tzinfo=timezone.utc)
    with engine.begin() as connection:
        connection.execute(metadata.tables["cashier_shifts"].insert(), {
            "id": 12,
            "organization_id": 6,
            "branch_id": 6,
            "terminal_id": 6,
            "status": "closed",
            "expected_cash": "24.00",
            "counted_cash": "24.00",
            "cash_variance": "0.00",
            "closed_at": closed_at,
        })
        connection.execute(metadata.tables["invoices"].insert(), [
            {
                "id": 48,
                "organization_id": 6,
                "branch_id": 6,
                "terminal_id": 6,
                "cashier_shift_id": 12,
                "created_by_membership_id": 6,
                "payment_mode": "cash",
                "total_amount": "24.00",
                "status": "voided",
                "voided_at": closed_at + timedelta(minutes=5),
                "voided_reason": "Offline test sale incorrectly reassigned from closed shift",
            },
            {
                "id": 49,
                "organization_id": 6,
                "branch_id": 6,
                "terminal_id": 6,
                "cashier_shift_id": 12,
                "created_by_membership_id": 6,
                "payment_mode": "cash",
                "total_amount": "12.00",
                "status": "voided",
                "voided_at": closed_at - timedelta(minutes=5),
                "voided_reason": "Pre-close void",
            },
            {
                "id": 50,
                "organization_id": 6,
                "branch_id": 6,
                "terminal_id": 6,
                "cashier_shift_id": 12,
                "created_by_membership_id": 6,
                "payment_mode": "cash",
                "total_amount": "12.00",
                "status": "active",
                "voided_at": None,
                "voided_reason": None,
            },
        ])

        migration = load_migration_module()
        assert migration.down_revision == "f2c4e6a8b0d1"
        migration._backfill_post_close_void_adjustments(connection)
        rows = connection.execute(sa.select(adjustments)).mappings().all()

    assert len(rows) == 1
    assert rows[0]["source_invoice_id"] == 48
    assert rows[0]["source_event_key"] == "invoice:void:48"
    assert rows[0]["amount_delta"] == pytest.approx(-24)
    assert rows[0]["reason"] == "Offline test sale incorrectly reassigned from closed shift"
