<script lang="ts">
    import { dateTime, invoiceNumber } from "$lib/format";
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { auth } from "$lib/stores/auth";
    import { apiJson, apiJsonShared } from "$lib/api";
    import { Button } from "$lib/components/ui/button";
    import ProductTour from "$lib/components/ProductTour.svelte";
    import IntegrityStatus from "$lib/components/IntegrityStatus.svelte";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import { can } from "$lib/permissions";
    import * as Dialog from "$lib/components/ui/dialog";
    import { subscribeQueuedRequests } from "$lib/offline-queue";
    import {
        AlertTriangle, BadgePercent, Banknote, Beef, Carrot, Check, CircleCheck, Clock3, CloudOff, CloudUpload,
        FileBarChart, Fish, Loader2, Package, PackageX, ReceiptText, RefreshCw, ShoppingBag,
        ShoppingCart, TrendingDown, TrendingUp, Truck, Undo2, Wifi
    } from "lucide-svelte";

    let loading = $state(true);
    // Sales rung up offline on this device and not yet on the server.
    let waitingToSync = $state(0);
    let needsManager = $state(0);
    let chartLoading = $state(false);
    let error = $state("");
    let dashboard = $state<any>(null);
    let onboardingOpen = $state(false);
    let onboardingLoading = $state(false);
    let tutorialOpen = $state(false);
    let tutorialStep = $state(0);
    let sellsMeat = $state(false);
    let sellsFish = $state(false);
    let sellsRetail = $state(false);
    let sellsVeggies = $state(false);
    let online = $state(true);
    let chartRange = $state<"hours" | "days" | "months">("days");
    let user = $derived($auth);
    let lateSaleCount = $state(0);
    // Shifts still open from an earlier business day: someone forgot to close them.
    let leftOpenShifts = $state<any[]>([]);

    type Attention = {
        key: string;
        tone: "red" | "amber";
        icon: typeof AlertTriangle;
        title: string;
        detail: string;
        action?: { label: string; href: string };
    };

    const plural = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;

    function productNames(status: "low" | "out") {
        const names = (dashboard?.low_stock_products ?? [])
            .filter((product: any) => product.status === status)
            .map((product: any) => product.name);
        const total = status === "out" ? dashboard?.out_of_stock_count ?? 0 : dashboard?.low_stock_count ?? 0;
        const shown = names.slice(0, 3).join(", ");
        return total > 3 ? `${shown} and ${total - 3} more` : shown;
    }

    function shortDate(iso: string) {
        return new Date(`${iso}T00:00:00`).toLocaleDateString("en-PH", { month: "short", day: "numeric" });
    }

    let attention = $derived.by((): Attention[] => {
        if (!dashboard) return [];
        const items: Attention[] = [];
        const canStock = can(user, "inventory");
        if (lateSaleCount > 0) {
            items.push({
                key: "late", tone: "red", icon: CloudOff,
                title: `${plural(lateSaleCount, "offline sale needs", "offline sales need")} a manager`,
                detail: "Record or discard them so the day's sales are complete.",
                action: { label: "Review", href: "/shifts" },
            });
        }
        if (needsManager > 0) {
            items.push({
                key: "device-manager", tone: "red", icon: CloudOff,
                title: `${plural(needsManager, "sale on this device needs", "sales on this device need")} a manager`,
                detail: "They couldn't be sent on their own.",
                action: { label: "Open", href: "/offline" },
            });
        }
        if (waitingToSync > 0) {
            items.push({
                key: "device-sync", tone: "amber", icon: CloudUpload,
                title: `${plural(waitingToSync, "sale on this device is", "sales on this device are")} waiting to sync`,
                detail: online ? "They're sending now." : "They'll send when the internet is back.",
                action: { label: "View", href: "/offline" },
            });
        }
        if (dashboard.out_of_stock_count > 0) {
            items.push({
                key: "out", tone: "red", icon: PackageX,
                title: `${plural(dashboard.out_of_stock_count, "product is", "products are")} out of stock`,
                detail: productNames("out"),
                action: { label: canStock ? "Restock" : "View", href: "/inventory?stock=out" },
            });
        }
        if (dashboard.low_stock_count > 0) {
            items.push({
                key: "low", tone: "amber", icon: AlertTriangle,
                title: `${plural(dashboard.low_stock_count, "product is", "products are")} running low`,
                detail: productNames("low"),
                action: { label: canStock ? "Restock" : "View", href: "/inventory?stock=low" },
            });
        }
        if (leftOpenShifts.length > 0) {
            const oldest = leftOpenShifts[leftOpenShifts.length - 1];
            items.push({
                key: "shifts", tone: "amber", icon: Clock3,
                title: leftOpenShifts.length === 1
                    ? `${oldest.cashier_name ?? "A cashier"}'s shift from ${shortDate(oldest.business_date)} is still open`
                    : `${leftOpenShifts.length} shifts from earlier days are still open`,
                detail: "Close it with a cash count so the drawer adds up.",
                action: { label: "Go to shifts", href: "/shifts" },
            });
        }
        return items;
    });
    let maxDailySales = $derived(
        Math.max(1, ...(dashboard?.sales_series ?? []).map((point: any) => point.total))
    );
    let seriesAverage = $derived.by(() => {
        const series = dashboard?.sales_series ?? [];
        return series.length ? series.reduce((sum: number, point: any) => sum + point.total, 0) / series.length : 0;
    });
    // The bar whose details show under the chart: the latest one until another is picked.
    let pickedBar = $state<number | null>(null);
    let shownBar = $derived(
        dashboard?.sales_series?.[pickedBar ?? (dashboard?.sales_series?.length ?? 1) - 1] ?? null
    );
    const RANGE_UNIT = { hours: "hourly", days: "daily", months: "monthly" } as const;

    let salesChange = $derived.by(() => {
        const yesterday = dashboard?.yesterday_sales ?? 0;
        if (!yesterday) return null;
        return Math.round(((dashboard.today_sales - yesterday) / yesterday) * 100);
    });
    let voids = $derived(dashboard?.voids_today ?? { count: 0, amount: 0 });
    let refunds = $derived(dashboard?.refunds_today ?? { count: 0, amount: 0 });
    let discounts = $derived(dashboard?.discounts_today ?? { count: 0, amount: 0, by_type: [] });
    let averageSale = $derived(
        dashboard?.transaction_count ? dashboard.today_sales / dashboard.transaction_count : 0
    );
    const tutorialSteps = [
        {
            title: "Start from the dashboard",
            body: "Your sales, recent transactions, low-stock alerts, and quick actions live here. Use it as your store's command center.",
            target: "[data-tour='dashboard-summary']",
        },
        {
            title: "Use POS for fast selling",
            body: "Tap fixed-price products to add one instantly. Select per-kg items, read the weighing scale, then charge cash with a receipt preview.",
            target: "[data-tour='open-pos']",
        },
        {
            title: "Keep inventory connected",
            body: "Stock is protected during checkout. Products cannot be sold beyond available quantity, and sales deduct stock automatically.",
            target: "[data-tour='inventory']",
        },
        {
            title: "Review invoices and BIR reports",
            body: "Invoices, voids, X-readings, Z-readings, and exports are available from Invoices and Reports for daily operations and compliance.",
            target: "[data-tour='reports']",
        },
        {
            title: "Finish your business setup",
            body: "Open Settings to complete BIR registration details, product categories, VAT status, and security options before real store use.",
            target: "[data-tour='settings']",
        },
    ];

    onMount(() => {
        online = navigator.onLine;
        const setOnline = () => online = true;
        const setOffline = () => online = false;
        window.addEventListener("online", setOnline);
        window.addEventListener("offline", setOffline);
        loadDashboard();
        const stopQueue = subscribeQueuedRequests((requests) => {
            needsManager = requests.filter((queued) => queued.status === "needs_manager_review").length;
            waitingToSync = requests.length - needsManager;
        });
        return () => {
            stopQueue();
            window.removeEventListener("online", setOnline);
            window.removeEventListener("offline", setOffline);
        };
    });

    async function loadDashboard() {
        const token = localStorage.getItem("access_token");
        if (!token) {
            goto("/login");
            return;
        }
        loading = true;
        try {
            const currentUser = await apiJsonShared<any>("/auth/me");
            auth.login(currentUser, token);
            sellsMeat = currentUser.sells_meat ?? false;
            sellsFish = currentUser.sells_fish ?? false;
            sellsRetail = currentUser.sells_retail ?? false;
            sellsVeggies = currentUser.sells_veggies ?? false;
            onboardingOpen = !currentUser.onboarding_completed;
            tutorialOpen = currentUser.onboarding_completed && localStorage.getItem("upscale_dashboard_tutorial_seen") !== "true";
            // Start the side lists with the dashboard itself, not after it.
            const openShifts = can(currentUser, "shifts")
                ? apiJson<any[]>("/cashier-shifts/?status=open").catch(() => [] as any[])
                : null;
            if (can(currentUser, "sales.late")) {
                apiJsonShared<any[]>("/late-sales/")
                    .then((rows) => lateSaleCount = rows.length)
                    .catch(() => lateSaleCount = 0);
            }
            dashboard = await apiJson<any>(`/dashboard/?range=${chartRange}`);
            if (openShifts) {
                const today = dashboard.business_date;
                openShifts.then((rows) => leftOpenShifts = today ? rows.filter((shift) => shift.business_date < today) : []);
            }
        } catch (e: any) {
            error = e.message || "Failed to load dashboard";
        } finally {
            loading = false;
        }
    }

    async function changeChartRange(range: typeof chartRange) {
        if (range === chartRange || chartLoading) return;
        chartRange = range;
        pickedBar = null;
        chartLoading = true;
        try {
            const result = await apiJson<any>(`/dashboard/?range=${chartRange}`);
            if (dashboard) {
                dashboard = {
                    ...dashboard,
                    sales_range: result.sales_range,
                    sales_series: result.sales_series,
                };
            }
        } catch (e: any) {
            error = e.message || "Failed to load sales history";
        } finally {
            chartLoading = false;
        }
    }

    async function completeOnboarding() {
        if (!sellsMeat && !sellsFish && !sellsRetail && !sellsVeggies) {
            error = "Select at least one product type";
            return;
        }
        onboardingLoading = true;
        try {
            await apiJson("/auth/onboarding", {
                method: "POST",
                body: JSON.stringify({
                    sells_meat: sellsMeat,
                    sells_fish: sellsFish,
                    sells_retail: sellsRetail,
                    sells_veggies: sellsVeggies,
                }),
            });
            auth.update((current) => current ? {
                ...current,
                sells_meat: sellsMeat,
                sells_fish: sellsFish,
                sells_retail: sellsRetail,
                sells_veggies: sellsVeggies,
                onboarding_completed: true,
            } : current);
            onboardingOpen = false;
            tutorialStep = 0;
            tutorialOpen = true;
        } catch (e: any) {
            error = e.message;
        } finally {
            onboardingLoading = false;
        }
    }

    function closeTutorial() {
        tutorialOpen = false;
        localStorage.setItem("upscale_dashboard_tutorial_seen", "true");
    }

    function formatCurrency(value: number) {
        return new Intl.NumberFormat("en-PH", {
            style: "currency",
            currency: "PHP",
        }).format(value);
    }
</script>

<svelte:head><title>Dashboard · UpScale POS</title></svelte:head>

<div class="min-h-app bg-muted/30">
    <PageHeader title="Dashboard" subtitle={[user?.business_name, user?.context.branch_name].filter(Boolean).join(" · ")}>
        {#snippet actions()}
            <div class="flex items-center gap-1 text-xs {online ? 'text-green-700' : 'text-destructive'}" role="status" aria-label={online ? "Online" : "Offline"}>
                {#if online}<Wifi class="size-3.5" /><span class="hidden sm:inline">Online</span>{:else}<CloudOff class="size-3.5" /><span class="hidden sm:inline">Offline</span>{/if}
            </div>
            <Button variant="ghost" size="icon" class="size-10" aria-label="Refresh dashboard" title="Refresh" onclick={loadDashboard}>
                <RefreshCw class="size-4" />
            </Button>
        {/snippet}
    </PageHeader>

    {#if error}
        <div class="bg-destructive/10 text-destructive text-sm px-4 py-2 text-center" role="alert">{error}</div>
    {/if}

    <main class="max-w-6xl mx-auto p-4 space-y-5">
        {#if loading}
            <div class="h-64 flex items-center justify-center">
                <Loader2 class="size-6 animate-spin text-muted-foreground" />
            </div>
        {:else if dashboard}
            {#if can(user, "compliance", "reports")}<IntegrityStatus />{/if}

            <section data-tour="dashboard-summary" class="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label="Today's summary">
                <div class="rounded-xl border bg-background px-4 py-3">
                    <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><ShoppingBag class="size-3.5" /> Sales today</p>
                    <p class="mt-0.5 text-xl font-semibold tabular-nums">{formatCurrency(dashboard.today_sales)}</p>
                    <p class="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground">
                        <span>{plural(dashboard.transaction_count, "sale", "sales")}</span>
                        {#if salesChange !== null}
                            <span class="inline-flex items-center gap-0.5 font-medium {salesChange >= 0 ? 'text-green-700' : 'text-destructive'}">
                                {#if salesChange >= 0}<TrendingUp class="size-3" />{:else}<TrendingDown class="size-3" />{/if}
                                {Math.abs(salesChange)}% vs yesterday
                            </span>
                        {/if}
                    </p>
                </div>

                {#if dashboard.drawer_cash}
                    {@const drawers = dashboard.drawer_cash.open_shifts}
                    <a href="/shifts" class="rounded-xl border bg-background px-4 py-3 transition-colors hover:bg-muted/40">
                        <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><Banknote class="size-3.5" /> Cash in drawers</p>
                        <p class="mt-0.5 text-xl font-semibold tabular-nums">{formatCurrency(dashboard.drawer_cash.total)}</p>
                        {#if drawers.length === 0}
                            <p class="mt-0.5 text-xs text-muted-foreground">No drawers open</p>
                        {:else if drawers.length === 1}
                            <p class="mt-0.5 truncate text-xs text-muted-foreground">
                                {[drawers[0].cashier_name, drawers[0].terminal_code].filter(Boolean).join(" · ")}
                            </p>
                        {:else}
                            <ul class="mt-0.5 space-y-0.5 text-xs text-muted-foreground">
                                {#each drawers.slice(0, 3) as drawer (drawer.shift_id)}
                                    <li class="flex justify-between gap-2"><span class="truncate">{drawer.terminal_code}</span><span class="tabular-nums">{formatCurrency(drawer.expected_cash)}</span></li>
                                {/each}
                                {#if drawers.length > 3}<li>and {drawers.length - 3} more</li>{/if}
                            </ul>
                        {/if}
                    </a>
                {:else}
                    <div class="rounded-xl border bg-background px-4 py-3">
                        <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><ReceiptText class="size-3.5" /> Transactions today</p>
                        <p class="mt-0.5 text-xl font-semibold tabular-nums">{dashboard.transaction_count}</p>
                        <p class="mt-0.5 text-xs text-muted-foreground">
                            {dashboard.transaction_count ? `${formatCurrency(averageSale)} average sale` : "No sales yet"}
                        </p>
                    </div>
                {/if}

                <a href={can(user, "invoices") ? "/invoices?status=voided" : undefined} class="rounded-xl border bg-background px-4 py-3 {can(user, 'invoices') ? 'transition-colors hover:bg-muted/40' : ''}">
                    <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><Undo2 class="size-3.5" /> Voids & refunds</p>
                    <p class="mt-0.5 text-xl font-semibold tabular-nums">{formatCurrency(voids.amount + refunds.amount)}</p>
                    <p class="mt-0.5 text-xs text-muted-foreground">
                        {#if voids.count + refunds.count === 0}
                            None today
                        {:else}
                            {#if voids.count}<span class="block">{plural(voids.count, "void", "voids")} · {formatCurrency(voids.amount)}</span>{/if}
                            {#if refunds.count}<span class="block">{plural(refunds.count, "refund", "refunds")} · {formatCurrency(refunds.amount)}</span>{/if}
                        {/if}
                    </p>
                </a>

                <a href={can(user, "reports") ? "/reports?tab=discounts" : undefined} class="rounded-xl border bg-background px-4 py-3 {can(user, 'reports') ? 'transition-colors hover:bg-muted/40' : ''}">
                    <p class="flex items-center gap-1.5 text-xs text-muted-foreground"><BadgePercent class="size-3.5" /> Discounts given</p>
                    <p class="mt-0.5 text-xl font-semibold tabular-nums">{formatCurrency(discounts.amount)}</p>
                    <p class="mt-0.5 truncate text-xs text-muted-foreground">
                        {discounts.count === 0
                            ? "None today"
                            : discounts.by_type.map((entry: any) => `${entry.label} × ${entry.count}`).join(" · ")}
                    </p>
                </a>
            </section>

            <section class="overflow-hidden rounded-xl border bg-background" aria-labelledby="attention-heading">
                <div class="flex items-center justify-between border-b px-4 py-3">
                    <h2 id="attention-heading" class="text-sm font-semibold">Needs attention</h2>
                    {#if attention.length > 0}<span class="text-xs text-muted-foreground">{attention.length} {attention.length === 1 ? "item" : "items"}</span>{/if}
                </div>
                {#if attention.length === 0}
                    <div class="flex items-center gap-3 px-4 py-4 text-sm">
                        <CircleCheck class="size-5 shrink-0 text-green-700" />
                        <p><span class="font-medium">All clear.</span> <span class="text-muted-foreground">Stock, shifts and offline sales are all in order.</span></p>
                    </div>
                {:else}
                    <ul class="divide-y">
                        {#each attention as item (item.key)}
                            {@const Icon = item.icon}
                            <li class="flex items-center gap-3 px-4 py-3">
                                <span class="flex size-9 shrink-0 items-center justify-center rounded-full {item.tone === 'red' ? 'bg-destructive/10 text-destructive' : 'bg-amber-500/15 text-amber-700'}">
                                    <Icon class="size-4" />
                                </span>
                                <div class="min-w-0 flex-1">
                                    <p class="text-sm font-medium [overflow-wrap:anywhere]">{item.title}</p>
                                    <p class="line-clamp-2 text-xs text-muted-foreground">{item.detail}</p>
                                </div>
                                {#if item.action}
                                    <Button variant="outline" size="sm" class="h-9 shrink-0" href={item.action.href}>{item.action.label}</Button>
                                {/if}
                            </li>
                        {/each}
                    </ul>
                {/if}
            </section>

            <nav class="-mx-4 flex gap-2 overflow-x-auto px-4 [scrollbar-width:none] md:mx-0 md:px-0" aria-label="Quick access">
                <Button data-tour="open-pos" class="h-10 shrink-0 gap-2" href="/pos"><ShoppingCart class="size-4" /> Open POS</Button>
                <Button data-tour="inventory" variant="outline" class="h-10 shrink-0 gap-2" href="/inventory"><Package class="size-4" /> Inventory</Button>
                <Button variant="outline" class="h-10 shrink-0 gap-2" href="/invoices"><ReceiptText class="size-4" /> Sales history</Button>
                <Button variant="outline" class="h-10 shrink-0 gap-2" href="/suppliers"><Truck class="size-4" /> Suppliers</Button>
                <Button data-tour="reports" variant="outline" class="h-10 shrink-0 gap-2" href="/reports"><FileBarChart class="size-4" /> Reports</Button>
            </nav>

            <div class="grid gap-4 lg:grid-cols-2">
                <section class="rounded-xl border bg-background p-4">
                    <div class="mb-3 flex items-center justify-between gap-2">
                        <h2 class="text-sm font-semibold">Sales</h2>
                        <div class="inline-flex rounded-lg border bg-background p-0.5" role="tablist" aria-label="Chart range">
                            {#each [["hours", "Hours"], ["days", "Days"], ["months", "Months"]] as [value, label] (value)}
                                <button
                                    type="button"
                                    role="tab"
                                    aria-selected={chartRange === value}
                                    class="h-7 rounded-md px-2.5 text-xs transition-colors {chartRange === value ? 'bg-primary font-semibold text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}"
                                    onclick={() => changeChartRange(value as typeof chartRange)}
                                >{label}</button>
                            {/each}
                        </div>
                    </div>
                    <div class="relative" aria-busy={chartLoading}>
                        {#if chartLoading}
                            <div class="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-background/70">
                                <Loader2 class="size-5 animate-spin text-primary" />
                            </div>
                        {/if}
                        <div class="transition-opacity {chartLoading ? 'opacity-40' : 'opacity-100'}">
                            <div class="relative h-36">
                                {#if seriesAverage > 0}
                                    <div
                                        class="pointer-events-none absolute inset-x-0 border-t border-dashed border-muted-foreground/50"
                                        style="bottom: {(seriesAverage / maxDailySales) * 90}%"
                                        aria-hidden="true"
                                    >
                                        <span class="absolute -top-4 left-0 bg-background px-1 text-[10px] text-muted-foreground">avg {formatCurrency(seriesAverage)}</span>
                                    </div>
                                {/if}
                                <div class="flex h-full items-end gap-1.5">
                                    {#each dashboard.sales_series as point, index}
                                        {@const latest = index === dashboard.sales_series.length - 1}
                                        {@const picked = shownBar === point}
                                        <button
                                            type="button"
                                            class="group flex h-full flex-1 items-end rounded-t-md focus:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                            aria-label="{point.label}: {formatCurrency(point.total)}, {plural(point.count ?? 0, 'sale', 'sales')}"
                                            aria-pressed={picked}
                                            onclick={() => pickedBar = index}
                                        >
                                            <span
                                                class="block w-full rounded-t-md transition-colors {latest ? 'bg-primary' : picked ? 'bg-primary/70' : 'bg-primary/35 group-hover:bg-primary/55'}"
                                                style="height: {Math.max(2, (point.total / maxDailySales) * 90)}%"
                                            ></span>
                                        </button>
                                    {/each}
                                </div>
                            </div>
                            <div class="mt-1 flex gap-1.5 border-t pt-1">
                                {#each dashboard.sales_series as point, index}
                                    <span class="flex-1 truncate text-center text-[10px] {index === dashboard.sales_series.length - 1 ? 'font-semibold text-foreground' : 'text-muted-foreground'}">{point.label}</span>
                                {/each}
                            </div>
                        </div>
                    </div>
                    {#if shownBar}
                        <p class="mt-3 flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                            <span>
                                <span class="font-medium">{shownBar === dashboard.sales_series[dashboard.sales_series.length - 1] ? `${shownBar.label} (now)` : shownBar.label}</span>
                                <span class="text-muted-foreground">· {plural(shownBar.count ?? 0, "sale", "sales")}</span>
                            </span>
                            <span class="font-semibold tabular-nums">{formatCurrency(shownBar.total)}</span>
                        </p>
                        <p class="text-xs text-muted-foreground">{RANGE_UNIT[chartRange]} average {formatCurrency(seriesAverage)} · tap a bar to see it</p>
                    {/if}
                </section>

                <section class="rounded-xl border bg-background p-4">
                    <div class="mb-2 flex items-center justify-between">
                        <h2 class="text-sm font-semibold">Recent sales</h2>
                        <Button variant="ghost" size="sm" href="/invoices">View all</Button>
                    </div>
                    {#if dashboard.recent_transactions.length === 0}
                        <p class="py-8 text-center text-sm text-muted-foreground">No sales yet.</p>
                    {:else}
                        <ul class="divide-y">
                            {#each dashboard.recent_transactions.slice(0, 6) as transaction}
                                <li class="flex items-center gap-3 py-2.5">
                                    <div class="min-w-0 flex-1">
                                        <p class="font-mono text-sm {transaction.status === 'voided' ? 'text-muted-foreground line-through' : ''}">{invoiceNumber(transaction)}</p>
                                        <p class="text-xs text-muted-foreground">{dateTime(transaction.date_time)}</p>
                                    </div>
                                    {#if transaction.status === "voided"}<span class="text-xs text-destructive">Voided</span>{/if}
                                    <span class="text-sm font-semibold tabular-nums {transaction.status === 'voided' ? 'text-muted-foreground line-through' : ''}">{formatCurrency(transaction.total_amount)}</span>
                                </li>
                            {/each}
                        </ul>
                    {/if}
                </section>
            </div>
        {/if}
    </main>
</div>

<Dialog.Root bind:open={onboardingOpen} onOpenChange={(open) => onboardingOpen = user?.onboarding_completed ? open : true}>
    <Dialog.Content class="max-w-md" showCloseButton={false} onEscapeKeydown={(event) => event.preventDefault()}>
        <Dialog.Header>
            <Dialog.Title>Welcome to UpScale POS</Dialog.Title>
            <Dialog.Description>Tell us what you sell so the POS can show the right product categories.</Dialog.Description>
        </Dialog.Header>
        <div class="grid grid-cols-2 gap-3">
            <button
                onclick={() => sellsMeat = !sellsMeat}
                aria-pressed={sellsMeat}
                class="relative rounded-xl border-2 p-5 text-left {sellsMeat ? 'border-primary bg-primary/5' : 'border-border'}"
            >
                {#if sellsMeat}<Check class="absolute top-2 right-2 size-4 text-primary" />{/if}
                <Beef class="size-7 mb-2" />
                <span class="font-medium text-sm">Meat Products</span>
                <span class="block text-xs text-muted-foreground mt-1">Cuts priced per kilogram</span>
            </button>
            <button
                onclick={() => sellsFish = !sellsFish}
                aria-pressed={sellsFish}
                class="relative rounded-xl border-2 p-5 text-left {sellsFish ? 'border-primary bg-primary/5' : 'border-border'}"
            >
                {#if sellsFish}<Check class="absolute top-2 right-2 size-4 text-primary" />{/if}
                <Fish class="size-7 mb-2" />
                <span class="font-medium text-sm">Fish</span>
                <span class="block text-xs text-muted-foreground mt-1">Fresh fish priced by weight</span>
            </button>
            <button
                onclick={() => sellsRetail = !sellsRetail}
                aria-pressed={sellsRetail}
                class="relative rounded-xl border-2 p-5 text-left {sellsRetail ? 'border-primary bg-primary/5' : 'border-border'}"
            >
                {#if sellsRetail}<Check class="absolute top-2 right-2 size-4 text-primary" />{/if}
                <ShoppingBag class="size-7 mb-2" />
                <span class="font-medium text-sm">Retail Products</span>
                <span class="block text-xs text-muted-foreground mt-1">Fixed-price packaged goods</span>
            </button>
            <button
                onclick={() => sellsVeggies = !sellsVeggies}
                aria-pressed={sellsVeggies}
                class="relative rounded-xl border-2 p-5 text-left {sellsVeggies ? 'border-primary bg-primary/5' : 'border-border'}"
            >
                {#if sellsVeggies}<Check class="absolute top-2 right-2 size-4 text-primary" />{/if}
                <Carrot class="size-7 mb-2" />
                <span class="font-medium text-sm">Veggies</span>
                <span class="block text-xs text-muted-foreground mt-1">Produce priced by weight or piece</span>
            </button>
        </div>
        <Dialog.Footer>
            <Button class="w-full" onclick={completeOnboarding} disabled={onboardingLoading || (!sellsMeat && !sellsFish && !sellsRetail && !sellsVeggies)} aria-busy={onboardingLoading}>
                {#if onboardingLoading}<Loader2 class="size-4 animate-spin mr-2" />{/if}
                Continue to dashboard
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<ProductTour
    open={tutorialOpen}
    step={tutorialStep}
    steps={tutorialSteps}
    onNext={() => tutorialStep += 1}
    onBack={() => tutorialStep -= 1}
    onClose={closeTutorial}
/>
