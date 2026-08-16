from datetime import datetime

from models.db import db


class ScaleReading(db.Model):
    __tablename__ = "scale_readings"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    branch_id = db.Column(db.Integer, nullable=True)
    terminal_id = db.Column(db.Integer, nullable=True)
    device_id = db.Column(db.String(100), nullable=False, default="raspberry-pi")
    weight_kg = db.Column(db.Numeric(10, 3), nullable=False)
    captured_at = db.Column(db.DateTime, nullable=False, index=True)
    received_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_scale_reading_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_scale_reading_terminal_tenant",
        ),
    )
