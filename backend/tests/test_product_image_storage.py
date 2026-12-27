from io import BytesIO

import pytest

from app import create_app
from models.db import db
from services.product_images import (
    legacy_storage_path,
    partitioned_image_path,
    validate_partitioned_image_path,
)


PASSWORD = "Strong1!"


def _picture(width=40, height=30, fmt="PNG"):
    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (width, height), (200, 40, 40)).save(out, format=fmt)
    return out.getvalue()


class FakeBucket:
    def __init__(self):
        self.uploads = []
        self.signed_paths = []

    def upload(self, path, payload, options):
        self.uploads.append((path, payload, options))
        return {"path": path}

    def create_signed_url(self, path, expires_in):
        self.signed_paths.append((path, expires_in))
        return {"signedURL": f"https://storage.example.invalid/signed/{path}"}

    def create_signed_urls(self, paths, expires_in):
        self.batch_calls = getattr(self, "batch_calls", 0) + 1
        return [
            {"path": path, "signedURL": f"https://storage.example.invalid/signed/{path}", "error": None}
            for path in paths
        ]


class FakeStorage:
    def __init__(self, bucket):
        self.bucket = bucket

    def from_(self, _name):
        return self.bucket


class FakeSupabase:
    def __init__(self, bucket):
        self.storage = FakeStorage(bucket)


@pytest.fixture
def image_app(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "test")
    monkeypatch.setenv("AUTO_CREATE_DB", "false")
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "SECRET_KEY": "test-app-secret-that-is-at-least-32-bytes",
        "JWT_SECRET_KEY": "test-jwt-secret-that-is-at-least-32-bytes",
    })
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _register(client, label):
    response = client.post("/api/auth/register", json={
        "email": f"{label}@example.invalid",
        "password": PASSWORD,
        "business_name": f"{label.title()} Store",
    })
    assert response.status_code == 201, response.get_json()
    payload = response.get_json()
    account = {
        "organization_id": payload["user"]["context"]["organization_id"],
        "headers": {"Authorization": f"Bearer {payload['access_token']}"},
    }
    terminal = client.get("/api/terminals/", headers=account["headers"]).get_json()[0]
    account["branch_id"] = terminal["branch_id"]
    return account


def _product_payload(image_storage_path):
    return {
        "name": "Partitioned Image Product",
        "category": "retail",
        "pricing_type": "fixed",
        "price": "25.00",
        "stock_quantity": "5",
        "unit": "pcs",
        "image_storage_path": image_storage_path,
    }


def test_new_upload_is_partitioned_and_image_access_is_tenant_scoped(
    image_app, monkeypatch
):
    from routes import products as product_routes

    bucket = FakeBucket()
    fake_client = FakeSupabase(bucket)
    monkeypatch.setattr(
        product_routes,
        "_supabase_storage_client",
        lambda: (fake_client, "test-product-images"),
    )
    client = image_app.test_client()
    account_a = _register(client, "image-a")
    account_b = _register(client, "image-b")

    uploaded = client.post(
        "/api/products/upload-image",
        headers=account_a["headers"],
        data={
            "branch_id": str(account_a["branch_id"]),
            "image": (BytesIO(_picture()), "photo.png"),
        },
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    uploaded = uploaded.get_json()
    expected_prefix = (
        f"organizations/{account_a['organization_id']}/"
        f"branches/{account_a['branch_id']}/products/"
    )
    assert uploaded["image_storage_path"].startswith(expected_prefix)
    assert bucket.uploads[0][0] == uploaded["image_storage_path"]

    product = client.post(
        "/api/products/",
        headers=account_a["headers"],
        json=_product_payload(uploaded["image_storage_path"]),
    )
    assert product.status_code == 201, product.get_json()
    product = product.get_json()
    assert product["image_storage_path"] == uploaded["image_storage_path"]
    assert product["image_url"] is None

    own_image = client.get(
        f"/api{product['image_access_url']}", headers=account_a["headers"]
    )
    assert own_image.status_code == 200, own_image.get_json()
    assert own_image.get_json()["image_url"].startswith(
        "https://storage.example.invalid/signed/organizations/"
    )

    cross_organization = client.get(
        f"/api/products/{product['id']}/image-url?branch_id={account_b['branch_id']}",
        headers=account_b["headers"],
    )
    assert cross_organization.status_code == 404
    assert cross_organization.get_json()["error"] == "Product image not found"

    stolen_path = client.post(
        "/api/products/",
        headers=account_b["headers"],
        json=_product_payload(uploaded["image_storage_path"]),
    )
    assert stolen_path.status_code == 400
    assert "does not belong" in stolen_path.get_json()["error"]


def test_legacy_urls_map_without_moving_objects():
    assert legacy_storage_path(
        "https://project.supabase.co/storage/v1/object/public/"
        "product-images/products/42/photo%20one.webp"
    ) == "products/42/photo one.webp"
    assert legacy_storage_path(
        "/static/uploads/products/42/photo.jpg"
    ) == "legacy-local:uploads/products/42/photo.jpg"
    assert legacy_storage_path("https://images.example.invalid/catalog/photo.jpg") is None


def test_partition_validation_rejects_another_tenant_path():
    path = partitioned_image_path(10, 20, "photo.png")
    assert validate_partitioned_image_path(path, 10, 20) == path
    with pytest.raises(ValueError, match="does not belong"):
        validate_partitioned_image_path(path, 11, 20)
    with pytest.raises(ValueError, match="does not belong"):
        validate_partitioned_image_path(path, 10, 21)


def test_existing_public_bucket_is_changed_to_private(monkeypatch):
    from scripts import ensure_supabase_storage

    class Response:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload or {}
            self.text = ""

        def json(self):
            return self._payload

    captured = {}
    monkeypatch.setattr(ensure_supabase_storage, "load_dotenv", lambda: None)
    monkeypatch.setenv("SUPABASE_URL", "https://staging.example.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "test-product-images")
    monkeypatch.setattr(
        ensure_supabase_storage.requests,
        "get",
        lambda *_args, **_kwargs: Response(200, {"public": True}),
    )

    def fake_put(url, **kwargs):
        captured["url"] = url
        captured["json"] = kwargs["json"]
        return Response(200)

    monkeypatch.setattr(ensure_supabase_storage.requests, "put", fake_put)
    assert ensure_supabase_storage.main() == 0
    assert captured["url"].endswith("/storage/v1/bucket/test-product-images")
    assert captured["json"]["public"] is False


def test_hosted_upload_refuses_local_storage_fallback(image_app, monkeypatch):
    from routes import products as product_routes

    client = image_app.test_client()
    account = _register(client, "hosted-no-storage")
    monkeypatch.setattr(
        product_routes, "_supabase_storage_client", lambda: (None, "missing")
    )
    monkeypatch.setenv("FLASK_ENV", "production")
    response = client.post(
        "/api/products/upload-image",
        headers=account["headers"],
        data={
            "branch_id": str(account["branch_id"]),
            "image": (BytesIO(_picture()), "photo.png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 503
    assert "Supabase Storage configuration is required" in response.get_json()["error"]


def test_branch_image_links_are_signed_in_one_call_and_tenant_scoped(
    image_app, monkeypatch
):
    from routes import products as product_routes

    bucket = FakeBucket()
    fake_client = FakeSupabase(bucket)
    monkeypatch.setattr(
        product_routes,
        "_supabase_storage_client",
        lambda: (fake_client, "test-product-images"),
    )
    client = image_app.test_client()
    account_a = _register(client, "batch-a")
    account_b = _register(client, "batch-b")

    product_ids = []
    for name in ("First", "Second"):
        uploaded = client.post(
            "/api/products/upload-image",
            headers=account_a["headers"],
            data={
                "branch_id": str(account_a["branch_id"]),
                "image": (BytesIO(_picture()), "photo.png"),
            },
            content_type="multipart/form-data",
        ).get_json()
        payload = _product_payload(uploaded["image_storage_path"]) | {"name": name}
        created = client.post("/api/products/", headers=account_a["headers"], json=payload)
        assert created.status_code == 201, created.get_json()
        product_ids.append(created.get_json()["id"])
    no_image = _product_payload(None) | {"name": "Plain"}
    no_image.pop("image_storage_path")
    assert client.post("/api/products/", headers=account_a["headers"], json=no_image).status_code == 201

    links = client.get(
        f"/api/products/image-urls?branch_id={account_a['branch_id']}",
        headers=account_a["headers"],
    )
    assert links.status_code == 200, links.get_json()
    images = links.get_json()["images"]
    assert sorted(images) == sorted(str(pid) for pid in product_ids)
    assert all(url.startswith("https://storage.example.invalid/signed/") for url in images.values())
    assert bucket.batch_calls == 1
    assert bucket.signed_paths == []

    # Archived products only with include_archived.
    archived = client.post(
        f"/api/products/{product_ids[0]}/archive?branch_id={account_a['branch_id']}",
        headers=account_a["headers"],
    )
    assert archived.status_code == 200, archived.get_json()
    active_only = client.get(
        f"/api/products/image-urls?branch_id={account_a['branch_id']}",
        headers=account_a["headers"],
    ).get_json()["images"]
    assert list(active_only) == [str(product_ids[1])]
    with_archived = client.get(
        f"/api/products/image-urls?branch_id={account_a['branch_id']}&include_archived=1",
        headers=account_a["headers"],
    ).get_json()["images"]
    assert sorted(with_archived) == sorted(str(pid) for pid in product_ids)

    # Another shop sees none of them, and can't ask for the first shop's branch.
    other = client.get(
        f"/api/products/image-urls?branch_id={account_b['branch_id']}",
        headers=account_b["headers"],
    )
    assert other.status_code == 200
    assert other.get_json()["images"] == {}
    cross = client.get(
        f"/api/products/image-urls?branch_id={account_a['branch_id']}",
        headers=account_b["headers"],
    )
    assert cross.status_code in (403, 404)


def test_uploaded_pictures_are_shrunk_to_a_small_webp(image_app, monkeypatch):
    from PIL import Image

    from routes import products as product_routes

    bucket = FakeBucket()
    monkeypatch.setattr(
        product_routes,
        "_supabase_storage_client",
        lambda: (FakeSupabase(bucket), "test-product-images"),
    )
    client = image_app.test_client()
    account = _register(client, "shrink")

    big = _picture(2500, 1875, "JPEG")
    uploaded = client.post(
        "/api/products/upload-image",
        headers=account["headers"],
        data={"branch_id": str(account["branch_id"]), "image": (BytesIO(big), "photo.jpg")},
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    path = uploaded.get_json()["image_storage_path"]
    assert path.endswith(".webp")

    stored_path, stored_bytes, options = bucket.uploads[0]
    assert stored_path == path
    assert options["content-type"] == "image/webp"
    assert len(stored_bytes) < len(big)
    with Image.open(BytesIO(stored_bytes)) as stored:
        assert stored.format == "WEBP"
        assert stored.size == (800, 600)

    small = client.post(
        "/api/products/upload-image",
        headers=account["headers"],
        data={"branch_id": str(account["branch_id"]), "image": (BytesIO(_picture(300, 200)), "small.png")},
        content_type="multipart/form-data",
    )
    assert small.status_code == 201
    with Image.open(BytesIO(bucket.uploads[1][1])) as stored:
        assert stored.size == (300, 200)  # never enlarged

    not_a_picture = client.post(
        "/api/products/upload-image",
        headers=account["headers"],
        data={"branch_id": str(account["branch_id"]), "image": (BytesIO(b"not really a png"), "fake.png")},
        content_type="multipart/form-data",
    )
    assert not_a_picture.status_code == 400
    assert len(bucket.uploads) == 2


def test_shrink_script_copies_big_pictures_and_keeps_originals(image_app, monkeypatch):
    from PIL import Image

    from models.product import Product
    from routes import products as product_routes
    from scripts.shrink_product_pictures import shrink_all
    from services.integrity import verify_audit_chain

    bucket = FakeBucket()
    monkeypatch.setattr(
        product_routes,
        "_supabase_storage_client",
        lambda: (FakeSupabase(bucket), "test-product-images"),
    )
    client = image_app.test_client()
    account = _register(client, "script")
    prefix = (
        f"organizations/{account['organization_id']}/branches/{account['branch_id']}/products/"
    )
    big_path = prefix + "old-big.jpg"
    stored = {big_path: _picture(2400, 1600, "JPEG")}
    bucket.download = lambda path: stored[path]

    payload = _product_payload(big_path)
    created = client.post("/api/products/", headers=account["headers"], json=payload)
    assert created.status_code == 201, created.get_json()
    product_id = created.get_json()["id"]

    preview = shrink_all(bucket, apply=False, log=lambda _line: None)
    assert preview["changed"] == 1 and bucket.uploads == []
    assert db.session.get(Product, product_id).image_storage_path == big_path

    done = shrink_all(bucket, apply=True, log=lambda _line: None)
    assert done["changed"] == 1
    new_path = db.session.get(Product, product_id).image_storage_path
    assert new_path.startswith(prefix) and new_path.endswith(".webp")
    assert bucket.uploads[0][0] == new_path
    with Image.open(BytesIO(bucket.uploads[0][1])) as copy:
        assert max(copy.size) == 800
    assert big_path in stored  # original untouched
    # The change is in the activity log, and the log still checks out.
    chain = verify_audit_chain(account["organization_id"])
    assert chain["valid"], chain

    again = shrink_all(bucket, apply=True, log=lambda _line: None)
    assert again["changed"] == 0 and len(bucket.uploads) == 1
