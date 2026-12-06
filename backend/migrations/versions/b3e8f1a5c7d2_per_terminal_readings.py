"""Per-terminal X and Z readings.

Revision ID: b3e8f1a5c7d2
Revises: a7d2e9c4b1f6
Create Date: 2026-12-06

Readings become per terminal: each machine has its own Z counter,
accumulated grand total and one Z-Reading per business date.

- Existing readings without a terminal are assigned to their branch's
  terminal when the branch has exactly one, so that machine's Z counter and
  grand total carry on. Readings in branches with several terminals stay
  unassigned (they covered the whole branch).
- The per-account rule uq_z_reading_user_business_date becomes a partial
  index for unassigned readings; assigned ones are unique per
  (terminal, business date).

The downgrade refuses once two terminals have a Z-Reading for the same
account and date, because the old rule could not hold them.
"""

from alembic import op
import sqlalchemy as sa


revision = "b3e8f1a5c7d2"
down_revision = "a7d2e9c4b1f6"
branch_labels = None
depends_on = None

_SINGLE_TERMINAL = """
    UPDATE {table} AS r
    SET terminal_id = t.id
    FROM terminals AS t
    WHERE r.terminal_id IS NULL
      AND t.organization_id = r.organization_id
      AND t.branch_id = r.branch_id
      AND (
          SELECT COUNT(*) FROM terminals AS t2
          WHERE t2.organization_id = r.organization_id
            AND t2.branch_id = r.branch_id
      ) = 1
"""


def upgrade():
    bind = op.get_bind()
    for table in ("x_readings", "z_readings"):
        bind.execute(sa.text(_SINGLE_TERMINAL.format(table=table)))

    duplicates = bind.execute(sa.text("""
        SELECT terminal_id, business_date, COUNT(*)
        FROM z_readings
        WHERE terminal_id IS NOT NULL
        GROUP BY terminal_id, business_date
        HAVING COUNT(*) > 1
        LIMIT 5
    """)).fetchall()
    if duplicates:
        raise RuntimeError(
            f"Cannot make Z-Readings per terminal: these repeat a date: {duplicates}"
        )

    op.drop_constraint("uq_z_reading_user_business_date", "z_readings", type_="unique")
    op.create_index(
        "uq_z_reading_terminal_business_date",
        "z_readings",
        ["terminal_id", "business_date"],
        unique=True,
        postgresql_where=sa.text("terminal_id IS NOT NULL"),
    )
    op.create_index(
        "uq_z_reading_legacy_user_business_date",
        "z_readings",
        ["user_id", "business_date"],
        unique=True,
        postgresql_where=sa.text("terminal_id IS NULL"),
    )


def downgrade():
    bind = op.get_bind()
    clashes = bind.execute(sa.text("""
        SELECT user_id, business_date, COUNT(*)
        FROM z_readings
        GROUP BY user_id, business_date
        HAVING COUNT(*) > 1
        LIMIT 5
    """)).fetchall()
    if clashes:
        raise RuntimeError(
            "Cannot go back to one Z-Reading per account per day: several "
            f"terminals have closed the same date ({clashes})."
        )
    op.drop_index("uq_z_reading_legacy_user_business_date", table_name="z_readings")
    op.drop_index("uq_z_reading_terminal_business_date", table_name="z_readings")
    op.create_unique_constraint(
        "uq_z_reading_user_business_date", "z_readings", ["user_id", "business_date"]
    )
