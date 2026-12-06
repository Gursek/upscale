from decimal import Decimal, ROUND_HALF_UP


CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def normalize_discount_type(discount_type: str | None) -> str | None:
    if not discount_type:
        return None

    normalized = str(discount_type).strip().lower().replace("-", "_")
    aliases = {
        "sc": "senior_citizen",
        "senior": "senior_citizen",
        "senior_citizen": "senior_citizen",
        "pwd": "pwd",
        "naac": "naac",
        "national_athletes": "naac",
        "national_athlete": "naac",
        "solo_parent": "solo_parent",
    }
    return aliases.get(normalized)


# Fixed rates by law: RA 9994 (senior citizens), RA 10754 (PWD),
# RA 10699 (national athletes and coaches), RA 11861 (solo parents).
STATUTORY_DISCOUNT_RATES = {
    "senior_citizen": Decimal("0.20"),
    "pwd": Decimal("0.20"),
    "naac": Decimal("0.20"),
    "solo_parent": Decimal("0.10"),
}
STATUTORY_DISCOUNT_SHORT_NAMES = {
    "senior_citizen": "SC",
    "pwd": "PWD",
    "naac": "NAAC",
    "solo_parent": "Solo Parent",
}


def statutory_discount_label(discount_type) -> str | None:
    """e.g. "SC 20%", for receipts and screens."""
    normalized = normalize_discount_type(discount_type)
    if not normalized:
        return None
    percent = int(STATUTORY_DISCOUNT_RATES[normalized] * 100)
    return f"{STATUTORY_DISCOUNT_SHORT_NAMES[normalized]} {percent}%"


def compute_statutory_discount(discount_type, subtotal, vatable_sales, vat_amount) -> dict:
    """
    Computes statutory discounts server-side using Decimal math.

    SC/PWD: 20% of VAT-exclusive amount plus VAT deduction.
    NAAC: 20% discount, no VAT deduction.
    SOLO_PARENT: 10% discount, no VAT deduction.
    """
    normalized = normalize_discount_type(discount_type)
    subtotal = _money(subtotal)
    vat_amount = _money(vat_amount)
    vatable_sales = _money(vatable_sales)

    if not normalized:
        return {
            "discount_type": None,
            "discount_amount": Decimal("0.00"),
            "vat_deduction": Decimal("0.00"),
            "total_deduction": Decimal("0.00"),
            "discountable_base": Decimal("0.00"),
        }

    if normalized in {"senior_citizen", "pwd"}:
        discountable_base = max(subtotal - vat_amount, Decimal("0.00"))
        discount_amount = _money(discountable_base * STATUTORY_DISCOUNT_RATES[normalized])
        vat_deduction = vat_amount
    elif normalized == "naac":
        discountable_base = subtotal
        discount_amount = _money(discountable_base * STATUTORY_DISCOUNT_RATES[normalized])
        vat_deduction = Decimal("0.00")
    elif normalized == "solo_parent":
        discountable_base = subtotal
        discount_amount = _money(discountable_base * STATUTORY_DISCOUNT_RATES[normalized])
        vat_deduction = Decimal("0.00")
    else:
        raise ValueError("Invalid statutory discount type")

    total_deduction = _money(discount_amount + vat_deduction)
    return {
        "discount_type": normalized,
        "discount_amount": discount_amount,
        "vat_deduction": vat_deduction,
        "total_deduction": total_deduction,
        "discountable_base": discountable_base,
    }
