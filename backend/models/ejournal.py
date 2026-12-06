from datetime import datetime
from models.db import db

class EJournalEntry(db.Model):
    """
    Daily electronic journal — required under RMO 24-2023.
    One row per invoice/void/X-reading/Z-reading event.
    Exportable as a daily .txt file per BIR requirements.
    """
    __tablename__ = "e_journal"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    branch_id = db.Column(db.Integer, nullable=True)
    terminal_id = db.Column(db.Integer, nullable=True)
    cashier_shift_id = db.Column(db.Integer, nullable=True)
    created_by_membership_id = db.Column(db.Integer, nullable=True)

    entry_date = db.Column(db.Date, nullable=False)
    entry_type = db.Column(db.String(20), nullable=False)  # 'invoice','void','x_reading','z_reading','adjustment'
    reference_id = db.Column(db.Integer)  # invoice_id or reading_id

    snapshot_json = db.Column(db.Text, nullable=False)  # full record at time of entry
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_ejournal_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_ejournal_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id",
                "cashier_shifts.organization_id",
                "cashier_shifts.branch_id",
                "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT",
            name="fk_ejournal_cashier_shift_tenant",
        ),
        db.ForeignKeyConstraint(
            ["created_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_ejournal_created_by_org",
        ),
    )


class XReading(db.Model):
    __tablename__ = "x_readings"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    branch_id = db.Column(db.Integer, nullable=True)
    terminal_id = db.Column(db.Integer, nullable=True)
    cashier_shift_id = db.Column(db.Integer, nullable=True)
    generated_by_membership_id = db.Column(db.Integer, nullable=True)

    generated_at = db.Column(db.DateTime, default=datetime.utcnow)
    shift_date = db.Column(db.Date, nullable=False)

    total_sales = db.Column(db.Numeric(10, 2), default=0)
    vatable_sales = db.Column(db.Numeric(10, 2), default=0)
    vat_exempt_sales = db.Column(db.Numeric(10, 2), default=0)
    zero_rated_sales = db.Column(db.Numeric(10, 2), default=0)
    vat_amount = db.Column(db.Numeric(10, 2), default=0)

    transaction_count = db.Column(db.Integer, default=0)
    void_count = db.Column(db.Integer, default=0)

    starting_invoice_no = db.Column(db.String(6))
    ending_invoice_no = db.Column(db.String(6))
    cash_sales = db.Column(db.Numeric(14, 2), default=0)
    reset_counter = db.Column(db.Integer, default=0)

    # Supplementary documents issued on this terminal in the period.
    void_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    starting_void_no = db.Column(db.String(9))
    ending_void_no = db.Column(db.String(9))
    return_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    return_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    starting_return_no = db.Column(db.String(9))
    ending_return_no = db.Column(db.String(9))

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_x_reading_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_x_reading_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["cashier_shift_id", "organization_id", "branch_id", "terminal_id"],
            [
                "cashier_shifts.id",
                "cashier_shifts.organization_id",
                "cashier_shifts.branch_id",
                "cashier_shifts.terminal_id",
            ],
            ondelete="RESTRICT",
            name="fk_x_reading_cashier_shift_tenant",
        ),
        db.ForeignKeyConstraint(
            ["generated_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_x_reading_generated_by_org",
        ),
    )


class ZReading(db.Model):
    __tablename__ = "z_readings"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    branch_id = db.Column(db.Integer, nullable=True)
    terminal_id = db.Column(db.Integer, nullable=True)
    generated_by_membership_id = db.Column(db.Integer, nullable=True)

    generated_at = db.Column(db.DateTime, default=datetime.utcnow)
    business_date = db.Column(db.Date, nullable=False)

    total_sales = db.Column(db.Numeric(10, 2), default=0)
    vatable_sales = db.Column(db.Numeric(10, 2), default=0)
    vat_exempt_sales = db.Column(db.Numeric(10, 2), default=0)
    zero_rated_sales = db.Column(db.Numeric(10, 2), default=0)
    vat_amount = db.Column(db.Numeric(10, 2), default=0)

    transaction_count = db.Column(db.Integer, default=0)
    void_count = db.Column(db.Integer, default=0)

    accumulated_grand_total = db.Column(db.Numeric(14, 2), default=0)  # 12-digit min per RMO 24-2023
    z_counter = db.Column(db.Integer, default=1)  # increments each Z-reading generated

    starting_invoice_no = db.Column(db.String(6))
    ending_invoice_no = db.Column(db.String(6))
    cash_sales = db.Column(db.Numeric(14, 2), default=0)
    reset_counter = db.Column(db.Integer, default=0)

    # Supplementary documents issued on this terminal in the period.
    void_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    starting_void_no = db.Column(db.String(9))
    ending_void_no = db.Column(db.String(9))
    return_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    return_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    starting_return_no = db.Column(db.String(9))
    ending_return_no = db.Column(db.String(9))

    __table_args__ = (
        # One Z-Reading per terminal per business date. Readings from before
        # terminals existed keep the old per-account rule.
        db.Index(
            "uq_z_reading_terminal_business_date",
            "terminal_id",
            "business_date",
            unique=True,
            postgresql_where=db.text("terminal_id IS NOT NULL"),
            sqlite_where=db.text("terminal_id IS NOT NULL"),
        ),
        db.Index(
            "uq_z_reading_legacy_user_business_date",
            "user_id",
            "business_date",
            unique=True,
            postgresql_where=db.text("terminal_id IS NULL"),
            sqlite_where=db.text("terminal_id IS NULL"),
        ),
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_z_reading_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_z_reading_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["generated_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_z_reading_generated_by_org",
        ),
    )


class SavedJournal(db.Model):
    """A terminal's e-journal for one business date, written once at its Z-Reading.

    The text never changes after it is saved. ``content_sha256`` fingerprints
    the file, ``entries_sha256`` the journal rows it was built from, and
    ``chain_sha256`` links it to the terminal's previous saved journal, so an
    edited file, edited or deleted entries, or a removed day all show up.
    """

    __tablename__ = "e_journal_files"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer, db.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    branch_id = db.Column(db.Integer, nullable=False)
    terminal_id = db.Column(db.Integer, nullable=False)
    business_date = db.Column(db.Date, nullable=False)
    z_reading_id = db.Column(
        db.Integer, db.ForeignKey("z_readings.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    content = db.Column(db.Text, nullable=False)
    content_sha256 = db.Column(db.String(64), nullable=False)
    entries_sha256 = db.Column(db.String(64), nullable=False)
    entry_count = db.Column(db.Integer, nullable=False)
    previous_chain_sha256 = db.Column(db.String(64))
    chain_sha256 = db.Column(db.String(64), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_ejournal_file_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_ejournal_file_terminal_tenant",
        ),
        db.UniqueConstraint(
            "terminal_id", "business_date", name="uq_ejournal_file_terminal_date"
        ),
    )
