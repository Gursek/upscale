<script lang="ts">
    import { goto } from "$app/navigation";
    import { Popover } from "bits-ui";
    import { Button } from "$lib/components/ui/button";
    import { auth } from "$lib/stores/auth";
    import { canOpen } from "$lib/permissions";
    import NotificationBell from "$lib/components/NotificationBell.svelte";
    import {
        Clock3, FileBarChart, HandCoins, LayoutDashboard, Package, ReceiptText, Settings,
        Menu, ShoppingCart, Truck, UserCog, UserRound, Wallet,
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
    let menuOpen = $state(false);

    function open(path: string) {
        menuOpen = false;
        void goto(path);
    }
</script>

<!-- Phones: the bell and one menu, so page titles keep their room. -->
<nav class="flex shrink-0 items-center gap-1 md:hidden" aria-label="Quick access">
    <NotificationBell />
    <Popover.Root bind:open={menuOpen}>
        <Popover.Trigger
            class="inline-flex size-10 items-center justify-center rounded-md hover:bg-primary hover:text-primary-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-label="Open menu"
            title="Menu"
        >
            <Menu class="size-5" />
        </Popover.Trigger>
        <Popover.Portal>
            <Popover.Content
                align="end"
                sideOffset={6}
                class="z-50 w-64 max-h-[75vh] overflow-y-auto rounded-xl border bg-background p-1 shadow-lg outline-none"
            >
                {#each links as link}
                    {@const Icon = link.icon}
                    <button
                        class="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm
                            {current === link.path ? 'bg-primary text-primary-foreground' : 'hover:bg-muted'}"
                        aria-current={current === link.path ? "page" : undefined}
                        onclick={() => open(link.path)}
                    >
                        <Icon class="size-4 shrink-0" />
                        {link.label}
                    </button>
                {/each}
            </Popover.Content>
        </Popover.Portal>
    </Popover.Root>
</nav>

<nav class="hidden max-w-[68vw] items-center gap-1 overflow-x-auto py-1 md:flex" aria-label="Quick access">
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
