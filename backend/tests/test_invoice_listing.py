from tests.test_compliance_expanded import _app, _invoice, _json, _product, _register


def _setup(count=5):
    app = _app()
    client = app.test_client()
    _, headers = _register(client)
    product = _product(client, headers, price="10.00", stock="100")
    invoices = [_invoice(client, headers, product) for _ in range(count)]
    return app, client, headers, invoices


def test_list_without_limit_keeps_legacy_bare_list_contract():
    _, client, headers, invoices = _setup(3)

    listed = _json(client.get("/api/invoices/", headers=headers), 200)

    assert isinstance(listed, list)
    assert [item["id"] for item in listed] == [inv["id"] for inv in reversed(invoices)]
    assert all(len(item["items"]) == 1 for item in listed)


def test_paginated_list_returns_pages_and_whole_period_summary():
    _, client, headers, invoices = _setup(5)
    _json(client.post(
        f"/api/invoices/{invoices[0]['id']}/void",
        headers=headers,
        json={"reason": "Test void"},
    ), 200)

    first = _json(client.get("/api/invoices/?limit=2&offset=0", headers=headers), 200)
    second = _json(client.get("/api/invoices/?limit=2&offset=2", headers=headers), 200)
    last = _json(client.get("/api/invoices/?limit=2&offset=4", headers=headers), 200)

    assert [len(first["items"]), len(second["items"]), len(last["items"])] == [2, 2, 1]
    assert first["has_more"] and second["has_more"] and not last["has_more"]
    seen = [i["id"] for page in (first, second, last) for i in page["items"]]
    assert sorted(seen) == sorted(inv["id"] for inv in invoices)
    assert first["total_count"] == 5
    assert first["summary"] == {
        "invoice_count": 5,
        "active_count": 4,
        "voided_count": 1,
        "active_total": 40.0,
    }


def test_paginated_search_filters_page_but_not_summary():
    _, client, headers, invoices = _setup(3)
    target = invoices[1]["invoice_number"]

    page = _json(
        client.get(f"/api/invoices/?limit=50&q={target}", headers=headers), 200
    )

    assert [item["invoice_number"] for item in page["items"]] == [target]
    assert page["total_count"] == 1
    assert page["summary"]["invoice_count"] == 3


def test_paginated_list_rejects_bad_limits():
    _, client, headers, _ = _setup(1)

    for query in ("limit=0", "limit=201", "limit=abc", "limit=10&offset=-1"):
        response = client.get(f"/api/invoices/?{query}", headers=headers)
        assert response.status_code == 400, query


def test_api_responses_carry_server_timing_header():
    _, client, headers, _ = _setup(1)

    response = client.get("/api/invoices/?limit=10", headers=headers)

    assert "db;dur=" in response.headers["Server-Timing"]


def test_search_finds_sales_by_customer_or_discount_holder_name():
    _, client, headers, _ = _setup(1)
    product = _product(client, headers, name="Pork", price="100.00", stock="20")
    discounted = _invoice(client, headers, product,
        discount_type="senior_citizen", discount_id_no="SC-7", discount_beneficiary_name="Remedios Cruz")

    page = _json(client.get("/api/invoices/?limit=50&q=remedios", headers=headers), 200)
    assert [item["id"] for item in page["items"]] == [discounted["id"]]

    nobody = _json(client.get("/api/invoices/?limit=50&q=nobody-by-this-name", headers=headers), 200)
    assert nobody["items"] == [] and nobody["total_count"] == 0
