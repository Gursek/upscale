"""Store each run of the record integrity checks.

Revision ID: a4c6e8f1b3d5
Revises: f3b8d2a6c1e4
Create Date: 2026-12-06

- integrity_check_runs: one row per run (daily schedule, catch-up, or
  "Check now"), with the result and any problems found.
- Row Level Security on, like every table (see f3b8d2a6c1e4).
- Append-only, with the same guard as the other history tables (d7a1c3e5f9b2).
"""

from alembic import op
import sqlalchemy as sa


revision = "a4c6e8f1b3d5"
down_revision = "f3b8d2a6c1e4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "integrity_check_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("requested_by_membership_id", sa.Integer()),
        sa.Column("ran_at", sa.DateTime(), nullable=False,
                  server_default=sa.text("(now() AT TIME ZONE 'utc')")),
        sa.Column("valid", sa.Boolean(), nullable=False),
        sa.Column("audit_events_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("audit_failed_event_id", sa.Integer()),
        sa.Column("journals_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("problems_json", sa.Text(), nullable=False, server_default="[]"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "trigger IN ('scheduled', 'catch_up', 'manual')", name="ck_integrity_check_trigger"
        ),
    )
    op.create_index(
        "ix_integrity_check_runs_org_ran_at", "integrity_check_runs", ["organization_id", "ran_at"]
    )
    op.execute("ALTER TABLE integrity_check_runs ENABLE ROW LEVEL SECURITY")
    op.execute("""
        CREATE TRIGGER integrity_check_runs_append_only
        BEFORE UPDATE OR DELETE ON integrity_check_runs
        FOR EACH ROW EXECUTE FUNCTION upscale_forbid_history_change();
    """)
    op.execute("""
        CREATE TRIGGER integrity_check_runs_no_truncate
        BEFORE TRUNCATE ON integrity_check_runs
        FOR EACH STATEMENT EXECUTE FUNCTION upscale_forbid_history_change();
    """)


def downgrade():
    op.drop_table("integrity_check_runs")
