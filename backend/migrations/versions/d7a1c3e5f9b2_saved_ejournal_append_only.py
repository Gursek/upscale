"""Saved daily e-journals and append-only history tables.

Revision ID: d7a1c3e5f9b2
Revises: c5f9a2d4e8b1
Create Date: 2026-12-06

- e_journal_files: each terminal's journal for a business date, written once
  when its Z-Reading is generated, with content, entry and chain hashes.
- Append-only triggers on the history tables: the audit log, e-journal
  entries and saved journals, X/Z readings, and void/return slips. UPDATE,
  DELETE and TRUNCATE raise an error.

A deliberate repair (for example a future migration) can lift the guard for
one transaction with:

    SET LOCAL upscale.allow_history_rewrite = 'on';

The database owner can still disable triggers outright; that is outside what
the application can prevent and is why the integrity checks exist.

The downgrade drops the triggers and refuses to drop saved journals once any
exist.
"""

from alembic import op
import sqlalchemy as sa


revision = "d7a1c3e5f9b2"
down_revision = "c5f9a2d4e8b1"
branch_labels = None
depends_on = None

HISTORY_TABLES = (
    "audit_log",
    "e_journal",
    "e_journal_files",
    "x_readings",
    "z_readings",
    "void_documents",
    "return_documents",
    "return_lines",
)

GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION upscale_forbid_history_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('upscale.allow_history_rewrite', true) = 'on' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    RAISE EXCEPTION 'Table % is append-only: % is not allowed', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
"""


def upgrade():
    op.create_table(
        "e_journal_files",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("terminal_id", sa.Integer(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("z_reading_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("entries_sha256", sa.String(64), nullable=False),
        sa.Column("entry_count", sa.Integer(), nullable=False),
        sa.Column("previous_chain_sha256", sa.String(64)),
        sa.Column("chain_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.text("(now() AT TIME ZONE 'utc')")),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["z_reading_id"], ["z_readings.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"], ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT", name="fk_ejournal_file_branch_org",
        ),
        sa.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT", name="fk_ejournal_file_terminal_tenant",
        ),
        sa.UniqueConstraint("terminal_id", "business_date", name="uq_ejournal_file_terminal_date"),
    )

    op.execute(GUARD_FUNCTION)
    for table in HISTORY_TABLES:
        op.execute(f"""
            CREATE TRIGGER {table}_append_only
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION upscale_forbid_history_change();
        """)
        op.execute(f"""
            CREATE TRIGGER {table}_no_truncate
            BEFORE TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION upscale_forbid_history_change();
        """)


def downgrade():
    bind = op.get_bind()
    saved = bind.execute(sa.text("SELECT COUNT(*) FROM e_journal_files")).scalar()
    if saved:
        raise RuntimeError(
            f"Cannot drop saved e-journals: {saved} days have been closed and saved."
        )
    for table in HISTORY_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_truncate ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
    op.execute("DROP FUNCTION IF EXISTS upscale_forbid_history_change()")
    op.drop_table("e_journal_files")
