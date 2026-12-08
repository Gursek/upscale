from tests.test_compliance_expanded import _json
from tests.test_expenses import _setup


def _stocked(client, headers, name, stock, threshold="0"):
    return _json(client.post("/api/products/", headers=headers, json={
        "name": name,
        "category": "retail",
        "pricing_type": "fixed",
        "price": "10.00",
        "stock_quantity": stock,
        "low_stock_threshold": threshold,
        "unit": "pcs",
        "tax_classification": "standard",
    }), 201)


def test_dashboard_lists_low_and_out_of_stock_like_the_inventory_page():
    _, client, owner, _, _ = _setup()
    _stocked(client, owner, "Plenty", "50", threshold="5")
    _stocked(client, owner, "Running low", "3", threshold="5")
    _stocked(client, owner, "Gone, with alert", "0", threshold="5")
    # No low alert set, but empty is still out of stock.
    _stocked(client, owner, "Gone, no alert", "0")
    _stocked(client, owner, "No alert, has stock", "4")

    payload = _json(client.get("/api/dashboard/", headers=owner), 200)

    assert payload["low_stock_count"] == 1
    assert payload["out_of_stock_count"] == 2
    listed = {item["name"]: item["status"] for item in payload["low_stock_products"]}
    assert listed == {"Running low": "low", "Gone, with alert": "out", "Gone, no alert": "out"}
    assert len(payload["business_date"]) == 10


def test_dashboard_counts_every_low_product_not_just_the_ten_listed():
    _, client, owner, _, _ = _setup()
    for index in range(12):
        _stocked(client, owner, f"Low {index}", "1", threshold="5")

    payload = _json(client.get("/api/dashboard/", headers=owner), 200)

    assert len(payload["low_stock_products"]) == 10
    assert payload["low_stock_count"] == 12
    assert payload["out_of_stock_count"] == 0
