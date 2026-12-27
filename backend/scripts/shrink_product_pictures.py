"""Replace each product's stored picture with a small WebP copy.

Pictures uploaded before shrink-on-upload are full camera photos (often
over 1 MB) shown as small tiles, so pages that list products are slow to
fill in. For each product picture in Supabase storage this script:

1. downloads the original,
2. saves a copy at most 800 px on its longest side as WebP, beside the
   original in the same organization and branch folder,
3. points the product at the copy and records that in the activity log.

Originals are never deleted or changed, so a product can be pointed back
at its original if needed (the log keeps the old path).

It only previews unless --apply is given. It needs DATABASE_URL,
SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY for the target project.

    python scripts/shrink_product_pictures.py            # preview
    python scripts/shrink_product_pictures.py --apply    # do it
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import PurePosixPath
from uuid import uuid4

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from models.db import db  # noqa: E402
from models.membership import Membership  # noqa: E402
from models.product import Product  # noqa: E402
from services.auth_context import business_account_for  # noqa: E402
from services.compliance import add_audit_event  # noqa: E402
from services.product_images import (  # noqa: E402
    LEGACY_LOCAL_PATH_PREFIX,
    PICTURE_MAX_SIDE,
    shrink_picture,
)

ACTOR = "Picture resize (system)"


def _storage():
    from routes.products import _supabase_storage_client

    client, bucket = _supabase_storage_client()
    if not client:
        sys.exit("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required.")
    return client.storage.from_(bucket)


def shrink_all(storage, *, apply: bool, log=print) -> dict:
    """Shrink every stored product picture; call inside an app context."""
    products = (
        Product.query
        .filter(Product.image_storage_path.isnot(None))
        .order_by(Product.organization_id, Product.id)
        .all()
    )
    copies: dict[str, str] = {}  # original path -> copy path, shared pictures once
    before_total = after_total = changed = skipped = 0

    for product in products:
        original = product.image_storage_path
        if original.startswith(LEGACY_LOCAL_PATH_PREFIX) or original.endswith(".webp"):
            skipped += 1
            continue

        if original not in copies:
            try:
                data = storage.download(original)
            except Exception as exc:
                log(f"  product {product.id}: could not download ({type(exc).__name__}), left as is")
                skipped += 1
                continue
            shrunk = shrink_picture(data)
            if shrunk is None:
                log(f"  product {product.id}: not a readable picture, left as is")
                skipped += 1
                continue
            payload, extension, content_type = shrunk
            if len(payload) >= len(data):
                log(f"  product {product.id}: already small ({len(data) // 1024} KB), left as is")
                skipped += 1
                continue
            copy = str(PurePosixPath(original).parent / f"{uuid4().hex}.{extension}")
            log(
                f"  product {product.id}: {len(data) // 1024} KB -> {len(payload) // 1024} KB"
                f" (max {PICTURE_MAX_SIDE} px)"
            )
            before_total += len(data)
            after_total += len(payload)
            if apply:
                storage.upload(copy, payload, {"content-type": content_type, "upsert": "false"})
            copies[original] = copy

        if apply:
            account = business_account_for(product.organization_id)
            owner = (
                Membership.query
                .filter_by(organization_id=product.organization_id, role="owner")
                .order_by(Membership.id)
                .first()
            )
            product.image_storage_path = copies[original]
            add_audit_event(
                user_id=account.id,
                entity_type="product",
                entity_id=product.id,
                action="shrink_image",
                actor=ACTOR,
                membership=owner,
                before={"image_storage_path": original},
                after={"image_storage_path": copies[original]},
            )
            db.session.commit()
        changed += 1

    verb = "Shrank" if apply else "Would shrink"
    log(
        f"{verb} {changed} product pictures ({len(copies)} files):"
        f" {before_total // 1024} KB -> {after_total // 1024} KB. Left as is: {skipped}."
    )
    if not apply and changed:
        log("Preview only. Run again with --apply to make the copies.")
    return {"changed": changed, "files": len(copies), "skipped": skipped,
            "before_bytes": before_total, "after_bytes": after_total}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the copies and update products")
    args = parser.parse_args()

    if not os.getenv("DATABASE_URL"):
        sys.exit("Set DATABASE_URL explicitly for the database to change.")

    app = create_app()
    with app.app_context():
        shrink_all(_storage(), apply=args.apply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
