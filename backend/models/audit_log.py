from datetime import datetime
from models.db import db

class AuditLog(db.Model):
    """
    Powers archive/restore traceability. Every mutating action writes a row here
    with a full before-state snapshot.
    """
    __tablename__ = "audit_log"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    branch_id = db.Column(db.Integer, nullable=True)
    terminal_record_id = db.Column(db.Integer, nullable=True)
    actor_membership_id = db.Column(db.Integer, nullable=True)

    entity_type = db.Column(db.String(30), nullable=False)  # 'product','supplier','invoice', etc.
    entity_id = db.Column(db.Integer, nullable=False)

    action = db.Column(db.String(20), nullable=False)  # 'create','update','archive','restore','void'
    before_state = db.Column(db.Text)  # JSON snapshot
    after_state = db.Column(db.Text)   # JSON snapshot

    reverted = db.Column(db.Boolean, default=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    actor = db.Column(db.String(150))
    terminal_id = db.Column(db.String(100))
    ip_address = db.Column(db.String(64))
    event_hash = db.Column(db.String(64), unique=True)
    previous_hash = db.Column(db.String(64))

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_audit_log_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["terminal_record_id", "organization_id", "branch_id"],
            ["terminals.id", "terminals.organization_id", "terminals.branch_id"],
            ondelete="RESTRICT",
            name="fk_audit_log_terminal_tenant",
        ),
        db.ForeignKeyConstraint(
            ["actor_membership_id", "organization_id"],
            ["memberships.id", "memberships.organization_id"],
            ondelete="RESTRICT",
            name="fk_audit_log_actor_org",
        ),
    )
