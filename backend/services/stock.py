"""Stock movements shared by inventory restocks and expense deliveries."""

import json
from datetime import datetime
from decimal import Decimal

from models.branch_product import BranchProduct
from models.db import db
from models.ejournal import EJournalEntry
from models.product import Product
from models.user import User
from services.business_time import business_today
from services.compliance import add_audit_event


class StockError(ValueError):
    pass


def lock_branch_product(organization_id, product_id, branch_id):
    """Return (product, branch_product) locked for update, or None."""
    return (
        db.session.query(Product, BranchProduct)
        .join(
            BranchProduct,
            (BranchProduct.product_id == Product.id)
            & (BranchProduct.organization_id == Product.organization_id),
        )
        .filter(
            Product.id == product_id,
            Product.organization_id == organization_id,
            BranchProduct.branch_id == branch_id,
            BranchProduct.is_archived.is_(False),
        )
        .with_for_update()
        .first()
    )


def stock_snapshot(product, branch_product, **extra):
    snapshot = {
        "product_id": product.id,
        "product_name": product.name,
        "unit": product.unit,
        "stock_quantity": float(branch_product.stock_quantity),
    }
    snapshot.update(extra)
    return snapshot


def change_stock(
    *,
    product,
    branch_product,
    delta: Decimal,
    action: str,
    notes: str,
    account_user_id: int,
    membership,
    branch_id: int,
    allow_negative: bool = False,
):
    """Apply a stock change with the same audit and e-journal trail as the
    Inventory page. ``action`` is ``restock`` (delta > 0) or ``adjustment``."""
    new_quantity = Decimal(str(branch_product.stock_quantity)) + delta
    if new_quantity < 0 and not allow_negative:
        raise StockError(
            f"Not enough {product.name} in stock to reverse "
            f"({float(branch_product.stock_quantity):g} {product.unit} on hand)"
        )
    before = stock_snapshot(product, branch_product)
    branch_product.stock_quantity = new_quantity
    product.stock_quantity = new_quantity
    product.updated_at = datetime.utcnow()
    extra = {"quantity_added": float(delta)} if delta > 0 else {"quantity_removed": float(-delta)}
    after = stock_snapshot(product, branch_product, notes=notes, **extra)

    add_audit_event(
        user_id=account_user_id,
        entity_type="product",
        entity_id=product.id,
        action=action,
        branch_id=branch_id,
        before=before,
        after=after,
    )
    account = db.session.get(User, account_user_id)
    db.session.add(EJournalEntry(
        user_id=account_user_id,
        organization_id=membership.organization_id,
        branch_id=branch_id,
        created_by_membership_id=membership.id,
        entry_date=business_today(account.business_day_cutoff),
        entry_type="adjustment",
        reference_id=product.id,
        snapshot_json=json.dumps({
            "type": action,
            "product_id": product.id,
            "product_name": product.name,
            **({"quantity_added": float(delta)} if delta > 0 else {"quantity_removed": float(-delta)}),
            "before_stock": before["stock_quantity"],
            "after_stock": after["stock_quantity"],
            "notes": notes,
        }),
    ))
    return before, after
