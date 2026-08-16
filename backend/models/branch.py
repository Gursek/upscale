from datetime import datetime, timezone
from uuid import uuid4

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class Branch(db.Model):
    __tablename__ = "branches"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    public_id = db.Column(
        db.String(36), nullable=False, unique=True, default=lambda: str(uuid4())
    )
    code = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    address = db.Column(db.String(255))
    timezone = db.Column(db.String(64), nullable=False, default="Asia/Manila")
    business_day_cutoff = db.Column(db.String(5), nullable=False, default="00:00")
    status = db.Column(db.String(20), nullable=False, default="active")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    organization = db.relationship("Organization", back_populates="branches")
    memberships = db.relationship(
        "Membership",
        back_populates="branch",
        lazy="selectin",
        overlaps="memberships,organization",
    )
    terminals = db.relationship(
        "Terminal",
        back_populates="branch",
        lazy="selectin",
        overlaps="organization,terminals",
    )
    branch_products = db.relationship(
        "BranchProduct",
        back_populates="branch",
        lazy="selectin",
        overlaps="branch_products,product",
    )

    __table_args__ = (
        db.UniqueConstraint("organization_id", "code", name="uq_branch_org_code"),
        db.UniqueConstraint("id", "organization_id", name="uq_branch_id_org"),
        db.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_branch_status",
        ),
        db.CheckConstraint(
            "length(business_day_cutoff) = 5 AND "
            "substr(business_day_cutoff, 3, 1) = ':' AND "
            "substr(business_day_cutoff, 1, 2) >= '00' AND "
            "substr(business_day_cutoff, 1, 2) <= '23' AND "
            "substr(business_day_cutoff, 4, 2) >= '00' AND "
            "substr(business_day_cutoff, 4, 2) <= '59'",
            name="ck_branch_business_day_cutoff_format",
        ),
    )
