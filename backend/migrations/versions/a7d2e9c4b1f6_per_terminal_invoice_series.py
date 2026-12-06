"""Per-terminal invoice series.

Revision ID: a7d2e9c4b1f6
Revises: e6c3a9d1f2b4
Create Date: 2026-12-06

Moves invoice numbering from one counter per business account to one series
per terminal (RMO 24-2023 expects a sequence per machine).

- terminals gains last_invoice_number and invoice_reset_counter. Every
  terminal starts where the account's shared counter stopped, so no new
  invoice can repeat a number already issued anywhere in the business.
- invoices gains reset_counter, backfilled from the seller snapshot taken at
  sale time.
- Uniqueness becomes (terminal_id, reset_counter, invoice_number); invoices
  without a terminal keep per-account uniqueness through a partial index.

The upgrade refuses to run if existing invoices would break the new key. The
downgrade refuses if two terminals have issued the same number, because the
old per-account key could not hold them.
"""

import json

from alembic import op
import sqlalchemy as sa


revision = "a7d2e9c4b1f6"
down_revision = "e6c3a9d1f2b4"
branch_labels = None
depends_on = None


def _backfill_invoice_reset_counters(bind):
    rows = bind.execute(sa.text(
        "SELECT id, seller_snapshot_json FROM invoices"
    )).fetchall()
    by_counter = {}
    for invoice_id, snapshot in rows:
        try:
            counter = int((json.loads(snapshot or "{}") or {}).get("reset_counter") or 0)
        except (TypeError, ValueError):
            counter = 0
        if counter:
            by_counter.setdefault(counter, []).append(invoice_id)
    for counter, ids in by_counter.items():
        bind.execute(
            sa.text("UPDATE invoices SET reset_counter = :c WHERE id IN :ids")
            .bindparams(sa.bindparam("ids", expanding=True)),
            {"c": counter, "ids": ids},
        )


def upgrade():
    bind = op.get_bind()

    op.add_column("terminals", sa.Column(
        "last_invoice_number", sa.Integer(), nullable=False, server_default="0"
    ))
    op.add_column("terminals", sa.Column(
        "invoice_reset_counter", sa.Integer(), nullable=False, server_default="0"
    ))
    op.add_column("invoices", sa.Column(
        "reset_counter", sa.Integer(), nullable=False, server_default="0"
    ))

    _backfill_invoice_reset_counters(bind)

    # Continue each terminal from the account's shared counter.
    bind.execute(sa.text("""
        UPDATE terminals AS t
        SET last_invoice_number = COALESCE(u.last_invoice_number, 0),
            invoice_reset_counter = COALESCE(u.reset_counter, 0)
        FROM organizations AS o
        JOIN users AS u ON u.id = o.account_user_id
        WHERE o.id = t.organization_id
    """))

    duplicates = bind.execute(sa.text("""
        SELECT terminal_id, reset_counter, invoice_number, COUNT(*)
        FROM invoices
        WHERE terminal_id IS NOT NULL
        GROUP BY terminal_id, reset_counter, invoice_number
        HAVING COUNT(*) > 1
        LIMIT 5
    """)).fetchall()
    if duplicates:
        raise RuntimeError(
            "Cannot switch to per-terminal invoice numbers: these "
            f"(terminal, reset counter, number) repeat: {duplicates}"
        )

    op.create_check_constraint(
        "ck_terminal_last_invoice_number",
        "terminals",
        "last_invoice_number BETWEEN 0 AND 999999",
    )
    op.drop_constraint("uq_invoice_user_number", "invoices", type_="unique")
    op.create_unique_constraint(
        "uq_invoice_terminal_series",
        "invoices",
        ["terminal_id", "reset_counter", "invoice_number"],
    )
    op.create_index(
        "uq_invoice_legacy_user_number",
        "invoices",
        ["user_id", "reset_counter", "invoice_number"],
        unique=True,
        postgresql_where=sa.text("terminal_id IS NULL"),
    )


def downgrade():
    bind = op.get_bind()
    clashes = bind.execute(sa.text("""
        SELECT user_id, invoice_number, COUNT(*)
        FROM invoices
        GROUP BY user_id, invoice_number
        HAVING COUNT(*) > 1
        LIMIT 5
    """)).fetchall()
    if clashes:
        raise RuntimeError(
            "Cannot go back to one invoice counter per account: terminals have "
            f"issued the same numbers ({clashes}). Keep per-terminal numbering."
        )

    # Hand the highest terminal position back to the account counter.
    bind.execute(sa.text("""
        UPDATE users AS u
        SET reset_counter = s.reset_counter,
            last_invoice_number = s.last_number
        FROM (
            SELECT DISTINCT ON (o.account_user_id)
                o.account_user_id AS user_id,
                t.invoice_reset_counter AS reset_counter,
                t.last_invoice_number AS last_number
            FROM terminals AS t
            JOIN organizations AS o ON o.id = t.organization_id
            ORDER BY o.account_user_id, t.invoice_reset_counter DESC,
                     t.last_invoice_number DESC
        ) AS s
        WHERE u.id = s.user_id
          AND (s.reset_counter, s.last_number)
              > (COALESCE(u.reset_counter, 0), COALESCE(u.last_invoice_number, 0))
    """))

    op.drop_index("uq_invoice_legacy_user_number", table_name="invoices")
    op.drop_constraint("uq_invoice_terminal_series", "invoices", type_="unique")
    op.create_unique_constraint(
        "uq_invoice_user_number", "invoices", ["user_id", "invoice_number"]
    )
    op.drop_constraint("ck_terminal_last_invoice_number", "terminals", type_="check")
    op.drop_column("invoices", "reset_counter")
    op.drop_column("terminals", "invoice_reset_counter")
    op.drop_column("terminals", "last_invoice_number")
