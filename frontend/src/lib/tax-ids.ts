// Mirrors backend/services/tax_ids.py so a bad TIN is caught at the till,
// before the sale is sent or queued offline, rather than refused later.

/** An error message for an invalid TIN, or null when it is blank or valid. */
export function tinError(value: string, label = "TIN", allowBranch = false): string | null {
	const digits = value.replace(/[\s.-]/g, "");
	if (!digits) return null;
	const lengths = allowBranch ? [9, 12, 14] : [9];
	if (/^\d+$/.test(digits) && lengths.includes(digits.length)) return null;
	return allowBranch
		? `${label} must be 9 digits, optionally followed by a 3- or 5-digit branch code`
		: `${label} must be the 9-digit TIN; enter the branch code in its own field`;
}
