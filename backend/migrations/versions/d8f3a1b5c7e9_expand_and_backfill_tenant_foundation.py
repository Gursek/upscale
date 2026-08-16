"""expand and backfill tenant foundation

Revision ID: d8f3a1b5c7e9
Revises: c6e8f1a2b4d7
Create Date: 2026-08-16

This is the expand/backfill stage of the tenant migration. Legacy user_id
ownership columns remain in place so application cutover and constraint
hardening can be reviewed separately.
"""

from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from alembic import op
import sqlalchemy as sa


revision = "d8f3a1b5c7e9"
down_revision = "c6e8f1a2b4d7"
branch_labels = None
depends_on = None


ALLOWED_MEMBERSHIP_ROLES = {"owner", "manager", "cashier", "auditor"}


def _public_id(kind, user_id):
    return str(uuid5(NAMESPACE_URL, f"upscale/legacy/{kind}/{user_id}"))


def _validate_cutoff(value, user_id):
    cutoff = value or "00:00"
    if (
        len(cutoff) != 5
        or cutoff[2] != ":"
        or not cutoff[:2].isdigit()
        or not cutoff[3:].isdigit()
        or not 0 <= int(cutoff[:2]) <= 23
        or not 0 <= int(cutoff[3:]) <= 59
    ):
        raise RuntimeError(
            f"Cannot backfill user {user_id}: invalid business_day_cutoff {value!r}"
        )
    return cutoff


def _create_tenant_tables():
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("display_name", sa.String(length=150), nullable=False),
        sa.Column("legal_name", sa.String(length=150), nullable=True),
        sa.Column("tax_identifier", sa.String(length=30), nullable=True),
        sa.Column("default_currency", sa.String(length=3), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_organization_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("slug"),
    )

    op.create_table(
        "branches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("address", sa.String(length=255), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("business_day_cutoff", sa.String(length=5), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_branch_status",
        ),
        sa.CheckConstraint(
            "length(business_day_cutoff) = 5 AND "
            "substr(business_day_cutoff, 3, 1) = ':' AND "
            "substr(business_day_cutoff, 1, 2) >= '00' AND "
            "substr(business_day_cutoff, 1, 2) <= '23' AND "
            "substr(business_day_cutoff, 4, 2) >= '00' AND "
            "substr(business_day_cutoff, 4, 2) <= '59'",
            name="ck_branch_business_day_cutoff_format",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "code", name="uq_branch_org_code"),
        sa.UniqueConstraint("id", "organization_id", name="uq_branch_id_org"),
        sa.UniqueConstraint("public_id"),
    )

    op.create_table(
        "memberships",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=True),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("invited_by_user_id", sa.Integer(), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'manager', 'cashier', 'auditor')",
            name="ck_membership_role",
        ),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'revoked')",
            name="ck_membership_status",
        ),
        sa.CheckConstraint(
            "role <> 'owner' OR branch_id IS NULL",
            name="ck_membership_owner_org_scope",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_membership_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", name="uq_membership_id_org"),
    )
    op.create_index(
        "uq_membership_org_user_global",
        "memberships",
        ["organization_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NULL"),
        sqlite_where=sa.text("branch_id IS NULL"),
    )
    op.create_index(
        "uq_membership_org_user_branch",
        "memberships",
        ["organization_id", "user_id", "branch_id"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NOT NULL"),
        sqlite_where=sa.text("branch_id IS NOT NULL"),
    )

    op.create_table(
        "terminals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("installation_identifier", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'retired')",
            name="ck_terminal_status",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_terminal_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("installation_identifier"),
        sa.UniqueConstraint(
            "organization_id", "branch_id", "code", name="uq_terminal_branch_code"
        ),
        sa.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_terminal_id_org_branch"
        ),
        sa.UniqueConstraint("public_id"),
    )

    op.create_table(
        "machine_registrations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("authority", sa.String(length=100), nullable=True),
        sa.Column("registration_type", sa.String(length=50), nullable=True),
        sa.Column("registration_number", sa.String(length=100), nullable=True),
        sa.Column("machine_identifier", sa.String(length=100), nullable=True),
        sa.Column("hardware_serial_number", sa.String(length=100), nullable=True),
        sa.Column("software_license_number", sa.String(length=100), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'suspended', 'retired')",
            name="ck_machine_registration_status",
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_until IS NULL OR valid_until >= valid_from",
            name="ck_machine_registration_validity",
        ),
        sa.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_machine_registration_terminal_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_machine_registration_active_terminal",
        "machine_registrations",
        ["terminal_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "cashier_shifts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("cashier_membership_id", sa.Integer(), nullable=False),
        sa.Column("opened_by_membership_id", sa.Integer(), nullable=False),
        sa.Column("closed_by_membership_id", sa.Integer(), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opening_cash", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("expected_cash", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("counted_cash", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("cash_variance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('open', 'closed')", name="ck_cashier_shift_status"
        ),
        sa.CheckConstraint(
            "(status = 'open' AND closed_at IS NULL) OR "
            "(status = 'closed' AND closed_at IS NOT NULL)",
            name="ck_cashier_shift_closed_state",
        ),
        sa.CheckConstraint(
            "opening_cash >= 0 AND "
            "(expected_cash IS NULL OR expected_cash >= 0) AND "
            "(counted_cash IS NULL OR counted_cash >= 0)",
            name="ck_cashier_shift_nonnegative_cash",
        ),
        sa.CheckConstraint(
            "closed_at IS NULL OR closed_at >= opened_at",
            name="ck_cashier_shift_time_order",
        ),
        sa.ForeignKeyConstraint(
            ["cashier_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_cashier_org",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_closed_by_org",
        ),
        sa.ForeignKeyConstraint(
            ["opened_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_opened_by_org",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_terminal_tenant",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "id",
            "organization_id",
            "branch_id",
            "terminal_id",
            name="uq_cashier_shift_id_tenant_terminal",
        ),
    )
    op.create_index(
        "ix_cashier_shift_org_branch_business_date",
        "cashier_shifts",
        ["organization_id", "branch_id", "business_date"],
        unique=False,
    )
    op.create_index(
        "uq_cashier_shift_open_terminal",
        "cashier_shifts",
        ["terminal_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
        sqlite_where=sa.text("status = 'open'"),
    )


def _expand_existing_tables():
    op.add_column(
        "users",
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
    )
    op.add_column(
        "users",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_check_constraint(
        "ck_user_status", "users", "status IN ('active', 'disabled')"
    )

    op.add_column("products", sa.Column("organization_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        None,
        "products",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint("uq_product_id_org", "products", ["id", "organization_id"])

    op.create_table(
        "branch_products",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("price_override", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("stock_quantity", sa.Numeric(precision=10, scale=3), nullable=False),
        sa.Column("low_stock_threshold", sa.Numeric(precision=10, scale=3), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "price_override IS NULL OR price_override > 0",
            name="ck_branch_product_positive_price",
        ),
        sa.CheckConstraint(
            "stock_quantity >= 0 AND low_stock_threshold >= 0",
            name="ck_branch_product_nonnegative_stock",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_branch_product_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["product_id", "organization_id"],
            ["products.id", "products.organization_id"],
            ondelete="RESTRICT",
            name="fk_branch_product_product_org",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("branch_id", "product_id", name="uq_branch_product"),
    )

    tenant_specs = {
        "suppliers": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
        ],
        "invoices": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
            ("terminal_id", sa.Integer()),
            ("cashier_shift_id", sa.Integer()),
            ("created_by_membership_id", sa.Integer()),
        ],
        "audit_log": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
            ("terminal_record_id", sa.Integer()),
            ("actor_membership_id", sa.Integer()),
        ],
        "e_journal": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
            ("terminal_id", sa.Integer()),
            ("cashier_shift_id", sa.Integer()),
            ("created_by_membership_id", sa.Integer()),
        ],
        "x_readings": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
            ("terminal_id", sa.Integer()),
            ("cashier_shift_id", sa.Integer()),
            ("generated_by_membership_id", sa.Integer()),
        ],
        "z_readings": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
            ("terminal_id", sa.Integer()),
            ("generated_by_membership_id", sa.Integer()),
        ],
        "scale_readings": [
            ("organization_id", sa.Integer()),
            ("branch_id", sa.Integer()),
            ("terminal_id", sa.Integer()),
        ],
    }
    for table_name, columns in tenant_specs.items():
        for column_name, column_type in columns:
            op.add_column(table_name, sa.Column(column_name, column_type, nullable=True))

    branch_constraint_names = {
        "suppliers": "fk_supplier_branch_org",
        "invoices": "fk_invoice_branch_org",
        "audit_log": "fk_audit_log_branch_org",
        "e_journal": "fk_ejournal_branch_org",
        "x_readings": "fk_x_reading_branch_org",
        "z_readings": "fk_z_reading_branch_org",
        "scale_readings": "fk_scale_reading_branch_org",
    }
    for table_name, branch_constraint_name in branch_constraint_names.items():
        op.create_foreign_key(
            None,
            table_name,
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_foreign_key(
            branch_constraint_name,
            table_name,
            "branches",
            ["branch_id", "organization_id"],
            ["id", "organization_id"],
            ondelete="RESTRICT",
        )

    for table_name, terminal_column, constraint_name in (
        ("invoices", "terminal_id", "fk_invoice_terminal_tenant"),
        ("audit_log", "terminal_record_id", "fk_audit_log_terminal_tenant"),
        ("e_journal", "terminal_id", "fk_ejournal_terminal_tenant"),
        ("x_readings", "terminal_id", "fk_x_reading_terminal_tenant"),
        ("z_readings", "terminal_id", "fk_z_reading_terminal_tenant"),
        ("scale_readings", "terminal_id", "fk_scale_reading_terminal_tenant"),
    ):
        op.create_foreign_key(
            constraint_name,
            table_name,
            "terminals",
            [terminal_column, "organization_id", "branch_id"],
            ["id", "organization_id", "branch_id"],
            ondelete="RESTRICT",
        )

    for table_name, column_name, constraint_name in (
        ("invoices", "created_by_membership_id", "fk_invoice_created_by_org"),
        ("audit_log", "actor_membership_id", "fk_audit_log_actor_org"),
        ("e_journal", "created_by_membership_id", "fk_ejournal_created_by_org"),
        ("x_readings", "generated_by_membership_id", "fk_x_reading_generated_by_org"),
        ("z_readings", "generated_by_membership_id", "fk_z_reading_generated_by_org"),
    ):
        op.create_foreign_key(
            constraint_name,
            table_name,
            "memberships",
            [column_name, "organization_id"],
            ["id", "organization_id"],
            ondelete="RESTRICT",
        )

    for table_name, constraint_name in (
        ("invoices", "fk_invoice_cashier_shift_tenant"),
        ("e_journal", "fk_ejournal_cashier_shift_tenant"),
        ("x_readings", "fk_x_reading_cashier_shift_tenant"),
    ):
        op.create_foreign_key(
            constraint_name,
            table_name,
            "cashier_shifts",
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            ["id", "organization_id", "branch_id", "terminal_id"],
            ondelete="RESTRICT",
        )


def _backfill():
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    users = bind.execute(
        sa.text(
            """
            SELECT id, role, business_name, registered_name, business_address,
                   tin, business_day_cutoff, created_at,
                   machine_identification_number, machine_serial_number,
                   software_license_number, accreditation_number,
                   accreditation_date_issued, accreditation_valid_until
            FROM users
            ORDER BY id
            """
        )
    ).mappings().all()

    invalid_roles = sorted(
        {row["role"] for row in users if row["role"] not in ALLOWED_MEMBERSHIP_ROLES}
    )
    if invalid_roles:
        raise RuntimeError(
            "Cannot backfill memberships: unsupported existing user role(s): "
            + ", ".join(repr(role) for role in invalid_roles)
        )

    tenant_by_user = {}
    for user in users:
        user_id = user["id"]
        cutoff = _validate_cutoff(user["business_day_cutoff"], user_id)
        joined_at = user["created_at"] or now
        display_name = user["business_name"] or f"Legacy Organization {user_id}"

        organization_id = bind.execute(
            sa.text(
                """
                INSERT INTO organizations
                    (public_id, slug, display_name, legal_name, tax_identifier,
                     default_currency, timezone, status, created_at, updated_at)
                VALUES
                    (:public_id, :slug, :display_name, :legal_name, :tax_identifier,
                     'PHP', 'Asia/Manila', 'active', :now, :now)
                RETURNING id
                """
            ),
            {
                "public_id": _public_id("organization", user_id),
                "slug": f"legacy-user-{user_id}",
                "display_name": display_name,
                "legal_name": user["registered_name"],
                "tax_identifier": user["tin"],
                "now": now,
            },
        ).scalar_one()

        branch_id = bind.execute(
            sa.text(
                """
                INSERT INTO branches
                    (organization_id, public_id, code, name, address, timezone,
                     business_day_cutoff, status, created_at, updated_at)
                VALUES
                    (:organization_id, :public_id, 'MAIN', 'Main Branch', :address,
                     'Asia/Manila', :cutoff, 'active', :now, :now)
                RETURNING id
                """
            ),
            {
                "organization_id": organization_id,
                "public_id": _public_id("branch", user_id),
                "address": user["business_address"],
                "cutoff": cutoff,
                "now": now,
            },
        ).scalar_one()

        membership_id = bind.execute(
            sa.text(
                """
                INSERT INTO memberships
                    (organization_id, user_id, branch_id, role, status, joined_at,
                     created_at, updated_at)
                VALUES
                    (:organization_id, :user_id, NULL, :role, 'active', :joined_at,
                     :now, :now)
                RETURNING id
                """
            ),
            {
                "organization_id": organization_id,
                "user_id": user_id,
                "role": user["role"],
                "joined_at": joined_at,
                "now": now,
            },
        ).scalar_one()

        terminal_id = bind.execute(
            sa.text(
                """
                INSERT INTO terminals
                    (organization_id, branch_id, public_id, code, name, status,
                     created_at, updated_at)
                VALUES
                    (:organization_id, :branch_id, :public_id, 'POS-001',
                     'Default POS Terminal', 'active', :now, :now)
                RETURNING id
                """
            ),
            {
                "organization_id": organization_id,
                "branch_id": branch_id,
                "public_id": _public_id("terminal", user_id),
                "now": now,
            },
        ).scalar_one()

        bind.execute(
            sa.text(
                """
                INSERT INTO machine_registrations
                    (organization_id, branch_id, terminal_id, registration_type,
                     registration_number, machine_identifier,
                     hardware_serial_number, software_license_number, issued_on,
                     valid_from, valid_until, status, created_at, updated_at)
                VALUES
                    (:organization_id, :branch_id, :terminal_id, 'software',
                     :registration_number, :machine_identifier,
                     :hardware_serial_number, :software_license_number, :issued_on,
                     :valid_from, :valid_until, 'draft', :now, :now)
                """
            ),
            {
                "organization_id": organization_id,
                "branch_id": branch_id,
                "terminal_id": terminal_id,
                "registration_number": user["accreditation_number"],
                "machine_identifier": user["machine_identification_number"],
                "hardware_serial_number": user["machine_serial_number"],
                "software_license_number": user["software_license_number"],
                "issued_on": user["accreditation_date_issued"],
                "valid_from": user["accreditation_date_issued"],
                "valid_until": user["accreditation_valid_until"],
                "now": now,
            },
        )
        tenant_by_user[user_id] = {
            "organization_id": organization_id,
            "branch_id": branch_id,
            "membership_id": membership_id,
            "terminal_id": terminal_id,
        }

    bind.execute(
        sa.text(
            "UPDATE users SET status = 'active', "
            "updated_at = COALESCE(created_at, :now)"
        ),
        {"now": now},
    )

    for user_id, tenant in tenant_by_user.items():
        common = {"user_id": user_id, **tenant}
        bind.execute(
            sa.text(
                "UPDATE products SET organization_id = :organization_id "
                "WHERE user_id = :user_id"
            ),
            common,
        )
        bind.execute(
            sa.text(
                """
                INSERT INTO branch_products
                    (organization_id, branch_id, product_id, price_override,
                     stock_quantity, low_stock_threshold, is_active, is_archived,
                     archived_at, created_at, updated_at)
                SELECT :organization_id, :branch_id, id, NULL,
                       COALESCE(stock_quantity, 0), COALESCE(low_stock_threshold, 0),
                       COALESCE(is_active, TRUE), COALESCE(is_archived, FALSE),
                       archived_at, COALESCE(created_at, :now),
                       COALESCE(updated_at, created_at, :now)
                FROM products
                WHERE user_id = :user_id
                """
            ),
            {**common, "now": now},
        )
        bind.execute(
            sa.text(
                "UPDATE suppliers SET organization_id = :organization_id, "
                "branch_id = :branch_id WHERE user_id = :user_id"
            ),
            common,
        )

        for table_name, actor_column in (
            ("invoices", "created_by_membership_id"),
            ("audit_log", "actor_membership_id"),
            ("e_journal", "created_by_membership_id"),
            ("x_readings", "generated_by_membership_id"),
            ("z_readings", "generated_by_membership_id"),
        ):
            terminal_column = (
                "terminal_record_id" if table_name == "audit_log" else "terminal_id"
            )
            bind.execute(
                sa.text(
                    f"UPDATE {table_name} "
                    "SET organization_id = :organization_id, branch_id = :branch_id, "
                    f"{terminal_column} = :terminal_id, "
                    f"{actor_column} = :membership_id "
                    "WHERE user_id = :user_id"
                ),
                common,
            )

        bind.execute(
            sa.text(
                "UPDATE scale_readings "
                "SET organization_id = :organization_id, branch_id = :branch_id, "
                "terminal_id = :terminal_id WHERE user_id = :user_id"
            ),
            common,
        )


def upgrade():
    _create_tenant_tables()
    _expand_existing_tables()
    _backfill()
    op.alter_column("users", "status", server_default=None)
    op.alter_column("users", "updated_at", server_default=None)


def downgrade():
    for table_name, constraint_name in (
        ("x_readings", "fk_x_reading_cashier_shift_tenant"),
        ("e_journal", "fk_ejournal_cashier_shift_tenant"),
        ("invoices", "fk_invoice_cashier_shift_tenant"),
    ):
        op.drop_constraint(constraint_name, table_name, type_="foreignkey")

    for table_name, constraint_name in (
        ("z_readings", "fk_z_reading_generated_by_org"),
        ("x_readings", "fk_x_reading_generated_by_org"),
        ("e_journal", "fk_ejournal_created_by_org"),
        ("audit_log", "fk_audit_log_actor_org"),
        ("invoices", "fk_invoice_created_by_org"),
    ):
        op.drop_constraint(constraint_name, table_name, type_="foreignkey")

    for table_name, constraint_name in (
        ("scale_readings", "fk_scale_reading_terminal_tenant"),
        ("z_readings", "fk_z_reading_terminal_tenant"),
        ("x_readings", "fk_x_reading_terminal_tenant"),
        ("e_journal", "fk_ejournal_terminal_tenant"),
        ("audit_log", "fk_audit_log_terminal_tenant"),
        ("invoices", "fk_invoice_terminal_tenant"),
    ):
        op.drop_constraint(constraint_name, table_name, type_="foreignkey")

    branch_constraint_names = {
        "suppliers": "fk_supplier_branch_org",
        "invoices": "fk_invoice_branch_org",
        "audit_log": "fk_audit_log_branch_org",
        "e_journal": "fk_ejournal_branch_org",
        "x_readings": "fk_x_reading_branch_org",
        "z_readings": "fk_z_reading_branch_org",
        "scale_readings": "fk_scale_reading_branch_org",
    }
    for table_name, constraint_name in branch_constraint_names.items():
        op.drop_constraint(constraint_name, table_name, type_="foreignkey")

    tenant_columns = {
        "scale_readings": ["terminal_id", "branch_id", "organization_id"],
        "z_readings": [
            "generated_by_membership_id",
            "terminal_id",
            "branch_id",
            "organization_id",
        ],
        "x_readings": [
            "generated_by_membership_id",
            "cashier_shift_id",
            "terminal_id",
            "branch_id",
            "organization_id",
        ],
        "e_journal": [
            "created_by_membership_id",
            "cashier_shift_id",
            "terminal_id",
            "branch_id",
            "organization_id",
        ],
        "audit_log": [
            "actor_membership_id",
            "terminal_record_id",
            "branch_id",
            "organization_id",
        ],
        "invoices": [
            "created_by_membership_id",
            "cashier_shift_id",
            "terminal_id",
            "branch_id",
            "organization_id",
        ],
        "suppliers": ["branch_id", "organization_id"],
    }
    for table_name, columns in tenant_columns.items():
        for column_name in columns:
            op.drop_column(table_name, column_name)

    op.drop_table("branch_products")
    op.drop_constraint("uq_product_id_org", "products", type_="unique")
    op.drop_column("products", "organization_id")
    op.drop_constraint("ck_user_status", "users", type_="check")
    op.drop_column("users", "updated_at")
    op.drop_column("users", "status")

    op.drop_index("uq_cashier_shift_open_terminal", table_name="cashier_shifts")
    op.drop_index("ix_cashier_shift_org_branch_business_date", table_name="cashier_shifts")
    op.drop_table("cashier_shifts")
    op.drop_index(
        "uq_machine_registration_active_terminal", table_name="machine_registrations"
    )
    op.drop_table("machine_registrations")
    op.drop_table("terminals")
    op.drop_index("uq_membership_org_user_branch", table_name="memberships")
    op.drop_index("uq_membership_org_user_global", table_name="memberships")
    op.drop_table("memberships")
    op.drop_table("branches")
    op.drop_table("organizations")
