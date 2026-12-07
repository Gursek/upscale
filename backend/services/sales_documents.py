"""Void slips and return slips: numbering, refund maths, reading totals."""

from decimal import ROUND_HALF_UP, Decimal

from models.db import db
from models.invoice import Invoice
from models.sales_document import ReturnDocument, ReturnLine, VoidDocument
from models.terminal import Terminal
from services.compliance import canonical_json, seller_snapshot

CENT = Decimal("0.01")
QTY = Decimal("0.001")
TAX_FIELDS = (
    "vatable_sales", "vat_amount", "vat_exempt_sales", "zero_rated_sales",
    "sspt_sales", "percentage_tax_amount",
)
# Which line classification each invoice tax field belongs to.
FIELD_CLASS = {
    "vatable_sales": "vatable",
    "vat_amount": "vatable",
    "vat_exempt_sales": "vat_exempt",
    "zero_rated_sales": "zero_rated",
    "sspt_sales": "sspt",
    "percentage_tax_amount": "sspt",
}
NOT_FOR_INPUT_TAX = "THIS DOCUMENT IS NOT VALID FOR CLAIM OF INPUT TAX."


class ReturnError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def _locked_terminal(terminal_id):
    return Terminal.query.filter_by(id=terminal_id).with_for_update().one()


# --- Voids -----------------------------------------------------------------

def issue_void_document(invoice: Invoice, user, membership, reason, actor_label):
    """Number a void slip in the invoice terminal's void series.

    Invoices from before terminals existed have no series to number from, so
    they are voided without a slip, as before.
    """
    if invoice.terminal_id is None:
        return None
    terminal = _locked_terminal(invoice.terminal_id)
    reset_counter, number = terminal.next_void_number()
    document = VoidDocument(
        organization_id=invoice.organization_id,
        branch_id=invoice.branch_id,
        terminal_id=terminal.id,
        invoice_id=invoice.id,
        created_by_membership_id=membership.id if membership else None,
        document_number=number,
        reset_counter=reset_counter,
        reason=reason,
        amount=money(invoice.total_amount),
        voided_by=actor_label,
        seller_snapshot_json=canonical_json(seller_snapshot(user, terminal)),
    )
    db.session.add(document)
    db.session.flush()
    return document


def void_document_to_dict(document: VoidDocument) -> dict:
    seller = document.seller
    return {
        "id": document.id,
        "invoice_id": document.invoice_id,
        "terminal_id": document.terminal_id,
        "terminal_code": seller.get("terminal_code"),
        "void_number": document.document_number,
        "reset_counter": document.reset_counter,
        "display_void_number": document.display_number,
        "amount": float(document.amount),
        "reason": document.reason,
        "voided_by": document.voided_by,
        "created_at": document.created_at.isoformat() + "Z" if document.created_at else None,
        "seller": seller,
        "disclaimer": NOT_FOR_INPUT_TAX,
    }


# --- Returns ---------------------------------------------------------------

def returned_quantities(invoice_id) -> dict:
    """Quantity already returned per invoice item."""
    rows = db.session.query(
        ReturnLine.invoice_item_id, db.func.sum(ReturnLine.quantity)
    ).join(ReturnDocument, ReturnDocument.id == ReturnLine.return_document_id).filter(
        ReturnDocument.invoice_id == invoice_id
    ).group_by(ReturnLine.invoice_item_id).all()
    return {item_id: Decimal(str(qty)) for item_id, qty in rows}


def _previous_returns(invoice_id):
    return ReturnDocument.query.filter_by(invoice_id=invoice_id).all()


def _refunded_per_item(invoice_id) -> dict:
    """Amount already refunded per invoice item."""
    rows = db.session.query(
        ReturnLine.invoice_item_id, db.func.sum(ReturnLine.refund_amount)
    ).join(ReturnDocument, ReturnDocument.id == ReturnLine.return_document_id).filter(
        ReturnDocument.invoice_id == invoice_id
    ).group_by(ReturnLine.invoice_item_id).all()
    return {item_id: money(total) for item_id, total in rows}


def compute_return(invoice: Invoice, requested_lines) -> dict:
    """Validate the requested lines and work out the refund.

    Each line's refund is what the customer paid for it: its gross less the
    statutory discount recorded on that line at sale time. Invoices issued
    before per-line discounts were recorded scale every line by total paid /
    subtotal instead. A return that takes back the last of a line refunds
    exactly what is left of it. Tax lines are
    reversed in proportion to the returned gross of their classification.
    The return that takes back the last of the sale refunds exactly what is
    left, so rounding never leaves a cent over or short.
    """
    if not isinstance(requested_lines, list) or not requested_lines:
        raise ReturnError("Choose at least one item to return")
    items = {item.id: item for item in invoice.items}
    already = returned_quantities(invoice.id)

    wanted = {}
    restock = {}
    for raw in requested_lines:
        try:
            item_id = int(raw["invoice_item_id"])
            quantity = Decimal(str(raw["quantity"])).quantize(QTY)
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise ReturnError("Each line needs invoice_item_id and quantity") from exc
        if item_id not in items:
            raise ReturnError("That item is not on this invoice", 404)
        if quantity <= 0:
            raise ReturnError("Return quantities must be greater than zero")
        wanted[item_id] = wanted.get(item_id, Decimal("0")) + quantity
        restock[item_id] = bool(raw.get("restock", True))

    for item_id, quantity in wanted.items():
        item = items[item_id]
        left = Decimal(str(item.quantity)) - already.get(item_id, Decimal("0"))
        if quantity > left:
            raise ReturnError(
                f"Only {left.normalize():f} of {item.description} can still be returned"
            )

    subtotal = money(invoice.subtotal)
    total_paid = money(invoice.total_amount)
    ratio = (total_paid / subtotal) if subtotal > 0 else Decimal("0")
    per_line = all(item.discount_deduction is not None for item in invoice.items)
    refunded_before = _refunded_per_item(invoice.id) if per_line else {}

    lines = []
    for item_id, quantity in wanted.items():
        item = items[item_id]
        item_qty = Decimal(str(item.quantity))
        gross = money(Decimal(str(item.line_total)) * quantity / item_qty)
        if per_line:
            net = money(item.line_total) - money(item.discount_deduction)
            if already.get(item_id, Decimal("0")) + quantity == item_qty:
                refund = net - refunded_before.get(item_id, Decimal("0.00"))
            else:
                refund = money(net * quantity / item_qty)
        else:
            refund = money(gross * ratio)
        lines.append({
            "item": item,
            "quantity": quantity,
            "gross": gross,
            "refund": refund,
            "restock": restock[item_id],
        })

    fully_returned = all(
        Decimal(str(item.quantity))
        == already.get(item.id, Decimal("0")) + wanted.get(item.id, Decimal("0"))
        for item in invoice.items
    )
    previous = _previous_returns(invoice.id)

    gross_total = sum((line["gross"] for line in lines), Decimal("0.00"))
    refund_total = sum((line["refund"] for line in lines), Decimal("0.00"))

    class_gross = {}
    for item in invoice.items:
        cls = item.tax_line_classification
        class_gross[cls] = class_gross.get(cls, Decimal("0")) + money(item.line_total)
    returned_class_gross = {}
    for line in lines:
        cls = line["item"].tax_line_classification
        returned_class_gross[cls] = returned_class_gross.get(cls, Decimal("0")) + line["gross"]

    taxes = {}
    for field in TAX_FIELDS:
        base = money(getattr(invoice, field))
        cls = FIELD_CLASS[field]
        share = (
            returned_class_gross.get(cls, Decimal("0")) / class_gross[cls]
            if class_gross.get(cls) else Decimal("0")
        )
        taxes[field] = money(base * share)

    if fully_returned:
        # Settle the remainder exactly.
        refund_total = total_paid - sum(
            (money(doc.refund_amount) for doc in previous), Decimal("0.00")
        )
        lines[-1]["refund"] = refund_total - sum(
            (line["refund"] for line in lines[:-1]), Decimal("0.00")
        )
        for field in TAX_FIELDS:
            taxes[field] = money(getattr(invoice, field)) - sum(
                (money(getattr(doc, field)) for doc in previous), Decimal("0.00")
            )

    return {
        "lines": lines,
        "gross_amount": gross_total,
        "refund_amount": refund_total,
        "discount_amount": gross_total - refund_total,
        "taxes": taxes,
        "fully_returned": fully_returned,
    }


def issue_return_document(
    *, invoice, terminal, shift, membership, user, actor_label, reason,
    computed, paid_from, payment_method,
):
    terminal = _locked_terminal(terminal.id)
    reset_counter, number = terminal.next_return_number()
    document = ReturnDocument(
        organization_id=invoice.organization_id,
        branch_id=invoice.branch_id,
        terminal_id=terminal.id,
        invoice_id=invoice.id,
        cashier_shift_id=shift.id if shift else None,
        created_by_membership_id=membership.id if membership else None,
        document_number=number,
        reset_counter=reset_counter,
        reason=reason,
        processed_by=actor_label,
        refund_amount=computed["refund_amount"],
        gross_amount=computed["gross_amount"],
        discount_amount=computed["discount_amount"],
        paid_from=paid_from,
        payment_method="cash" if paid_from == "drawer" else payment_method,
        seller_snapshot_json=canonical_json(seller_snapshot(user, terminal)),
        **computed["taxes"],
    )
    db.session.add(document)
    db.session.flush()
    for line in computed["lines"]:
        item = line["item"]
        db.session.add(ReturnLine(
            return_document_id=document.id,
            invoice_item_id=item.id,
            product_id=item.product_id,
            description=item.description,
            quantity=line["quantity"],
            unit_cost=item.unit_cost,
            gross_amount=line["gross"],
            refund_amount=line["refund"],
            tax_line_classification=item.tax_line_classification,
            restocked=line["restock"],
        ))
    db.session.flush()
    return document


def return_document_to_dict(document: ReturnDocument) -> dict:
    seller = document.seller
    invoice = document.invoice
    return {
        "id": document.id,
        "branch_id": document.branch_id,
        "terminal_id": document.terminal_id,
        "terminal_code": seller.get("terminal_code"),
        "invoice_id": document.invoice_id,
        "invoice_display_number": invoice.display_number if invoice else None,
        "invoice_register_label": invoice.register_label if invoice else None,
        "cashier_shift_id": document.cashier_shift_id,
        "return_number": document.document_number,
        "reset_counter": document.reset_counter,
        "display_return_number": document.display_number,
        "reason": document.reason,
        "processed_by": document.processed_by,
        "refund_amount": float(document.refund_amount),
        "gross_amount": float(document.gross_amount),
        "discount_amount": float(document.discount_amount),
        **{field: float(getattr(document, field)) for field in TAX_FIELDS},
        "paid_from": document.paid_from,
        "payment_method": document.payment_method,
        "created_at": document.created_at.isoformat() + "Z" if document.created_at else None,
        "lines": [
            {
                "id": line.id,
                "invoice_item_id": line.invoice_item_id,
                "product_id": line.product_id,
                "description": line.description,
                "quantity": float(line.quantity),
                "unit_cost": float(line.unit_cost),
                "gross_amount": float(line.gross_amount),
                "refund_amount": float(line.refund_amount),
                "restocked": line.restocked,
            }
            for line in document.lines
        ],
        "seller": seller,
        "disclaimer": NOT_FOR_INPUT_TAX,
    }


# --- Reading totals ----------------------------------------------------------

def _number_range(documents):
    ordered = sorted(documents, key=lambda d: (d.reset_counter or 0, d.document_number))
    if not ordered:
        return None, None
    return ordered[0].display_number, ordered[-1].display_number


def document_totals(terminal_id, start_dt, end_dt) -> dict:
    """Void and return slips a terminal issued between the day bounds."""
    voids = VoidDocument.query.filter(
        VoidDocument.terminal_id == terminal_id,
        VoidDocument.created_at >= start_dt,
        VoidDocument.created_at <= end_dt,
    ).all()
    returns = ReturnDocument.query.filter(
        ReturnDocument.terminal_id == terminal_id,
        ReturnDocument.created_at >= start_dt,
        ReturnDocument.created_at <= end_dt,
    ).all()
    void_start, void_end = _number_range(voids)
    return_start, return_end = _number_range(returns)
    return {
        "void_amount": sum((money(v.amount) for v in voids), Decimal("0.00")),
        "starting_void_no": void_start,
        "ending_void_no": void_end,
        "return_count": len(returns),
        "return_amount": sum((money(r.refund_amount) for r in returns), Decimal("0.00")),
        "starting_return_no": return_start,
        "ending_return_no": return_end,
    }
