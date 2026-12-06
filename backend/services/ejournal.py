"""Rendering, saving and checking the daily e-journal text."""

import hashlib
import json

from models.db import db
from models.ejournal import EJournalEntry, SavedJournal
from models.product import Product
from services.business_time import to_business_datetime
from services.compliance import canonical_json

RULE = "====================================="


def _journal_number(snapshot: dict) -> str:
    """Invoice number as journalled: terminal code and full series number."""
    number = snapshot.get("display_invoice_number") or snapshot.get("invoice_number", "")
    code = snapshot.get("terminal_code") or (snapshot.get("seller") or {}).get("terminal_code")
    return f"{code} {number}" if code else number


def entry_lines(entries) -> list[str]:
    """The journal lines for these entries, in the order given."""
    lines = []
    for entry in entries:
        snapshot = json.loads(entry.snapshot_json)
        entry_time = to_business_datetime(entry.created_at).strftime("%Y-%m-%d %H:%M:%S")
        if entry.entry_type == "invoice":
            lines.append(f"[INVOICE] #{_journal_number(snapshot)} {entry_time}")
            seller = snapshot.get("seller") or {}
            lines.append(
                f"  Seller: {seller.get('registered_name', '')} | "
                f"TIN: {seller.get('tin', '')}-{seller.get('branch_code', '')} | "
                f"MIN: {seller.get('machine_identification_number', '')}"
            )
            if snapshot.get("buyer_name") or snapshot.get("buyer_tin"):
                lines.append(
                    f"  Buyer: {snapshot.get('buyer_name') or ''} | "
                    f"TIN: {snapshot.get('buyer_tin') or ''} | "
                    f"Address: {snapshot.get('buyer_address') or ''}"
                )
            for item in snapshot.get("items", []):
                product = Product.query.filter_by(
                    id=item.get("product_id"),
                    organization_id=entry.organization_id,
                ).first() if item.get("product_id") else None
                unit = product.unit if product else "unit"
                lines.append(
                    f"  {item.get('description', '')} - {float(item.get('quantity', 0)):.3f}{unit} x "
                    f"₱{float(item.get('unit_cost', 0)):,.2f} = ₱{float(item.get('line_total', 0)):,.2f} "
                    f"[{str(item.get('tax_line_classification', '')).replace('_', '-').upper()}]"
                )
            lines.append(f"  TOTAL: ₱{float(snapshot.get('total_amount', 0)):,.2f}")
            lines.append(
                f"  VATable: ₱{float(snapshot.get('vatable_sales', 0)):,.2f} | "
                f"VAT: ₱{float(snapshot.get('vat_amount', 0)):,.2f} | "
                f"VAT-Exempt: ₱{float(snapshot.get('vat_exempt_sales', 0)):,.2f} | "
                f"Zero-Rated: ₱{float(snapshot.get('zero_rated_sales', 0)):,.2f} | "
                f"SSPT: ₱{float(snapshot.get('sspt_sales', 0)):,.2f}"
            )
            lines.append(
                f"  Payment: CASH ₱{float(snapshot.get('cash_tendered', 0)):,.2f} | "
                f"Change: ₱{float(snapshot.get('change_amount', 0)):,.2f} | "
                f"Cashier: {snapshot.get('cashier_name') or ''}"
            )
            if snapshot.get("discount_amount", 0):
                lines.append(
                    f"  Discount: {snapshot.get('discount_type') or ''} | "
                    f"Beneficiary: {snapshot.get('discount_beneficiary_name') or ''} | "
                    f"ID: {snapshot.get('discount_id_no') or ''} | "
                    f"Amount: ₱{float(snapshot.get('discount_amount', 0)):,.2f}"
                )
        elif entry.entry_type == "void":
            slip = snapshot.get("void_document") or {}
            slip_label = (
                f" | Void slip {slip.get('terminal_code') or ''} {slip.get('display_void_number')}".replace("  ", " ")
                if slip else ""
            )
            lines.append(f"[VOID] #{_journal_number(snapshot)} {entry_time}{slip_label}")
            lines.append(f"  Reason: {snapshot.get('voided_reason') or snapshot.get('reason') or 'Not specified'}")
            lines.append(f"  Voided By: {snapshot.get('voided_by') or ''}")
        elif entry.entry_type == "return":
            lines.append(
                f"[RETURN] #{snapshot.get('terminal_code') or ''} "
                f"{snapshot.get('display_return_number', '')} {entry_time}".replace("# ", "#")
            )
            lines.append(
                f"  Invoice: {snapshot.get('invoice_register_label') or ''} | "
                f"Refund: ₱{float(snapshot.get('refund_amount', 0)):,.2f} | "
                f"Paid from: {snapshot.get('paid_from')} | By: {snapshot.get('processed_by') or ''}"
            )
            for line in snapshot.get("lines") or []:
                lines.append(
                    f"    {line.get('description')} x{line.get('quantity')}"
                    f"{'' if line.get('restocked') else ' (written off)'}"
                    f" ₱{float(line.get('refund_amount', 0)):,.2f}"
                )
            lines.append(f"  Reason: {snapshot.get('reason') or ''}")
        elif entry.entry_type == "x_reading":
            lines.append(f"[X-READING] {snapshot.get('terminal_code') or ''} {entry_time}".replace("  ", " "))
            lines.append(
                f"  Total Sales: ₱{float(snapshot.get('total_sales', 0)):,.2f} | "
                f"Cash: ₱{float(snapshot.get('cash_sales', 0)):,.2f} | "
                f"Transactions: {snapshot.get('transaction_count', 0)} | Voids: {snapshot.get('void_count', 0)}"
            )
        elif entry.entry_type == "z_reading":
            lines.append(
                f"[Z-READING] {snapshot.get('terminal_code') or ''} "
                f"#{snapshot.get('z_counter', '')} {entry_time}".replace("  ", " ")
            )
            lines.append(
                f"  Total Sales: ₱{float(snapshot.get('total_sales', 0)):,.2f} | "
                f"Cash: ₱{float(snapshot.get('cash_sales', 0)):,.2f} | "
                f"Accumulated: ₱{float(snapshot.get('accumulated_grand_total', 0)):,.2f} | "
                f"Reset Counter: {snapshot.get('reset_counter', 0)}"
            )
        else:
            lines.append(f"[{entry.entry_type.upper()}] {entry_time}")
        lines.append("-------------------------------------")
    return lines


def render_journal(header: list[str], entries) -> str:
    lines = ["=== E-JOURNAL ===", *header, RULE, *entry_lines(entries), RULE]
    return "\r\n".join(lines) + "\r\n"


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def entries_digest(entries) -> str:
    """Fingerprint of the journal rows themselves, independent of how they print."""
    rows = [
        [
            entry.id,
            entry.entry_type,
            entry.reference_id,
            entry.terminal_id,
            entry.entry_date.isoformat(),
            entry.created_at.isoformat() if entry.created_at else None,
            entry.snapshot_json,
        ]
        for entry in entries
    ]
    return sha256_text(canonical_json(rows))


def chain_digest(previous_chain, content_sha256) -> str:
    return sha256_text(f"{previous_chain or ''}:{content_sha256}")


def terminal_day_entries(organization_id, terminal_id, business_date):
    return EJournalEntry.query.filter_by(
        organization_id=organization_id,
        terminal_id=terminal_id,
        entry_date=business_date,
    ).order_by(EJournalEntry.created_at, EJournalEntry.id).all()


def journal_header(user, terminal, business_date, z_reading=None) -> list[str]:
    registration = terminal.active_registration() if terminal is not None else None
    machine = (
        (registration.machine_identifier if registration else None)
        or user.machine_identification_number or "Not provided"
    )
    tin = f"{user.tin}-{user.branch_code or '00000'}" if user.tin else "Not provided"
    header = [
        f"Business: {user.registered_name or user.business_name}",
        f"TIN: {tin}",
    ]
    if terminal is not None:
        header += [f"Terminal: {terminal.code} ({terminal.name})", f"MIN: {machine}"]
    header.append(f"Date: {business_date.isoformat()}")
    if z_reading is not None:
        header.append(f"Closed by Z-Reading #{z_reading.z_counter}")
    return header


def save_daily_journal(user, terminal, z_reading) -> SavedJournal:
    """Write the terminal's journal for the Z-Reading's date, once."""
    entries = terminal_day_entries(z_reading.organization_id, terminal.id, z_reading.business_date)
    content = render_journal(journal_header(user, terminal, z_reading.business_date, z_reading), entries)
    previous = SavedJournal.query.filter_by(terminal_id=terminal.id).order_by(
        SavedJournal.business_date.desc(), SavedJournal.id.desc()
    ).first()
    content_sha = sha256_text(content)
    saved = SavedJournal(
        organization_id=z_reading.organization_id,
        branch_id=terminal.branch_id,
        terminal_id=terminal.id,
        business_date=z_reading.business_date,
        z_reading_id=z_reading.id,
        content=content,
        content_sha256=content_sha,
        entries_sha256=entries_digest(entries),
        entry_count=len(entries),
        previous_chain_sha256=previous.chain_sha256 if previous else None,
        chain_sha256=chain_digest(previous.chain_sha256 if previous else None, content_sha),
    )
    db.session.add(saved)
    db.session.flush()
    return saved


def saved_journal_to_dict(saved: SavedJournal, terminal=None) -> dict:
    return {
        "id": saved.id,
        "branch_id": saved.branch_id,
        "terminal_id": saved.terminal_id,
        "terminal_code": terminal.code if terminal else None,
        "terminal_name": terminal.name if terminal else None,
        "business_date": saved.business_date.isoformat(),
        "z_reading_id": saved.z_reading_id,
        "entry_count": saved.entry_count,
        "content_sha256": saved.content_sha256,
        "chain_sha256": saved.chain_sha256,
        "created_at": saved.created_at.isoformat() + "Z" if saved.created_at else None,
    }


def verify_saved_journals(organization_id) -> dict:
    """Re-check every saved journal: file, source entries and the chain."""
    problems = []
    checked = 0
    journals = SavedJournal.query.filter_by(organization_id=organization_id).order_by(
        SavedJournal.terminal_id, SavedJournal.business_date, SavedJournal.id
    ).all()
    previous_by_terminal = {}
    for saved in journals:
        checked += 1
        label = {"id": saved.id, "terminal_id": saved.terminal_id,
                 "business_date": saved.business_date.isoformat()}
        if sha256_text(saved.content) != saved.content_sha256:
            problems.append({**label, "problem": "The saved file was changed after closing"})
        entries = terminal_day_entries(organization_id, saved.terminal_id, saved.business_date)
        if entries_digest(entries) != saved.entries_sha256:
            problems.append({
                **label,
                "problem": "Journal entries for this day were changed, added or removed after closing",
            })
        expected_previous = previous_by_terminal.get(saved.terminal_id)
        if saved.previous_chain_sha256 != expected_previous or saved.chain_sha256 != chain_digest(
            saved.previous_chain_sha256, saved.content_sha256
        ):
            problems.append({**label, "problem": "The chain to the previous day is broken"})
        previous_by_terminal[saved.terminal_id] = saved.chain_sha256
    return {"valid": not problems, "checked_journals": checked, "problems": problems}
