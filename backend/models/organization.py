from datetime import datetime, timezone
from uuid import uuid4

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class Organization(db.Model):
    __tablename__ = "organizations"

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(
        db.String(36), nullable=False, unique=True, default=lambda: str(uuid4())
    )
    slug = db.Column(db.String(100), nullable=False, unique=True)
    display_name = db.Column(db.String(150), nullable=False)
    legal_name = db.Column(db.String(150))
    tax_identifier = db.Column(db.String(30))
    default_currency = db.Column(db.String(3), nullable=False, default="PHP")
    timezone = db.Column(db.String(64), nullable=False, default="Asia/Manila")
    status = db.Column(db.String(20), nullable=False, default="active")
    # The user row that holds the business profile, BIR registration fields
    # and invoice counters (legacy single-account fields on User). Staff
    # members act on behalf of this account; they never own business data.
    account_user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    # Loaded on access only: the organization is fetched on every
    # authenticated request, and eager-loading these pulled the whole
    # product catalogue each time.
    branches = db.relationship("Branch", back_populates="organization", lazy="select")
    memberships = db.relationship(
        "Membership",
        back_populates="organization",
        lazy="select",
        overlaps="branch,memberships",
    )
    terminals = db.relationship(
        "Terminal",
        back_populates="organization",
        lazy="select",
        overlaps="branch,terminals",
    )
    products = db.relationship("Product", back_populates="organization", lazy="select")
    account_user = db.relationship("User", foreign_keys=[account_user_id])

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_organization_status",
        ),
    )
