from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class Membership(db.Model):
    __tablename__ = "memberships"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id = db.Column(db.Integer)
    role = db.Column(db.String(20), nullable=False)
    # JSON list of module keys. NULL means "use the role preset".
    module_grants = db.Column(db.Text)
    # Quick-switch PIN for shared terminals (hashed, 4-6 digits).
    pin_hash = db.Column(db.String(255))
    pin_failed_attempts = db.Column(db.Integer, nullable=False, default=0)
    pin_locked_until = db.Column(db.DateTime(timezone=True))
    status = db.Column(db.String(20), nullable=False, default="active")
    invited_by_user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT")
    )
    joined_at = db.Column(db.DateTime(timezone=True), default=utc_now)
    ended_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    organization = db.relationship(
        "Organization",
        back_populates="memberships",
        overlaps="branch,memberships",
    )
    branch = db.relationship(
        "Branch",
        back_populates="memberships",
        overlaps="memberships,organization",
    )
    user = db.relationship("User", foreign_keys=[user_id], back_populates="memberships")
    invited_by = db.relationship("User", foreign_keys=[invited_by_user_id])

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_membership_branch_org",
        ),
        db.UniqueConstraint("id", "organization_id", name="uq_membership_id_org"),
        db.Index(
            "uq_membership_org_user_global",
            "organization_id",
            "user_id",
            unique=True,
            postgresql_where=db.text("branch_id IS NULL"),
            sqlite_where=db.text("branch_id IS NULL"),
        ),
        db.Index(
            "uq_membership_org_user_branch",
            "organization_id",
            "user_id",
            "branch_id",
            unique=True,
            postgresql_where=db.text("branch_id IS NOT NULL"),
            sqlite_where=db.text("branch_id IS NOT NULL"),
        ),
        db.CheckConstraint(
            "role IN ('owner', 'manager', 'cashier', 'stock_counter', 'auditor')",
            name="ck_membership_role",
        ),
        db.CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'revoked')",
            name="ck_membership_status",
        ),
        db.CheckConstraint(
            "role <> 'owner' OR branch_id IS NULL",
            name="ck_membership_owner_org_scope",
        ),
    )
