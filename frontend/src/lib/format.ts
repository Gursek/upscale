// Shared display formats, so amounts, times and invoice numbers read the
// same on every screen.

const PESO = new Intl.NumberFormat("en-PH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** ₱1,234.50 — always two decimals with thousands separators. */
export function peso(value: number | string | null | undefined) {
	const amount = Number(value ?? 0);
	return `${amount < 0 ? "-" : ""}₱${PESO.format(Math.abs(Number.isFinite(amount) ? amount : 0))}`;
}

const DATE_TIME = new Intl.DateTimeFormat("en-PH", {
	timeZone: "Asia/Manila",
	month: "short",
	day: "numeric",
	year: "numeric",
	hour: "numeric",
	minute: "2-digit",
});

const DATE = new Intl.DateTimeFormat("en-PH", {
	timeZone: "Asia/Manila",
	month: "short",
	day: "numeric",
	year: "numeric",
});

/** Dec 8, 2026, 10:01 AM in Philippine time; "—" when missing. */
export function dateTime(value: string | number | Date | null | undefined) {
	if (value === null || value === undefined || value === "") return "—";
	const date = value instanceof Date ? value : new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : DATE_TIME.format(date);
}

/** Dec 8, 2026 in Philippine time; "—" when missing. */
export function dateOnly(value: string | number | Date | null | undefined) {
	if (value === null || value === undefined || value === "") return "—";
	const date = value instanceof Date ? value : new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : DATE.format(date);
}

/** The number printed on the invoice (reset counter and serial, e.g. 00-000004). */
export function invoiceNumber(invoice: { display_invoice_number?: string | null; invoice_number?: string | number | null }) {
	return invoice.display_invoice_number ?? String(invoice.invoice_number ?? "");
}
