"""Partition new product images and map legacy object URLs.

Revision ID: f2c4e6a8b0d1
Revises: d8f3a1b5c7e9
"""

from alembic import op
import sqlalchemy as sa

from services.product_images import legacy_storage_path


revision = "f2c4e6a8b0d1"
down_revision = "d8f3a1b5c7e9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("image_storage_path", sa.String(512)))

    connection = op.get_bind()
    products = connection.execute(
        sa.text("SELECT id, image_url FROM products WHERE image_url IS NOT NULL")
    ).mappings()
    for product in products:
        mapped_path = legacy_storage_path(product["image_url"])
        if mapped_path:
            connection.execute(
                sa.text(
                    "UPDATE products SET image_storage_path = :path WHERE id = :id"
                ),
                {"path": mapped_path, "id": product["id"]},
            )


def downgrade():
    # image_url is deliberately retained throughout the compatibility period.
    op.drop_column("products", "image_storage_path")
