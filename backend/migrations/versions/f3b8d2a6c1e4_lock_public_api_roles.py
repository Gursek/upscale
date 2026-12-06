"""Close the database to Supabase's public API roles.

Revision ID: f3b8d2a6c1e4
Revises: d7a1c3e5f9b2
Create Date: 2026-12-06

Supabase exposes the public schema through its Data API to the `anon` and
`authenticated` roles, and by default grants them every privilege on new
tables. The anon key is meant to be public, so with Row Level Security off,
anyone holding it could read password hashes or rewrite any table.

The app never uses that API: the frontend talks only to the Flask backend,
which connects as the table owner. So this migration:

- enables Row Level Security on every table in the public schema, with no
  policies, so the API roles see nothing (the owner is not subject to RLS);
- revokes the API roles' privileges on tables, sequences and functions;
- stops tables created later by this owner from granting them again.

Roles that don't exist (a plain local Postgres) are skipped.

Every later migration that creates a table must enable RLS on it too:

    op.execute("ALTER TABLE my_table ENABLE ROW LEVEL SECURITY")

tests/test_row_level_security.py fails if one doesn't.

The downgrade turns RLS off again but deliberately does not give the API
roles their privileges back.
"""

from alembic import op
import sqlalchemy as sa


revision = "f3b8d2a6c1e4"
down_revision = "d7a1c3e5f9b2"
branch_labels = None
depends_on = None

API_ROLES = ("anon", "authenticated")

ENABLE_RLS = "ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"


def _public_tables(bind):
    return bind.execute(sa.text(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    )).scalars().all()


def _existing_roles(bind):
    return bind.execute(
        sa.text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:names)"),
        {"names": list(API_ROLES)},
    ).scalars().all()


def upgrade():
    bind = op.get_bind()
    for table in _public_tables(bind):
        op.execute(ENABLE_RLS.format(table=f'"{table}"'))

    roles = _existing_roles(bind)
    if not roles:
        return
    grantees = ", ".join(roles)
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {grantees}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {grantees}")
    op.execute(f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM {grantees}")
    for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
        op.execute(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON {kind} FROM {grantees}"
        )


def downgrade():
    bind = op.get_bind()
    for table in _public_tables(bind):
        op.execute(f'ALTER TABLE public."{table}" DISABLE ROW LEVEL SECURITY')
