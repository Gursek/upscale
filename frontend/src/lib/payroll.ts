import { apiJson } from "$lib/api";

export type Employee = {
    id: number;
    branch_id: number;
    membership_id: number | null;
    full_name: string;
    position: string | null;
    daily_rate: number;
    hours_per_day: number;
    start_date: string | null;
    tin: string | null;
    sss_number: string | null;
    philhealth_number: string | null;
    pagibig_number: string | null;
    excluded_components: number[];
    status: "active" | "inactive";
    outstanding_advance: number;
};

export type Bracket = { over: number; fixed: number; rate: number };

export type Column = {
    id: number;
    name: string;
    kind: "earning" | "deduction";
    method: "fixed" | "percent" | "bracket" | "manual";
    base: "basic" | "gross" | "taxable";
    basis_period: "run" | "monthly";
    schedule: "every_run" | "first_cutoff" | "second_cutoff";
    rate: number | null;
    amount: number | null;
    min_base: number | null;
    max_base: number | null;
    round_base_to: number | null;
    brackets: Bracket[];
    pre_tax: boolean;
    sort_order: number;
    is_active: boolean;
};

export type ColumnTemplate = Partial<Column> & { key: string; name: string; note: string };

export type Advance = {
    id: number;
    employee_id: number;
    employee_name: string | null;
    advance_date: string;
    amount: number;
    notes: string | null;
    paid_from: "drawer" | "separate";
    payment_method: string;
    cashier_shift_id: number | null;
    recorded_by: string | null;
    status: "active" | "voided";
    voided_by: string | null;
    void_reason: string | null;
};

export type LineColumn = {
    id: number;
    name: string;
    kind: "earning" | "deduction";
    amount: number;
    overridden: boolean;
    pre_tax: boolean;
    manual: boolean;
};

export type PayLine = {
    id: number;
    employee_id: number;
    employee_name: string;
    position: string | null;
    daily_rate: number;
    hours_per_day: number;
    days_worked: number;
    overtime_hours: number;
    other_earnings: number;
    other_earnings_note: string | null;
    other_deductions: number;
    other_deductions_note: string | null;
    advance_deduction: number;
    advance_overridden: boolean;
    overrides: Record<string, string>;
    basic_pay: number;
    overtime_pay: number;
    gross_pay: number;
    taxable_income: number;
    total_deductions: number;
    net_pay: number;
    components: LineColumn[];
    paid_at: string | null;
    paid_by: string | null;
    paid_from: "drawer" | "separate" | null;
    payment_method: string | null;
    cashier_shift_id: number | null;
};

export type PayRun = {
    id: number;
    branch_id: number;
    period_start: string;
    period_end: string;
    cutoff: 1 | 2;
    pay_date: string | null;
    overtime_rate: number;
    notes: string | null;
    status: "draft" | "finalized" | "voided";
    total_gross: number;
    total_deductions: number;
    total_net: number;
    employee_count: number;
    paid_count: number;
    created_by: string | null;
    finalized_at: string | null;
    finalized_by: string | null;
    voided_by: string | null;
    void_reason: string | null;
    lines?: PayLine[];
    columns?: Column[];
};

export type OpenShift = { id: number; branch_id: number; terminal_id: number; status: string };
export type Terminal = { id: number; name: string; code: string };

export const METHOD_LABELS: Record<string, string> = {
    cash: "Cash",
    gcash: "GCash",
    bank_transfer: "Bank transfer",
    check: "Check",
    other: "Other",
};

export const COLUMN_METHOD_LABELS: Record<Column["method"], string> = {
    fixed: "Fixed amount",
    percent: "Percent of a base",
    bracket: "Bracket table",
    manual: "Typed in per payslip",
};

export const BASE_LABELS: Record<Column["base"], string> = {
    basic: "Basic pay",
    gross: "Gross pay",
    taxable: "Taxable income",
};

export const SCHEDULE_LABELS: Record<Column["schedule"], string> = {
    every_run: "Every cutoff",
    first_cutoff: "1st cutoff only (1–15)",
    second_cutoff: "2nd cutoff only (16–end)",
};

export const selectClass =
    "h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

export function peso(value: number | null | undefined) {
    return `₱${Number(value ?? 0).toLocaleString("en-PH", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    })}`;
}

export function shortDate(value: string | null) {
    if (!value) return "—";
    return new Date(`${value}T00:00:00`).toLocaleDateString([], {
        month: "short",
        day: "numeric",
        year: "numeric",
    });
}

export function periodLabel(run: Pick<PayRun, "period_start" | "period_end">) {
    const start = new Date(`${run.period_start}T00:00:00`);
    const end = new Date(`${run.period_end}T00:00:00`);
    const month = start.toLocaleDateString([], { month: "long", year: "numeric" });
    return `${month} · ${start.getDate()}–${end.getDate()}`;
}

/** Plain-language summary of how a column is computed. */
export function describeColumn(c: Pick<Column, "method" | "amount" | "rate" | "base" | "basis_period" | "schedule" | "min_base" | "max_base" | "round_base_to" | "brackets">) {
    const parts: string[] = [];
    if (c.method === "fixed") parts.push(`${peso(c.amount)} per cutoff`);
    if (c.method === "manual") parts.push("typed in on each payslip");
    if (c.method === "percent") parts.push(`${c.rate ?? 0}% of ${BASE_LABELS[c.base].toLowerCase()}`);
    if (c.method === "bracket") parts.push(`${c.brackets.length}-row table on ${BASE_LABELS[c.base].toLowerCase()}`);
    if (c.method === "percent" || c.method === "bracket") {
        if (c.basis_period === "monthly") parts.push("worked out per month");
        if (c.round_base_to) parts.push(`base rounded to ${peso(c.round_base_to)}`);
        if (c.min_base != null) parts.push(`min base ${peso(c.min_base)}`);
        if (c.max_base != null) parts.push(`max base ${peso(c.max_base)}`);
    }
    if (c.schedule !== "every_run") parts.push(SCHEDULE_LABELS[c.schedule].toLowerCase());
    return parts.join(" · ");
}

export async function loadOpenShifts(): Promise<{ shifts: OpenShift[]; terminals: Terminal[] }> {
    try {
        const [terminals, shifts] = await Promise.all([
            apiJson<Terminal[]>("/terminals/?status=active"),
            apiJson<OpenShift[]>("/cashier-shifts/"),
        ]);
        return { terminals, shifts: shifts.filter((s) => s.status === "open") };
    } catch {
        return { terminals: [], shifts: [] };
    }
}

export function shiftLabel(shift: OpenShift, terminals: Terminal[]) {
    const terminal = terminals.find((t) => t.id === shift.terminal_id);
    return `${terminal?.name ?? `Terminal ${shift.terminal_id}`} · shift #${shift.id}`;
}
