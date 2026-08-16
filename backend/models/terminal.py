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
    )
