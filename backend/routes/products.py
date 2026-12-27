from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime
import json
import os
from uuid import uuid4
from werkzeug.utils import secure_filename
from supabase import create_client

from models.db import db
from models.branch_product import BranchProduct
from models.product import Product
from services.auth_context import acting_user, business_account_id
from services.compliance import add_audit_event
from services.business_time import to_business_iso
from services.rbac import permission_required, roles_required
from services.tenant_scope import TenantScopeError, resolve_branch_id, tenant_membership
from services.product_images import (
    LEGACY_LOCAL_PATH_PREFIX,
    local_storage_relative_path,
    partitioned_image_path,
    shrink_picture,
    validate_partitioned_image_path,
)
from utils.validators import validate_product_payload

products_bp = Blueprint("products", __name__)
ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


_storage_clients = {}


def _supabase_storage_client():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.getenv("SUPABASE_STORAGE_BUCKET", "product-images")
    if not url or not key:
        return None, bucket
    # Building a client is slow; reuse one per process for the same settings.
    client = _storage_clients.get((url, key))
    if client is None:
        client = _storage_clients[(url, key)] = create_client(url, key)
    return client, bucket


IMAGE_LINK_SECONDS = 300


def _signed_image_urls(products):
    """Image links for many products: {product id: url or None}.

    Images in Supabase storage are signed in one request instead of one each;
    other images (legacy local files, plain URLs) need no request at all.
    """
    urls = {}
    to_sign = {}
    for product in products:
        path = product.image_storage_path
        if path and not path.startswith(LEGACY_LOCAL_PATH_PREFIX):
            to_sign.setdefault(path, []).append(product)
        elif path or product.image_url:
            urls[product.id] = _product_image_url(product)
    if not to_sign:
        return urls
    supabase, bucket = _supabase_storage_client()
    if not supabase:
        for group in to_sign.values():
            for product in group:
                urls[product.id] = _product_image_url(product)
        return urls
    signed = {}
    try:
        for item in supabase.storage.from_(bucket).create_signed_urls(
            list(to_sign), IMAGE_LINK_SECONDS
        ) or []:
            link = item.get("signedURL") or item.get("signed_url")
            if item.get("path") and link and not item.get("error"):
                signed[item["path"]] = link
    except Exception as exc:
        current_app.logger.warning(
            "Batch product image signing failed: %s", type(exc).__name__
        )
    for path, group in to_sign.items():
        for product in group:
            urls[product.id] = signed.get(path)
    return urls


def _product_image_url(product):
    storage_path = product.image_storage_path
    if storage_path:
        if storage_path.startswith(LEGACY_LOCAL_PATH_PREFIX):
            relative = local_storage_relative_path(storage_path)
            return f"/static/{relative}"

        supabase, bucket = _supabase_storage_client()
        if supabase:
            signed = supabase.storage.from_(bucket).create_signed_url(
                storage_path, IMAGE_LINK_SECONDS
            )
            if isinstance(signed, dict):
                return signed.get("signedURL") or signed.get("signed_url")
            return str(signed) if signed else None

        if os.getenv("FLASK_ENV", "development").lower() in {
            "development", "test", "testing"
        }:
            relative = local_storage_relative_path(storage_path)
            return f"/static/{relative}"
        return None
    return product.image_url


def _product_to_dict(p: Product, branch_product: BranchProduct) -> dict:
    has_image = bool(p.image_storage_path or p.image_url)
    return {
        "id": p.id,
        "name": p.name,
        "category": p.category,
        "cut_type": p.cut_type,
        "pricing_type": p.pricing_type,
        "price": float(p.price),
        "unit": p.unit,
        "sku": p.sku,
        "stock_quantity": float(branch_product.stock_quantity),
        "low_stock_threshold": float(branch_product.low_stock_threshold),
        "tax_classification": p.tax_classification,
        "statutory_discount_eligible": p.statutory_discount_eligible is not False,
        # Storage-backed images are resolved through the authenticated endpoint
        # below so signed capability URLs never enter audit snapshots.
        "image_url": p.image_url if not p.image_storage_path else None,
        "image_storage_path": p.image_storage_path,
        "image_access_url": (
            f"/products/{p.id}/image-url?branch_id={branch_product.branch_id}"
            if has_image else None
        ),
        "has_image": has_image,
        "is_active": branch_product.is_active,
        "is_archived": branch_product.is_archived,
        "archived_at": to_business_iso(branch_product.archived_at),
        "created_at": to_business_iso(p.created_at),
        "updated_at": to_business_iso(p.updated_at),
    }


def _default_tax_classification(category: str) -> str:
    return "exempt" if category in ("beef", "pork", "chicken", "fish", "veggies") else "standard"


def _log_action(user_id, entity_id, action, branch_id, before=None, after=None):
    add_audit_event(
        user_id=user_id,
        entity_type="product",
        entity_id=entity_id,
        action=action,
        branch_id=branch_id,
        before=before,
        after=after,
    )


def _branch_id(data=None):
    requested = (data or {}).get("branch_id") or request.args.get("branch_id")
    return resolve_branch_id(requested, required=True)


def _product_and_inventory(product_id, branch_id, *, archived=None, lock=False):
    membership = tenant_membership()
    query = (
        db.session.query(Product, BranchProduct)
        .join(
            BranchProduct,
            (BranchProduct.product_id == Product.id)
            & (BranchProduct.organization_id == Product.organization_id),
        )
        .filter(
            Product.id == product_id,
            Product.organization_id == membership.organization_id,
            BranchProduct.branch_id == branch_id,
        )
    )
    if archived is not None:
        query = query.filter(BranchProduct.is_archived.is_(archived))
    if lock:
        query = query.with_for_update()
    return query.first()


@products_bp.route("/upload-image", methods=["POST"])
@jwt_required()
@permission_required("products")
def upload_product_image():
    user_id = business_account_id()
    membership = tenant_membership()
    try:
        branch_id = resolve_branch_id(
            request.form.get("branch_id") or request.args.get("branch_id"),
            required=True,
        )
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    image = request.files.get("image")
    if not image or not image.filename:
        return jsonify({"error": "Image file is required"}), 400

    filename = secure_filename(image.filename)
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        return jsonify({"error": "Use a PNG, JPG, JPEG, or WEBP image"}), 400

    image.seek(0, os.SEEK_END)
    size = image.tell()
    image.seek(0)
    # Pictures are shrunk before they're stored, so a full phone photo is fine.
    if size > 15 * 1024 * 1024:
        return jsonify({"error": "Image must be 15 MB or smaller"}), 400

    # Store a small copy: pictures show as tiles, and full camera photos
    # made every page that lists products slow to fill in.
    shrunk = shrink_picture(image.read())
    if shrunk is None:
        return jsonify({"error": "That file isn't a picture we can read. Use a PNG, JPG or WEBP image"}), 400
    payload, extension, content_type = shrunk

    stored_name = f"{uuid4().hex}.{extension}"
    storage_path = partitioned_image_path(
        membership.organization_id, branch_id, stored_name
    )

    supabase, bucket = _supabase_storage_client()
    if supabase:
        try:
            supabase.storage.from_(bucket).upload(
                storage_path,
                payload,
                {"content-type": content_type, "upsert": "false"},
            )
        except Exception as exc:
            current_app.logger.warning("Product image upload failed: %s", type(exc).__name__)
            return jsonify({
                "error": "Image upload failed. Check Supabase Storage bucket and service role settings.",
            }), 500
    else:
        if os.getenv("FLASK_ENV", "development").lower() not in {
            "development", "test", "testing"
        }:
            return jsonify({
                "error": "Supabase Storage configuration is required for image uploads"
            }), 503
        relative_dir = os.path.join("uploads", "product-images", *storage_path.split("/"))
        relative_dir = os.path.dirname(relative_dir)
        upload_dir = os.path.join(current_app.static_folder, relative_dir)
        os.makedirs(upload_dir, exist_ok=True)
        with open(os.path.join(upload_dir, stored_name), "wb") as stored:
            stored.write(payload)
    return jsonify({
        "image_storage_path": storage_path,
        "organization_id": membership.organization_id,
        "branch_id": branch_id,
    }), 201


@products_bp.route("/<int:product_id>/image-url", methods=["GET"])
@jwt_required()
def get_product_image_url(product_id):
    try:
        branch_id = _branch_id()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    result = _product_and_inventory(product_id, branch_id)
    if not result:
        return jsonify({"error": "Product image not found"}), 404
    product, _branch_product = result
    if not product.image_storage_path and not product.image_url:
        return jsonify({"error": "Product image not found"}), 404
    try:
        image_url = _product_image_url(product)
    except Exception as exc:
        current_app.logger.warning(
            "Product image signing failed for product %s: %s",
            product.id,
            type(exc).__name__,
        )
        return jsonify({"error": "Product image is temporarily unavailable"}), 503
    if not image_url:
        return jsonify({"error": "Product image is temporarily unavailable"}), 503
    return jsonify({"image_url": image_url, "expires_in": 300}), 200


@products_bp.route("/image-urls", methods=["GET"])
@jwt_required()
def list_product_image_urls():
    """Links for every product image in a branch, signed in one go.

    Same access as one image's link: products of the caller's organization
    stocked in a branch the caller may see. Archived products are included
    only with ``include_archived=1``.
    """
    try:
        branch_id = _branch_id()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    membership = tenant_membership()
    query = (
        db.session.query(Product)
        .join(
            BranchProduct,
            (BranchProduct.product_id == Product.id)
            & (BranchProduct.organization_id == Product.organization_id),
        )
        .filter(
            Product.organization_id == membership.organization_id,
            BranchProduct.branch_id == branch_id,
            (Product.image_storage_path.isnot(None)) | (Product.image_url.isnot(None)),
        )
    )
    if request.args.get("include_archived") not in {"1", "true"}:
        query = query.filter(BranchProduct.is_archived.is_(False))
    urls = _signed_image_urls(query.all())
    return jsonify({
        "images": {str(product_id): url for product_id, url in urls.items() if url},
        "expires_in": IMAGE_LINK_SECONDS,
    }), 200


@products_bp.route("/", methods=["GET"])
@jwt_required()
def list_products():
    category = request.args.get("category")
    try:
        branch_id = _branch_id()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    membership = tenant_membership()
    query = (
        db.session.query(Product, BranchProduct)
        .join(
            BranchProduct,
            (BranchProduct.product_id == Product.id)
            & (BranchProduct.organization_id == Product.organization_id),
        )
        .filter(
            Product.organization_id == membership.organization_id,
            BranchProduct.branch_id == branch_id,
            BranchProduct.is_archived.is_(False),
        )
    )
    if category:
        query = query.filter(Product.category == category)

    products = query.order_by(Product.name).all()
    return jsonify([_product_to_dict(p, bp) for p, bp in products]), 200


@products_bp.route("/archived", methods=["GET"])
@jwt_required()
def list_archived_products():
    try:
        branch_id = _branch_id()
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    membership = tenant_membership()
    products = (
        db.session.query(Product, BranchProduct)
        .join(BranchProduct, (BranchProduct.product_id == Product.id) & (BranchProduct.organization_id == Product.organization_id))
        .filter(
            Product.organization_id == membership.organization_id,
            BranchProduct.branch_id == branch_id,
            BranchProduct.is_archived.is_(True),
        )
        .order_by(BranchProduct.archived_at.desc())
        .all()
    )
    return jsonify([_product_to_dict(p, bp) for p, bp in products]), 200


@products_bp.route("/", methods=["POST"])
@jwt_required()
@permission_required("products")
def create_product():
    user_id = business_account_id()
    data = request.get_json() or {}
    try:
        branch_id = _branch_id(data)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    membership = tenant_membership()

    try:
        image_storage_path = validate_partitioned_image_path(
            data.get("image_storage_path"), membership.organization_id, branch_id
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        validated = validate_product_payload(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    product = Product(
        user_id=user_id,
        organization_id=membership.organization_id,
        name=data["name"],
        category=validated["category"],
        cut_type=validated.get("cut_type"),
        pricing_type=validated["pricing_type"],
        price=validated["price"],
        unit=validated.get("unit") or ("kg" if validated["category"] != "retail" else "pcs"),
        sku=data.get("sku"),
        stock_quantity=validated.get("stock_quantity", 0),
        low_stock_threshold=validated.get("low_stock_threshold", 0),
        tax_classification=validated.get("tax_classification") or _default_tax_classification(validated["category"]),
        statutory_discount_eligible=validated.get("statutory_discount_eligible", True),
        image_storage_path=image_storage_path,
    )
    db.session.add(product)
    db.session.flush()  # get product.id before commit
    branch_product = BranchProduct(
        organization_id=membership.organization_id,
        branch_id=branch_id,
        product_id=product.id,
        stock_quantity=validated.get("stock_quantity", 0),
        low_stock_threshold=validated.get("low_stock_threshold", 0),
        is_active=True,
        is_archived=False,
    )
    db.session.add(branch_product)
    db.session.flush()

    _log_action(user_id, product.id, "create", branch_id, after=_product_to_dict(product, branch_product))
    db.session.commit()

    return jsonify(_product_to_dict(product, branch_product)), 201


@products_bp.route("/<int:product_id>", methods=["PUT"])
@jwt_required()
@permission_required("products")
def update_product(product_id):
    user_id = business_account_id()
    data = request.get_json() or {}
    try:
        branch_id = _branch_id(data)
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    result = _product_and_inventory(product_id, branch_id)
    if not result:
        return jsonify({"error": "Product not found"}), 404
    product, branch_product = result

    before = _product_to_dict(product, branch_product)
    if "stock_quantity" in data:
        return jsonify({
            "error": "Use inventory restock or adjustment endpoints to change stock quantity"
        }), 400

    try:
        validated = validate_product_payload(
            data,
            partial=True,
            current_category=product.category,
            current_cut_type=product.cut_type,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    for field in ["name", "category", "cut_type", "pricing_type", "price", "unit",
                   "sku", "low_stock_threshold", "tax_classification",
                   "statutory_discount_eligible", "is_active"]:
        if field in data:
            setattr(product, field, validated[field] if field in validated else data[field])
    if "image_storage_path" in data:
        requested_image_path = data.get("image_storage_path")
        if requested_image_path != product.image_storage_path:
            try:
                requested_image_path = validate_partitioned_image_path(
                    requested_image_path,
                    product.organization_id,
                    branch_id,
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        product.image_storage_path = requested_image_path
    if "cut_type" in validated:
        product.cut_type = validated["cut_type"]
    if "low_stock_threshold" in validated:
        branch_product.low_stock_threshold = validated["low_stock_threshold"]
    if "is_active" in data:
        branch_product.is_active = data["is_active"]

    product.updated_at = datetime.utcnow()
    db.session.flush()

    _log_action(user_id, product.id, "update", branch_id, before=before, after=_product_to_dict(product, branch_product))
    db.session.commit()

    return jsonify(_product_to_dict(product, branch_product)), 200


@products_bp.route("/<int:product_id>/archive", methods=["POST"])
@jwt_required()
@permission_required("products")
def archive_product(product_id):
    user_id = business_account_id()
    try:
        branch_id = _branch_id(request.get_json(silent=True) or {})
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    result = _product_and_inventory(product_id, branch_id)
    if not result:
        return jsonify({"error": "Product not found"}), 404
    product, branch_product = result

    before = _product_to_dict(product, branch_product)
    branch_product.is_archived = True
    branch_product.archived_at = datetime.utcnow()
    db.session.flush()

    _log_action(user_id, product.id, "archive", branch_id, before=before, after=_product_to_dict(product, branch_product))
    db.session.commit()

    return jsonify({"message": "Product archived"}), 200


@products_bp.route("/<int:product_id>/restore", methods=["POST"])
@jwt_required()
@permission_required("products")
def restore_product(product_id):
    user_id = business_account_id()
    try:
        branch_id = _branch_id(request.get_json(silent=True) or {})
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    result = _product_and_inventory(product_id, branch_id, archived=True)
    if not result:
        return jsonify({"error": "Archived product not found"}), 404
    product, branch_product = result

    before = _product_to_dict(product, branch_product)
    branch_product.is_archived = False
    branch_product.archived_at = None
    db.session.flush()

    _log_action(user_id, product.id, "restore", branch_id, before=before, after=_product_to_dict(product, branch_product))
    db.session.commit()

    return jsonify({"message": "Product restored"}), 200


@products_bp.route("/<int:product_id>", methods=["DELETE"])
@jwt_required()
@permission_required("products")
def delete_product(product_id):
    user_id = business_account_id()
    try:
        branch_id = _branch_id(request.get_json(silent=True) or {})
    except TenantScopeError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    result = _product_and_inventory(product_id, branch_id)
    if not result:
        return jsonify({"error": "Product not found"}), 404
    product, branch_product = result

    if not branch_product.is_archived:
        return jsonify({"error": "Product must be archived before permanent deletion"}), 400

    before = _product_to_dict(product, branch_product)
    _log_action(user_id, product.id, "delete", branch_id, before=before)

    db.session.delete(branch_product)
    db.session.flush()
    remaining_assignments = BranchProduct.query.filter_by(product_id=product.id).count()
    if remaining_assignments == 0:
        db.session.delete(product)
    db.session.commit()

    return jsonify({"message": "Product permanently deleted"}), 200
