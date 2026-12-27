"""What the printed invoice shows, and the TIN formats that feed it."""

import pytest

# Import the app first: the models package only loads cleanly through it.
from tests.test_invoice_submission_api import (  # noqa: F401  (fixture)
    _account,
    _payload,
    _product,
    submission_app,
)
from models.invoice import Invoice  # noqa: E402
from services.discounts import statutory_discount_label  # noqa: E402
from services.tax_ids import TaxIdError, normalize_branch_code, normalize_tin  # noqa: E402


def test_tin_formats():
    assert normalize_tin("123456789") == "123-456-789"
    assert normalize_tin(" 123-456-789 ") == "123-456-789"
    assert normalize_tin("") is None and normalize_tin(None) is None
    assert normalize_tin("123456789000", allow_branch=True) == "123-456-789-000"
    assert normalize_tin("123-456-789-00000", allow_branch=True) == "123-456-789-00000"
    for bad in ("12345678", "123-456-789-000", "12345678A"):
        with pytest.raises(TaxIdError):
            normalize_tin(bad)
    with pytest.raises(TaxIdError):
        normalize_tin("1234567890", allow_branch=True)
    assert normalize_branch_code("00012") == "00012"
    with pytest.raises(TaxIdError):
        normalize_branch_code("123")


def test_discount_labels_carry_the_rate():
    assert statutory_discount_label("senior_citizen") == "SC 20%"
    assert statutory_discount_label("pwd") == "PWD 20%"
    assert statutory_discount_label("naac") == "NAAC 20%"
    assert statutory_discount_label("solo_parent") == "Solo Parent 10%"
    assert statutory_discount_label(None) is None


def test_settings_take_the_nine_digit_tin_and_both_branch_codes(submission_app):
    client = submission_app.test_client()
    account = _account(client, "settingtin")
    headers = account["headers"]

    with_branch = client.put("/api/auth/me", headers=headers, json={"tin": "123-456-789-000"})
    assert with_branch.status_code == 400
    assert "branch code in its own field" in with_branch.get_json()["error"]
    short_code = client.put("/api/auth/me", headers=headers, json={
        "accredited_supplier_branch_code": "12",
    })
    assert short_code.status_code == 400

    saved = client.put("/api/auth/me", headers=headers, json={
        "tin": "123456789",
        "accredited_supplier_tin": "987 654 321",
        "accredited_supplier_branch_code": "00002",
    })
    assert saved.status_code == 200, saved.get_json()
    body = saved.get_json()
    assert body["tin"] == "123-456-789"
    assert body["accredited_supplier_tin"] == "987-654-321"
    assert body["accredited_supplier_branch_code"] == "00002"
    assert "accredited_supplier_branch_code" not in body["compliance"]["missing_fields"]


def test_checkout_refuses_a_malformed_buyer_tin_and_stores_a_valid_one(submission_app):
    client = submission_app.test_client()
    account = _account(client, "buyertin")
    product = _product(client, account)

    bad = client.post("/api/invoices/", headers=account["headers"],
                      json=_payload(account, product["id"], buyer_tin="12345"))
    assert bad.status_code == 400
    assert bad.get_json()["code"] == "BUYER_TIN_INVALID"
    bad_card = client.post("/api/invoices/", headers=account["headers"], json=_payload(
        account, product["id"], discount_type="senior_citizen", discount_id_no="SC-1",
        discount_beneficiary_name="Lola", discount_beneficiary_tin="99",
    ))
    assert bad_card.get_json()["code"] == "DISCOUNT_BENEFICIARY_TIN_INVALID"
    with submission_app.app_context():
        assert Invoice.query.count() == 0

    good = client.post("/api/invoices/", headers=account["headers"],
                       json=_payload(account, product["id"], buyer_tin="123456789 00000"))
    assert good.status_code == 201, good.get_json()
    assert good.get_json()["buyer_tin"] == "123-456-789-00000"


def test_a_discount_needs_the_cardholder_name(submission_app):
    client = submission_app.test_client()
    account = _account(client, "cardname")
    product = _product(client, account)
    response = client.post("/api/invoices/", headers=account["headers"], json=_payload(
        account, product["id"], discount_type="pwd", discount_id_no="PWD-1",
    ))
    assert response.status_code == 400
    assert response.get_json()["error"] == "Discount beneficiary name is required"


def test_non_vat_receipt_shows_sspt_rate_style_and_supplier_branch(submission_app):
    client = submission_app.test_client()
    account = _account(client, "receipt")
    product = _product(client, account)
    assert client.put("/api/auth/me", headers=account["headers"], json={
        "accredited_supplier_tin": "987654321",
        "accredited_supplier_branch_code": "00002",
    }).status_code == 200

    sale = client.post("/api/invoices/", headers=account["headers"], json=_payload(
        account, product["id"],
        buyer_name="Kainan Corp", buyer_business_style="Carinderia",
        discount_type="senior_citizen", discount_id_no="SC-7",
        discount_beneficiary_name="Lola Nena", discount_beneficiary_tin="111222333",
    ))
    assert sale.status_code == 201, sale.get_json()
    invoice = sale.get_json()
    assert invoice["discount_label"] == "SC 20%"

    html = client.get(f"/api/invoices/{invoice['id']}/print", headers=account["headers"]).get_data(as_text=True)
    assert "NON-VAT REG TIN" in html
    for vat_only in ("VATable Sales", "Zero-Rated Sales", "VAT Amount", "VAT Deduction"):
        assert vat_only not in html, vat_only
    assert "SSPT Sales" in html and "VAT-Exempt Sales" in html
    assert "Discount (SC 20%)" in html and "(SC 20%)<br>" in html
    assert "Business style: Carinderia" in html
    assert "Beneficiary: Lola Nena" in html and "TIN: 111-222-333" in html
    assert "Supplier TIN: 987-654-321-00002" in html


def test_receipt_tin_is_blank_until_a_tin_is_set():
    from services.slip_html import seller_tin

    assert seller_tin({"tin": "", "branch_code": None}) == ""
    assert seller_tin({"tin": None}) == ""
    assert seller_tin({"tin": "123-456-789", "branch_code": None}) == "123-456-789-00000"
    assert seller_tin({"tin": "123-456-789", "branch_code": "00002"}) == "123-456-789-00002"
