from datetime import datetime

from models.db import db


class IntegrityCheckRun(db.Model):
    """One run of the record integrity checks for an organization.

    Written by the daily schedule, by a catch-up when the last run is stale,
    or when someone presses "Check now". Rows are never changed afterwards.
    """

    __tablename__ = "integrity_check_runs"

    TRIGGERS = ("scheduled", "catch_up", "manual")

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer, db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    trigger = db.Column(db.String(20), nullable=False)
    # The member who pressed "Check now"; empty for automatic runs.
    requested_by_membership_id = db.Column(db.Integer, nullable=True)
    ran_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    valid = db.Column(db.Boolean, nullable=False)
    audit_events_checked = db.Column(db.Integer, nullable=False, default=0)
    audit_failed_event_id = db.Column(db.Integer, nullable=True)
    journals_checked = db.Column(db.Integer, nullable=False, default=0)
    # JSON list of {"subject", "problem", ...} entries; "[]" when valid.
    problems_json = db.Column(db.Text, nullable=False, default="[]")

    __table_args__ = (
        db.Index("ix_integrity_check_runs_org_ran_at", "organization_id", "ran_at"),
        db.CheckConstraint(
            "trigger IN ('scheduled', 'catch_up', 'manual')", name="ck_integrity_check_trigger"
        ),
    )
