"""Philippine TIN and branch-code formats.

A TIN is 9 digits. On an invoice the seller's TIN is followed by its own
5-digit branch code, kept in a separate field, so the seller and supplier
TIN fields take the 9 digits only. A buyer's or beneficiary's TIN may come
with its branch code attached (3 digits on older cards, 5 on newer ones).
"""

import re

_SEPARATORS = re.compile(r"[\s\-.]")


class TaxIdError(ValueError):
    pass


def _digits(value) -> str:
    return _SEPARATORS.sub("", str(value or ""))


def normalize_tin(value, *, allow_branch: bool = False, label: str = "TIN") -> str | None:
    """Return the TIN as 000-000-000 (plus -branch when allowed), or None if blank."""
    digits = _digits(value)
    if not digits:
        return None
    lengths = (9, 12, 14) if allow_branch else (9,)
    if not digits.isdigit() or len(digits) not in lengths:
        if allow_branch:
            raise TaxIdError(f"{label} must be 9 digits, optionally followed by a 3- or 5-digit branch code")
        raise TaxIdError(
            f"{label} must be the 9-digit TIN; enter the branch code in its own field"
        )
    formatted = f"{digits[:3]}-{digits[3:6]}-{digits[6:9]}"
    return f"{formatted}-{digits[9:]}" if len(digits) > 9 else formatted


def normalize_branch_code(value, *, label: str = "Branch code") -> str | None:
    digits = _digits(value)
    if not digits:
        return None
    if not digits.isdigit() or len(digits) != 5:
        raise TaxIdError(f"{label} must contain exactly 5 digits")
    return digits
