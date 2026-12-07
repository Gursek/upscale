from datetime import datetime
from models.db import db

class Product(db.Model):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    # Nullable only during the expand/backfill stage of the tenant migration.
    organization_id = db.Column(
        db.Integer,
        db.ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )

    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(20), nullable=False)  # 'beef','pork','chicken','retail'
    cut_type = db.Column(db.String(100))  # e.g. 'Ribeye', null for retail

    pricing_type = db.Column(db.String(10), nullable=False)  # 'per_kg' or 'fixed'
    price = db.Column(db.Numeric(10, 2), nullable=False)
    unit = db.Column(db.String(10), default="kg")  # 'kg' or 'pcs'

    sku = db.Column(db.String(50))  # for retail
    stock_quantity = db.Column(db.Numeric(10, 3), default=0)
    low_stock_threshold = db.Column(db.Numeric(10, 3), default=0)

    tax_classification = db.Column(db.String(15), default="exempt")  # 'vatable','exempt','zero_rated'
    # Whether SC/PWD/NAAC/Solo Parent discounts apply to this product (e.g.
    # off for liquor or items already on promo). Frozen onto each sale line.
    statutory_discount_eligible = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )

    image_url = db.Column(db.String(255))
    # Canonical object lookup. Legacy image_url remains during the compatibility
    # period so rollback never depends on moving existing Storage objects.
    image_storage_path = db.Column(db.String(512))

    is_active = db.Column(db.Boolean, default=True)
    is_archived = db.Column(db.Boolean, default=False)
    archived_at = db.Column(db.DateTime)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    organization = db.relationship("Organization", back_populates="products")
    branch_products = db.relationship(
        "BranchProduct",
        back_populates="product",
        lazy="selectin",
        overlaps="branch,branch_products",
    )

    __table_args__ = (
        db.UniqueConstraint("id", "organization_id", name="uq_product_id_org"),
    )
