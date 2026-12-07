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


VAT_DIVISOR = Decimal("1.12")


def _line_vat(line) -> Decimal:
    if line["tax_line_classification"] != "vatable":
        return Decimal("0")
    amount = Decimal(str(line["line_total"]))
    return amount - amount / VAT_DIVISOR


def compute_line_discounts(discount_type, lines) -> dict:
    """The statutory discount on the eligible lines only.

    lines: [{"line_total", "tax_line_classification", "eligible"}, ...]. The
    invoice-level amounts are computed exactly as for a whole invoice, but over
    the eligible lines; when every line is eligible the result is unchanged.
    The total deduction (discount plus any VAT deduction) is then shared out:
    each eligible line gets its own share, rounded to the cent, with any
    rounding remainder on the largest line so the shares add up exactly.
    "line_deductions" lists one amount per input line (0 for ineligible ones).
    """
    eligible = [line.get("eligible", True) for line in lines]
    eligible_subtotal = sum(
        (Decimal(str(line["line_total"])) for line, ok in zip(lines, eligible) if ok),
        Decimal("0"),
    )
    eligible_vat = sum((_line_vat(line) for line, ok in zip(lines, eligible) if ok), Decimal("0"))
    discount = compute_statutory_discount(
        discount_type, eligible_subtotal, eligible_subtotal - eligible_vat, eligible_vat
    )
    discount["discount_base"] = _money(eligible_subtotal) if discount["discount_type"] else Decimal("0.00")
    if not discount["discount_type"]:
        discount["line_deductions"] = [Decimal("0.00")] * len(lines)
        return discount
    if eligible_subtotal <= 0:
        raise NoEligibleItemsError("None of the items in this sale qualify for the statutory discount")

    rate = STATUTORY_DISCOUNT_RATES[discount["discount_type"]]
    vat_exempt = discount["discount_type"] in {"senior_citizen", "pwd"}
    shares = []
    for line, ok in zip(lines, eligible):
        if not ok:
            shares.append(Decimal("0.00"))
            continue
        amount = Decimal(str(line["line_total"]))
        vat = _line_vat(line) if vat_exempt else Decimal("0")
        shares.append(_money((amount - vat) * rate + vat))
    remainder = discount["total_deduction"] - sum(shares, Decimal("0.00"))
    if remainder:
        largest = max(
            (index for index, ok in enumerate(eligible) if ok),
            key=lambda index: Decimal(str(lines[index]["line_total"])),
        )
        shares[largest] += remainder
    discount["line_deductions"] = shares
    return discount


class NoEligibleItemsError(ValueError):
    pass
