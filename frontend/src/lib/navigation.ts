import {
    Clock3, FileBarChart, HandCoins, LayoutDashboard, Package, ReceiptText, Settings,
    ShoppingCart, Truck, UserCog, UserRound, Wallet,
} from "lucide-svelte";

export type NavLink = {
    path: string;
    label: string;
    icon: typeof LayoutDashboard;
};

export type NavGroup = { label: string; links: NavLink[] };

const link = (path: string, label: string, icon: typeof LayoutDashboard): NavLink => ({ path, label, icon });

/** The app's pages, grouped the way the sidebar shows them. */
export const NAV_GROUPS: NavGroup[] = [
    {
        label: "Sell",
        links: [
            link("/dashboard", "Dashboard", LayoutDashboard),
            link("/pos", "POS", ShoppingCart),
            link("/shifts", "Cashier shifts", Clock3),
            link("/invoices", "Sales history", ReceiptText),
        ],
    },
    {
        label: "Stock",
        links: [
            link("/inventory", "Inventory", Package),
            link("/suppliers", "Suppliers", Truck),
            link("/expenses", "Expenses", Wallet),
        ],
    },
    { label: "Records", links: [link("/reports", "BIR reports", FileBarChart)] },
    {
        label: "Team",
        links: [
            link("/payroll", "Payroll", HandCoins),
            link("/staff", "Staff & access", UserCog),
        ],
    },
];

/** Pinned to the bottom of the sidebar. */
export const NAV_FOOTER: NavLink[] = [
    link("/settings", "Settings", Settings),
    link("/account", "My account", UserRound),
];

/** The phone tab bar: the four pages used most, with short labels. Everything else is under More. */
export const PHONE_TABS: NavLink[] = [
    link("/dashboard", "Home", LayoutDashboard),
    link("/pos", "Sell", ShoppingCart),
    link("/invoices", "Sales", ReceiptText),
    link("/inventory", "Stock", Package),
];

export function isActive(pathname: string, path: string): boolean {
    return pathname === path || pathname.startsWith(`${path}/`);
}
