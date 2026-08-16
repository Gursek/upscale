from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse


SUPABASE_OBJECT_MARKERS = (
    "/storage/v1/object/public/",
    "/storage/v1/object/sign/",
)
LEGACY_LOCAL_PREFIX = "/static/uploads/products/"
LEGACY_LOCAL_PATH_PREFIX = "legacy-local:"


def partitioned_image_prefix(organization_id, branch_id):
    return f"organizations/{int(organization_id)}/branches/{int(branch_id)}/products/"


def partitioned_image_path(organization_id, branch_id, stored_name):
    safe_name = PurePosixPath(str(stored_name)).name
    if not safe_name or safe_name != str(stored_name):
        raise ValueError("Invalid image filename")
    return f"{partitioned_image_prefix(organization_id, branch_id)}{safe_name}"


def validate_partitioned_image_path(path, organization_id, branch_id):
    if path in (None, ""):
        return None
    normalized = str(path).strip()
    prefix = partitioned_image_prefix(organization_id, branch_id)
    if not normalized.startswith(prefix):
        raise ValueError("Product image does not belong to this organization and branch")
    filename = normalized[len(prefix):]
    if not filename or "/" in filename or PurePosixPath(filename).name != filename:
        raise ValueError("Invalid product image path")
    return normalized


def legacy_storage_path(image_url):
    """Map an existing URL to its object lookup without moving the object."""
    if not image_url:
        return None
    value = str(image_url).strip()
    if value.startswith(LEGACY_LOCAL_PREFIX):
        relative = value[len("/static/"):]
        return f"{LEGACY_LOCAL_PATH_PREFIX}{relative}"

    parsed = urlparse(value)
    for marker in SUPABASE_OBJECT_MARKERS:
        if marker not in parsed.path:
            continue
        bucket_and_path = parsed.path.split(marker, 1)[1]
        if "/" not in bucket_and_path:
            return None
        _bucket, object_path = bucket_and_path.split("/", 1)
        object_path = unquote(object_path).strip("/")
        return object_path or None
    return None


def local_storage_relative_path(storage_path):
    if not storage_path:
        return None
    if storage_path.startswith(LEGACY_LOCAL_PATH_PREFIX):
        return storage_path[len(LEGACY_LOCAL_PATH_PREFIX):]
    return f"uploads/product-images/{storage_path}"
