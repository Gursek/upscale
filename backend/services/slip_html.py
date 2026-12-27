"""Printable 76 mm void and return slips."""

from html import escape

from services.business_time import to_business_iso
from services.sales_documents import NOT_FOR_INPUT_TAX

_STYLE = """
body{font:12px Arial,sans-serif;width:76mm;margin:0 auto;color:#111} h1,p{margin:2px 0}
header,footer{text-align:center} table{width:100%;border-collapse:collapse;margin:8px 0}
th,td{padding:3px 1px;border-bottom:1px dashed #777;text-align:right}
th:first-child,td:first-child{text-align:left}
.totals div{display:flex;justify-content:space-between} .grand{font-size:16px;font-weight:700}
.disclaimer{font-weight:700;text-align:center;border:1px solid #111;padding:4px;margin:8px 0}
"""


def seller_tin(seller: dict) -> str:
    """The TIN with its branch code (123-456-789-00000), or blank while the
    business hasn't entered a TIN, rather than a stray "-00000"."""
    tin = (seller.get("tin") or "").strip()
    if not tin:
        return ""
    return f"{tin}-{seller.get('branch_code') or '00000'}"


def _seller_header(seller: dict) -> str:
    vat_label = "VAT REG TIN" if seller.get("vat_status") == "vat" else "NON-VAT REG TIN"
    terminal = (
        f"<p>Terminal: {escape(seller['terminal_code'])}</p>" if seller.get("terminal_code") else ""
    )
    return (
        f"<h1>{escape(seller.get('registered_name') or '')}</h1>"
        f"<p>{escape(seller.get('business_name') or '')}</p>"
        f"<p>{escape(seller.get('business_address') or '')}</p>"
        f"<p>{vat_label}: {escape(seller_tin(seller))}</p>"
        f"<p>MIN: {escape(seller.get('machine_identification_number') or '')}</p>"
        f"{terminal}"
    )


def _page(title: str, body: str) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><title>{escape(title)}</title>'
        f"<style>{_STYLE}</style></head><body>{body}"
        f'<p class="disclaimer">{NOT_FOR_INPUT_TAX}</p>'
        "<footer><button onclick=\"window.print()\">Print</button></footer></body></html>"
    )


def void_slip_html(document, invoice) -> str:
    body = (
        f"<header>{_seller_header(document.seller)}"
        f"<h1>VOID SLIP</h1><p>No. {escape(document.display_number)}</p>"
        f"<p>{escape(to_business_iso(document.created_at) or '')}</p></header>"
        f"<section><p>Voided invoice: {escape(invoice.register_label)}</p>"
        f"<p>Invoice date: {escape(to_business_iso(invoice.date_time) or '')}</p>"
        f"<p>Reason: {escape(document.reason)}</p>"
        f"<p>Voided by: {escape(document.voided_by or '')}</p></section>"
        f'<div class="totals"><div class="grand"><span>Amount voided</span>'
        f"<span>PHP {float(document.amount):,.2f}</span></div></div>"
    )
    return _page(f"Void slip {document.display_number}", body)


def return_slip_html(document, invoice) -> str:
    rows = "".join(
        "<tr>"
        f"<td>{escape(line.description)}{'' if line.restocked else ' (written off)'}</td>"
        f"<td>{float(line.quantity):.3f}</td>"
        f"<td>{float(line.refund_amount):,.2f}</td>"
        "</tr>"
        for line in document.lines
    )
    source = (
        "Cash drawer" if document.paid_from == "drawer"
        else f"Separate fund ({escape(document.payment_method)})"
    )
    discount = (
        f"<div><span>Less discount share</span><span>{float(document.discount_amount):,.2f}</span></div>"
        if float(document.discount_amount) else ""
    )
    body = (
        f"<header>{_seller_header(document.seller)}"
        f"<h1>RETURN SLIP</h1><p>No. {escape(document.display_number)}</p>"
        f"<p>{escape(to_business_iso(document.created_at) or '')}</p></header>"
        f"<section><p>Original invoice: {escape(invoice.register_label)}</p>"
        f"<p>Invoice date: {escape(to_business_iso(invoice.date_time) or '')}</p>"
        f"<p>Reason: {escape(document.reason)}</p>"
        f"<p>Processed by: {escape(document.processed_by or '')}</p></section>"
        "<table><thead><tr><th>Item</th><th>Qty</th><th>Refund</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f'<div class="totals"><div><span>Returned value</span>'
        f"<span>{float(document.gross_amount):,.2f}</span></div>{discount}"
        f'<div class="grand"><span>Refund</span><span>PHP {float(document.refund_amount):,.2f}</span></div>'
        f"<div><span>Paid from</span><span>{source}</span></div></div>"
    )
    return _page(f"Return slip {document.display_number}", body)
