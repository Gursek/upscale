from datetime import datetime, timezone
from uuid import uuid4

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class Terminal(db.Model):
    __tablename__ = "terminals"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id = db.Column(db.Integer, nullable=False)
    public_id = db.Column(
        db.String(36), nullable=False, unique=True, default=lambda: str(uuid4())
    )
    code = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    installation_identifier = db.Column(db.String(100), unique=True)
    status = db.Column(db.String(20), nullable=False, default="active")
    last_seen_at = db.Column(db.DateTime(timezone=True))
    # Each terminal keeps its own invoice series (RMO 24-2023: one sequence
    # per machine). The pair (invoice_reset_counter, last_invoice_number)
    # names the last invoice this terminal issued.
    last_invoice_number = db.Column(
        db.Integer, nullable=False, default=0, server_default="0"
    )
    invoice_reset_counter = db.Column(
        db.Integer, nullable=False, default=0, server_default="0"
    )
    # Void slips and return slips have series of their own on each terminal.
    last_void_number = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    void_reset_counter = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_return_number = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    return_reset_counter = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    organization = db.relationship(
        "Organization",
        back_populates="terminals",
        overlaps="branch,terminals",
    )
    branch = db.relationship(
        "Branch",
        back_populates="terminals",
        overlaps="organization,terminals",
    )
    machine_registrations = db.relationship(
        "MachineRegistration", back_populates="terminal", lazy="selectin"
    )
    cashier_shifts = db.relationship(
        "CashierShift", back_populates="terminal", lazy="selectin"
    )

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_terminal_branch_org",
        ),
        db.UniqueConstraint(
            "organization_id", "branch_id", "code", name="uq_terminal_branch_code"
        ),
        db.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_terminal_id_org_branch"
        ),
        db.CheckConstraint(
            "status IN ('active', 'inactive', 'retired')",
            name="ck_terminal_status",
        ),
        db.CheckConstraint(
            "last_invoice_number BETWEEN 0 AND 999999",
            name="ck_terminal_last_invoice_number",
        ),
    )

    def _advance(self, number_attr, reset_attr):
        if (getattr(self, number_attr) or 0) >= 999999:
            setattr(self, number_attr, 0)
            setattr(self, reset_attr, (getattr(self, reset_attr) or 0) + 1)
        setattr(self, number_attr, (getattr(self, number_attr) or 0) + 1)
        return getattr(self, reset_attr) or 0, str(getattr(self, number_attr)).zfill(6)

    def next_void_number(self):
        """Next void slip number; lock the terminal row first."""
        return self._advance("last_void_number", "void_reset_counter")

    def next_return_number(self):
        """Next return slip number; lock the terminal row first."""
        return self._advance("last_return_number", "return_reset_counter")

    def next_invoice_number(self):
        """Advance this terminal's series; returns (reset_counter, "000123").

        Lock the row first (SELECT ... FOR UPDATE) so two sales on the same
        terminal can never take the same number. After 999999 the series
        starts again at 000001 under the next reset counter.
        """
        return self._advance("last_invoice_number", "invoice_reset_counter")

    def active_registration(self):
        return next(
            (r for r in self.machine_registrations if r.status == "active"), None
        )
