import type { User } from "$lib/stores/auth";

/**
 * Mirrors backend/services/permissions.py. The server enforces every
 * permission; this only decides what to show.
 */
export function can(user: User | null | undefined, ...permissions: string[]): boolean {
    if (!user) return false;
    const held = user.permissions ?? [];
    return permissions.some((permission) => held.includes(permission));
}

/** Which permissions open each app page (any one is enough). */
export const PAGE_PERMISSIONS: Record<string, string[]> = {
    "/dashboard": ["pos", "invoices", "reports"],
    "/pos": ["pos"],
    "/shifts": ["pos", "shifts", "reports"],
    "/inventory": ["inventory", "products"],
    "/invoices": ["invoices"],
    "/reports": ["reports"],
    "/suppliers": ["suppliers"],
    "/expenses": ["expenses"],
    "/payroll": ["payroll"],
    "/staff": ["staff.manage"],
    "/settings": ["settings.manage"],
};

export function canOpen(user: User | null | undefined, path: string): boolean {
    const rule = Object.entries(PAGE_PERMISSIONS).find(
        ([prefix]) => path === prefix || path.startsWith(`${prefix}/`)
    );
    return !rule || can(user, ...rule[1]);
}

/** First page this person is allowed to use, for landing after sign-in. */
export function homePath(user: User | null | undefined): string {
    for (const path of ["/dashboard", "/pos", "/inventory", "/invoices", "/reports"]) {
        if (canOpen(user, path)) return path;
    }
    return "/account";
}

export const ROLE_LABELS: Record<string, string> = {
    owner: "Owner",
    manager: "Manager",
    cashier: "Cashier",
    stock_counter: "Stock counter",
    auditor: "Auditor",
};

export const MODULE_LABELS: Record<string, string> = {
    pos: "POS / selling",
    invoices: "Sales history",
    inventory: "Inventory & stock counts",
    products: "Products & prices",
    suppliers: "Suppliers",
    expenses: "Expenses & deliveries",
    payroll: "Payroll (sees everyone's pay)",
    reports: "Reports & BIR exports",
    shifts: "Manage all shifts",
    compliance: "Activity log",
};
