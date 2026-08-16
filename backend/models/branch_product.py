from datetime import datetime, timezone

from models.db import db


def utc_now():
    return datetime.now(timezone.utc)


class BranchProduct(db.Model):
    __tablename__ = "branch_products"

    id = db.Column(db.Integer, primary_key=True)
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    branch_id = db.Column(db.Integer, nullable=False)
    product_id = db.Column(db.Integer, nullable=False)
    price_override = db.Column(db.Numeric(10, 2))
    stock_quantity = db.Column(db.Numeric(10, 3), nullable=False, default=0)
    low_stock_threshold = db.Column(db.Numeric(10, 3), nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    is_archived = db.Column(db.Boolean, nullable=False, default=False)
    archived_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    branch = db.relationship(
        "Branch",
        back_populates="branch_products",
        overlaps="branch_products,product",
    )
    product = db.relationship(
        "Product",
        back_populates="branch_products",
        overlaps="branch,branch_products",
    )

    __table_args__ = (
        db.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            ondelete="RESTRICT",
            name="fk_branch_product_branch_org",
        ),
        db.ForeignKeyConstraint(
            ["product_id", "organization_id"],
            ["products.id", "products.organization_id"],
            ondelete="RESTRICT",
            name="fk_branch_product_product_org",
        ),
        db.UniqueConstraint("branch_id", "product_id", name="uq_branch_product"),
        db.CheckConstraint(
            "price_override IS NULL OR price_override > 0",
            name="ck_branch_product_positive_price",
        ),
        db.CheckConstraint(
            "stock_quantity >= 0 AND low_stock_threshold >= 0",
            name="ck_branch_product_nonnegative_stock",
        ),
    )
