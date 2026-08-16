from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class CashierShift(db.Model):
    __tablename__ = "cashier_shifts"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id = db.Column(db.Integer, nullable=False)
    terminal_id = db.Column(db.Integer, nullable=False)
    cashier_membership_id = db.Column(db.Integer, nullable=False)
    opened_by_membership_id = db.Column(db.Integer, nullable=False)
    closed_by_membership_id = db.Column(db.Integer)
    business_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="open")
    opened_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    closed_at = db.Column(db.DateTime(timezone=True))
    opening_cash = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    expected_cash = db.Column(db.Numeric(14, 2))
    counted_cash = db.Column(db.Numeric(14, 2))
    cash_variance = db.Column(db.Numeric(14, 2))
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    terminal = db.relationship("Terminal", back_populates="cashier_shifts")
    cashier_membership = db.relationship(
        "Membership", foreign_keys=[cashier_membership_id]
    )
    opened_by_membership = db.relationship(
        "Membership", foreign_keys=[opened_by_membership_id]
    )
    closed_by_membership = db.relationship(
        "Membership", foreign_keys=[closed_by_membership_id]
    )

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["terminal_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["cashier_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_cashier_org",
        ),
        db.ForeignKeyConstraint(
            ["opened_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_opened_by_org",
        ),
        db.ForeignKeyConstraint(
            ["closed_by_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_cashier_shift_closed_by_org",
        ),
        db.Index(
            "uq_cashier_shift_open_terminal",
            "terminal_id",
            unique=True,
            postgresql_where=db.text("status = 'open'"),
            sqlite_where=db.text("status = 'open'"),
        ),
        db.Index(
            "ix_cashier_shift_org_branch_business_date",
            "organization_id",
            "branch_id",
            "business_date",
        ),
        db.UniqueConstraint(
            "id",
            "organization_id",
            "branch_id",
            "terminal_id",
            name="uq_cashier_shift_id_tenant_terminal",
        ),
        db.CheckConstraint(
            "status IN ('open', 'closed')",
            name="ck_cashier_shift_status",
        ),
        db.CheckConstraint(
            "(status = 'open' AND closed_at IS NULL) OR "
            "(status = 'closed' AND closed_at IS NOT NULL)",
            name="ck_cashier_shift_closed_state",
        ),
        db.CheckConstraint(
            "opening_cash >= 0 AND "
            "(expected_cash IS NULL OR expected_cash >= 0) AND "
            "(counted_cash IS NULL OR counted_cash >= 0)",
            name="ck_cashier_shift_nonnegative_cash",
        ),
        db.CheckConstraint(
            "closed_at IS NULL OR closed_at >= opened_at",
            name="ck_cashier_shift_time_order",
        ),
    )
