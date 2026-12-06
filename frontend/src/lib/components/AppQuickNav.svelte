<script lang="ts">
    import { goto } from "$app/navigation";
    import { Button } from "$lib/components/ui/button";
    import { auth } from "$lib/stores/auth";
    import { canOpen } from "$lib/permissions";
    import NotificationBell from "$lib/components/NotificationBell.svelte";
    import {
        Clock3, FileBarChart, HandCoins, LayoutDashboard, Package, ReceiptText, Settings,
        ShoppingCart, Truck, UserCog, UserRound, Wallet,
    } from "lucide-svelte";

    let { current = "" }: { current?: string } = $props();

    const allLinks = [
        { path: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
        { path: "/pos", label: "POS", icon: ShoppingCart },
        { path: "/shifts", label: "Cashier shifts", icon: Clock3 },
        { path: "/inventory", label: "Inventory", icon: Package },
        { path: "/invoices", label: "Invoices", icon: ReceiptText },
        { path: "/reports", label: "Reports", icon: FileBarChart },
        { path: "/suppliers", label: "Suppliers", icon: Truck },
        { path: "/expenses", label: "Expenses", icon: Wallet },
        { path: "/payroll", label: "Payroll", icon: HandCoins },
        { path: "/staff", label: "Staff & access", icon: UserCog },
        { path: "/settings", label: "Settings", icon: Settings },
        { path: "/account", label: "My account", icon: UserRound },
    ];

    let links = $derived(allLinks.filter((link) => canOpen($auth, link.path)));
</script>

<nav class="flex max-w-[68vw] items-center gap-1 overflow-x-auto py-1" aria-label="Quick access">
    {#each links as link}
        {@const Icon = link.icon}
        <Button
            variant="ghost"
            size="icon"
            class="size-10 shrink-0 hover:bg-primary! hover:text-primary-foreground! active:translate-y-0 sm:size-9
                {current === link.path ? 'bg-primary! text-primary-foreground! shadow-sm' : ''}"
            aria-label={link.label}
            title={link.label}
            aria-current={current === link.path ? "page" : undefined}
            onclick={() => goto(link.path)}
        >
            <Icon class="size-4" />
        </Button>
    {/each}
    <NotificationBell />
</nav>
