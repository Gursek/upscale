"""Staff accounts, stock-counter role and per-member module access.

Revision ID: c7a1e5f3b9d2
Revises: b5e9d3c1a7f4
Create Date: 2026-12-06

* organizations.account_user_id: the user row holding the business profile
  and invoice counters, backfilled from each organization's earliest owner
  membership. Staff act on behalf of this account.
* users: email becomes optional (staff may sign in with a username only);
  adds username, display_name and must_change_password.
* memberships: adds 'stock_counter' to the allowed roles, module_grants
  (NULL = role preset) and quick-switch PIN fields.

Additive except the relaxed users.email NOT NULL. The downgrade refuses to
run while any user has no email or any member holds the stock_counter role.
"""

from alembic import op
import sqlalchemy as sa


revision = "c7a1e5f3b9d2"
down_revision = "b5e9d3c1a7f4"
branch_labels = None
depends_on = None


OLD_ROLES = "role IN ('owner', 'manager', 'cashier', 'auditor')"
NEW_ROLES = "role IN ('owner', 'manager', 'cashier', 'stock_counter', 'auditor')"


def upgrade():
    op.add_column(
        "organizations", sa.Column("account_user_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_organization_account_user",
        "organizations",
        "users",
        ["account_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        """
        UPDATE organizations AS o
        SET account_user_id = (
            SELECT m.user_id FROM memberships AS m
            WHERE m.organization_id = o.id AND m.role = 'owner'
            ORDER BY m.id
            LIMIT 1
        )
        WHERE o.account_user_id IS NULL
        """
    )

    op.add_column("users", sa.Column("username", sa.String(length=50), nullable=True))
    op.add_column("users", sa.Column("display_name", sa.String(length=150), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_unique_constraint("uq_users_username", "users", ["username"])
    op.alter_column("users", "email", existing_type=sa.String(length=120), nullable=True)
    op.create_check_constraint(
        "ck_user_login_identifier", "users", "email IS NOT NULL OR username IS NOT NULL"
    )

    op.add_column("memberships", sa.Column("module_grants", sa.Text(), nullable=True))
    op.add_column("memberships", sa.Column("pin_hash", sa.String(length=255), nullable=True))
    op.add_column(
        "memberships",
        sa.Column(
            "pin_failed_attempts", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "memberships",
        sa.Column("pin_locked_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint("ck_membership_role", "memberships", type_="check")
    op.create_check_constraint("ck_membership_role", "memberships", NEW_ROLES)


def downgrade():
    bind = op.get_bind()
    blockers = bind.execute(sa.text(
        "SELECT "
        "(SELECT COUNT(*) FROM users WHERE email IS NULL) + "
        "(SELECT COUNT(*) FROM memberships WHERE role = 'stock_counter')"
    )).scalar()
    if blockers:
        raise RuntimeError(
            "Cannot downgrade: username-only users or stock_counter members exist"
        )

    op.drop_constraint("ck_membership_role", "memberships", type_="check")
    op.create_check_constraint("ck_membership_role", "memberships", OLD_ROLES)
    op.drop_column("memberships", "pin_locked_until")
    op.drop_column("memberships", "pin_failed_attempts")
    op.drop_column("memberships", "pin_hash")
    op.drop_column("memberships", "module_grants")

    op.drop_constraint("ck_user_login_identifier", "users", type_="check")
    op.alter_column("users", "email", existing_type=sa.String(length=120), nullable=False)
    op.drop_constraint("uq_users_username", "users", type_="unique")
    op.drop_column("users", "must_change_password")
    op.drop_column("users", "display_name")
    op.drop_column("users", "username")

    op.drop_constraint("fk_organization_account_user", "organizations", type_="foreignkey")
    op.drop_column("organizations", "account_user_id")
