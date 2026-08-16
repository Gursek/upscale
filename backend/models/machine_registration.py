from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class MachineRegistration(db.Model):
    __tablename__ = "machine_registrations"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id = db.Column(db.Integer, nullable=False)
    terminal_id = db.Column(db.Integer, nullable=False)
    authority = db.Column(db.String(100))
    registration_type = db.Column(db.String(50))
    registration_number = db.Column(db.String(100))
    machine_identifier = db.Column(db.String(100))
    hardware_serial_number = db.Column(db.String(100))
    software_license_number = db.Column(db.String(100))
    issued_on = db.Column(db.Date)
    valid_from = db.Column(db.Date)
    valid_until = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default="draft")
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    terminal = db.relationship("Terminal", back_populates="machine_registrations")

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_machine_registration_terminal_tenant",
        ),
        db.Index(
            "uq_machine_registration_active_terminal",
            "terminal_id",
            unique=True,
            postgresql_where=db.text("status = 'active'"),
            sqlite_where=db.text("status = 'active'"),
        ),
        db.CheckConstraint(
            "status IN ('draft', 'active', 'suspended', 'retired')",
            name="ck_machine_registration_status",
        ),
        db.CheckConstraint(
            "valid_from IS NULL OR valid_until IS NULL OR valid_until >= valid_from",
            name="ck_machine_registration_validity",
        ),
    )
