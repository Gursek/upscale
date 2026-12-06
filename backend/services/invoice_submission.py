import hashlib
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID

from services.compliance import canonical_json
from services.tax_ids import TaxIdError, normalize_tin


class InvoiceSubmissionError(ValueError):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def _required_integer(data: dict, field: str) -> int:
    value = data.get(field)
    if value in (None, ""):
        raise InvoiceSubmissionError(
            f"{field} is required",
            f"{field.upper()}_REQUIRED",
        )
    if isinstance(value, bool):
        raise InvoiceSubmissionError(
            f"{field} must be an integer",
            f"INVALID_{field.upper()}",
        )
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise InvoiceSubmissionError(
            f"{field} must be an integer",
            f"INVALID_{field.upper()}",
        ) from exc
    if isinstance(value, float) and not value.is_integer():
        raise InvoiceSubmissionError(
            f"{field} must be an integer",
            f"INVALID_{field.upper()}",
        )
    if parsed <= 0:
        raise InvoiceSubmissionError(
            f"{field} must be a positive integer",
            f"INVALID_{field.upper()}",
        )
    return parsed


def _canonical_decimal(value, field: str, *, required: bool = False) -> str | None:
    if value in (None, ""):
        if required:
            raise InvoiceSubmissionError(
                f"{field} is required",
                f"{field.upper()}_REQUIRED",
            )
        return None
    if isinstance(value, bool):
        raise InvoiceSubmissionError(
            f"{field} must be a number",
            f"INVALID_{field.upper()}",
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise InvoiceSubmissionError(
            f"{field} must be a number",
            f"INVALID_{field.upper()}",
        ) from exc
    if not parsed.is_finite():
        raise InvoiceSubmissionError(
            f"{field} must be a finite number",
            f"INVALID_{field.upper()}",
        )
    if parsed == 0:
        return "0"
    return format(parsed.normalize(), "f")


def _optional_text(value) -> str | None:
    text = str(value or "").strip()
    return text or None


def _client_transaction_id(data: dict) -> str:
    value = data.get("client_transaction_id")
    if value in (None, ""):
        raise InvoiceSubmissionError(
            "client_transaction_id is required",
            "CLIENT_TRANSACTION_ID_REQUIRED",
        )
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise InvoiceSubmissionError(
            "client_transaction_id must be a valid UUID",
            "INVALID_CLIENT_TRANSACTION_ID",
        ) from exc


def _client_captured_at(data: dict) -> datetime:
    value = data.get("client_captured_at")
    if not isinstance(value, str) or not value.strip():
        raise InvoiceSubmissionError(
            "client_captured_at is required",
            "CLIENT_CAPTURED_AT_REQUIRED",
        )
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvoiceSubmissionError(
            "client_captured_at must be an ISO 8601 timestamp",
            "INVALID_CLIENT_CAPTURED_AT",
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvoiceSubmissionError(
            "client_captured_at must include a timezone offset",
            "INVALID_CLIENT_CAPTURED_AT",
        )
    return parsed.astimezone(timezone.utc)


def _canonical_items(data: dict) -> list[dict]:
    cart = data.get("items")
    if not isinstance(cart, list) or not cart:
        raise InvoiceSubmissionError("Cart is empty", "EMPTY_CART")

    quantities: dict[int, Decimal] = {}
    for entry in cart:
        if not isinstance(entry, dict):
            raise InvoiceSubmissionError("Invalid cart item", "INVALID_CART_ITEM")
        product_id = _required_integer(entry, "product_id")
        quantity_text = _canonical_decimal(
            entry.get("quantity"), "quantity", required=True
        )
        quantity = Decimal(quantity_text)
        if quantity <= 0:
            raise InvoiceSubmissionError(
                "Quantity must be greater than zero",
                "INVALID_QUANTITY",
            )
        quantities[product_id] = quantities.get(product_id, Decimal("0")) + quantity

    return [
        {
            "product_id": product_id,
            "quantity": _canonical_decimal(quantity, "quantity", required=True),
        }
        for product_id, quantity in sorted(quantities.items())
    ]


def check_invoice_details(data: dict) -> None:
    """Checks on the sale's content, apart from its identity.

    Kept out of normalize_invoice_submission so a sale that fails them can
    still be identified and handed to managers instead of staying stuck.
    """
    for field, label, code in (
        ("buyer_tin", "Buyer TIN", "BUYER_TIN_INVALID"),
        ("discount_beneficiary_tin", "Discount beneficiary TIN", "DISCOUNT_BENEFICIARY_TIN_INVALID"),
    ):
        try:
            normalize_tin(data.get(field), allow_branch=True, label=label)
        except TaxIdError as exc:
            raise InvoiceSubmissionError(str(exc), code) from exc


def normalize_invoice_submission(data: dict) -> dict:
    """Validate client identity fields and produce stable replay semantics."""
    if not isinstance(data, dict):
        raise InvoiceSubmissionError(
            "Request body must be a JSON object",
            "INVALID_REQUEST_BODY",
        )

    transaction_id = _client_transaction_id(data)
    captured_at = _client_captured_at(data)
    branch_id = _required_integer(data, "branch_id")
    terminal_id = _required_integer(data, "terminal_id")
    cashier_shift_id = _required_integer(data, "cashier_shift_id")
    items = _canonical_items(data)

    # The fingerprint keeps fields as sent, so a retry of an already queued
    # sale matches whatever formatting the device used.
    fingerprint_payload = {
        "branch_id": branch_id,
        "terminal_id": terminal_id,
        "cashier_shift_id": cashier_shift_id,
        "client_captured_at": captured_at.isoformat(timespec="microseconds"),
        "items": items,
        "invoice_type": _optional_text(data.get("invoice_type")) or "cash",
        "payment_mode": _optional_text(data.get("payment_mode")) or "cash",
        "cash_tendered": _canonical_decimal(data.get("cash_tendered"), "cash_tendered"),
        "buyer_name": _optional_text(data.get("buyer_name")),
        "buyer_address": _optional_text(data.get("buyer_address")),
        "buyer_tin": _optional_text(data.get("buyer_tin")),
        "buyer_business_style": _optional_text(data.get("buyer_business_style")),
        "discount_type": _optional_text(data.get("discount_type")),
        "discount_id_no": _optional_text(data.get("discount_id_no")),
        "discount_beneficiary_name": _optional_text(
            data.get("discount_beneficiary_name")
        ),
        "discount_beneficiary_tin": _optional_text(
            data.get("discount_beneficiary_tin")
        ),
    }
    fingerprint = hashlib.sha256(
        canonical_json(fingerprint_payload).encode("utf-8")
    ).hexdigest()
    return {
        "client_transaction_id": transaction_id,
        "client_captured_at": captured_at,
        "request_fingerprint": fingerprint,
        "branch_id": branch_id,
        "terminal_id": terminal_id,
        "cashier_shift_id": cashier_shift_id,
        "items": items,
    }
