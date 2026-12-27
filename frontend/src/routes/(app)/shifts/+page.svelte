<script lang="ts">
    import { dateOnly, peso } from "$lib/format";
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { auth } from "$lib/stores/auth";
    import { apiJson } from "$lib/api";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import LateSalesPanel from "$lib/components/LateSalesPanel.svelte";
    import { getSalesWaitingForShift } from "$lib/offline-queue";
    import { can } from "$lib/permissions";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Select from "$lib/components/ui/select";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Loader2, LockKeyhole, Monitor, Play, RefreshCw, ShoppingCart } from "lucide-svelte";

    type Terminal = {
        id: number;
        branch_id: number;
        code: string;
        name: string;
        status: string;
    };

    type CashierShift = {
        id: number;
        branch_id: number;
        terminal_id: number;
        cashier_membership_id: number;
        opened_by_membership_id: number;
        closed_by_membership_id: number | null;
        branch_name?: string | null;
        cashier_name?: string | null;
        opened_by_name?: string | null;
        closed_by_name?: string | null;
        business_date: string;
        status: "open" | "closed";
        opened_at: string | null;
        closed_at: string | null;
        opening_cash: number;
        expected_cash: number | null;
        drawer_payouts: number;
        counted_cash: number | null;
        cash_variance: number | null;
        notes: string | null;
        reconciliation?: {
            adjustment_count: number;
            reconciled_cash_variance: number | null;
        };
        /** Only for people who may close shifts; cashiers count blind. */
        drawer_now?: {
            opening_cash: number;
            cash_sales: number;
            expenses: number;
            cash_advances: number;
            salaries: number;
            refunds: number;
            payouts: number;
            expected_cash: number;
        };
    };

    let user = $derived($auth);
    let terminals = $state<Terminal[]>([]);
    let shifts = $state<CashierShift[]>([]);
    let selectedTerminalId = $state("");
    let openingCash = $state("0.00");
    let openingNotes = $state("");
    let countedCash = $state<Record<number, string>>({});
    let closeNotes = $state<Record<number, string>>({});
    let loading = $state(true);
    let saving = $state(false);
    let closingShiftId = $state<number | null>(null);
    let error = $state("");
    let successMessage = $state("");

    let openDialog = $state(false);
    let loadedAt = $state<Date | null>(null);
    // The server lets anyone with the "shifts" permission close a shift.
    let canClose = $derived(can(user, "shifts"));
    let canOpen = $derived(can(user, "pos"));
    let openShifts = $derived(shifts.filter((shift) => shift.status === "open"));
    // Newest close first: each row shows when the shift closed, so sort by that
    // (the server lists shifts by when they opened).
    let closedShifts = $derived(
        shifts
            .filter((shift) => shift.status === "closed")
            .sort((a, b) => (Date.parse(b.closed_at ?? "") || 0) - (Date.parse(a.closed_at ?? "") || 0))
            .slice(0, 20)
    );
    let availableTerminals = $derived(
        terminals.filter((terminal) => !openShifts.some((shift) => shift.terminal_id === terminal.id))
    );

    onMount(() => {
        if (!localStorage.getItem("access_token")) {
            goto("/login");
            return;
        }
        void loadShiftData();
    });

    function terminalFor(terminalId: number) {
        return terminals.find((terminal) => terminal.id === terminalId);
    }

    function formatDateTime(value: string | null) {
        if (!value) return "—";
        return new Date(value).toLocaleString([], {
            year: "numeric",
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        });
    }

    function money(value: number | null) {
        return value === null ? "—" : peso(value);
    }

    /** "Over by ₱5.00", "Short by ₱5.00" or "Drawer matches". */
    function varianceLabel(value: number | null) {
        if (value === null) return "—";
        const cents = Math.round(value * 100);
        if (cents === 0) return "Drawer matches";
        return `${cents > 0 ? "Over" : "Short"} by ${peso(Math.abs(value))}`;
    }

    function varianceTone(value: number | null) {
        if (value === null) return "text-muted-foreground";
        const cents = Math.round(value * 100);
        return cents === 0 ? "text-green-700" : cents > 0 ? "text-amber-700" : "text-destructive";
    }

    /** What the count would come to, against the live expected amount. */
    function liveVariance(shift: CashierShift): number | null {
        const raw = countedCash[shift.id];
        if (!shift.drawer_now || raw === undefined || raw === "") return null;
        const counted = Number(raw);
        if (!Number.isFinite(counted)) return null;
        return counted - shift.drawer_now.expected_cash;
    }

    function openDialogFresh() {
        if (!availableTerminals.some((terminal) => String(terminal.id) === selectedTerminalId)) {
            selectedTerminalId = availableTerminals[0] ? String(availableTerminals[0].id) : "";
        }
        openDialog = true;
    }

    function flash(message: string, isError = false) {
        if (isError) {
            error = message;
            setTimeout(() => error = "", 5000);
        } else {
            successMessage = message;
            setTimeout(() => successMessage = "", 4000);
        }
    }

    async function loadShiftData(showLoading = true) {
        if (showLoading) loading = true;
        error = "";
        try {
            const [terminalRows, shiftRows] = await Promise.all([
                apiJson<Terminal[]>("/terminals/?status=active"),
                apiJson<CashierShift[]>("/cashier-shifts/"),
            ]);
            terminals = terminalRows;
            shifts = shiftRows;
            loadedAt = new Date();
            if (!availableTerminals.some((terminal) => String(terminal.id) === selectedTerminalId)) {
                selectedTerminalId = availableTerminals[0] ? String(availableTerminals[0].id) : "";
            }
        } catch (e: any) {
            error = e.message || "Could not load cashier shifts";
        } finally {
            loading = false;
        }
    }

    async function openShift() {
        const terminal = terminals.find((candidate) => String(candidate.id) === selectedTerminalId);
        const opening = Number(openingCash);
        if (!terminal) {
            flash("Select an available terminal", true);
            return;
        }
        if (!Number.isFinite(opening) || opening < 0) {
            flash("Opening cash must be zero or greater", true);
            return;
        }
        saving = true;
        error = "";
        try {
            await apiJson<CashierShift>("/cashier-shifts/open", {
                method: "POST",
                body: JSON.stringify({
                    branch_id: terminal.branch_id,
                    terminal_id: terminal.id,
                    opening_cash: opening.toFixed(2),
                    notes: openingNotes.trim() || null,
                }),
            });
            openingCash = "0.00";
            openingNotes = "";
            openDialog = false;
            await loadShiftData(false);
            flash(`Shift opened on ${terminal.name}`);
        } catch (e: any) {
            flash(e.message || "Could not open shift", true);
        } finally {
            saving = false;
        }
    }

    async function closeShift(shift: CashierShift) {
        const counted = Number(countedCash[shift.id]);
        if (!Number.isFinite(counted) || counted < 0) {
            flash("Enter a valid counted cash amount", true);
            return;
        }
        const waiting = await getSalesWaitingForShift(shift.id);
        if (waiting.length) {
            flash(
                `${waiting.length} ${waiting.length === 1 ? "sale" : "sales"} rung up on this device for this shift ${waiting.length === 1 ? "is" : "are"} still waiting to sync. ` +
                "Reconnect and let the POS finish syncing before closing the shift, or the drawer count will miss them.",
                true,
            );
            return;
        }
        closingShiftId = shift.id;
        error = "";
        try {
            const closed = await apiJson<CashierShift>(`/cashier-shifts/${shift.id}/close`, {
                method: "POST",
                body: JSON.stringify({
                    branch_id: shift.branch_id,
                    counted_cash: counted.toFixed(2),
                    notes: closeNotes[shift.id]?.trim() || null,
                }),
            });
            await loadShiftData(false);
            flash(`Shift closed. ${varianceLabel(closed.cash_variance)}`);
        } catch (e: any) {
            flash(e.message || "Could not close shift", true);
        } finally {
            closingShiftId = null;
        }
    }
</script>

<svelte:head><title>Cashier shifts · UpScale POS</title></svelte:head>

<div class="min-h-app bg-muted/30">
    <PageHeader
        title="Cashier shifts"
        subtitle={loading ? "Open and close cash drawers" : `${openShifts.length} open · ${availableTerminals.length} ${availableTerminals.length === 1 ? "terminal" : "terminals"} free`}
    >
        {#snippet actions()}
            {#if canOpen}
                <Button onclick={openDialogFresh} disabled={loading || availableTerminals.length === 0}
                    title={availableTerminals.length === 0 ? "Every terminal already has an open shift" : undefined}>
                    <Play class="size-4" /> Open a shift
                </Button>
            {/if}
        {/snippet}
    </PageHeader>

    {#if error}
        <div class="bg-destructive/10 px-4 py-2 text-center text-sm text-destructive" role="alert">{error}</div>
    {/if}
    {#if successMessage}
        <div class="bg-green-500/10 px-4 py-2 text-center text-sm text-green-700" role="status">{successMessage}</div>
    {/if}

    <main class="mx-auto max-w-6xl space-y-6 p-4 md:p-6">
        {#if can(user, "sales.late")}
            <LateSalesPanel {terminals} onresolved={() => loadShiftData(false)} />
        {/if}

        <section class="space-y-3" aria-labelledby="open-shifts-heading">
            <div class="flex items-end gap-3">
                <div class="flex-1">
                    <h2 id="open-shifts-heading" class="font-semibold">Open drawers</h2>
                    <p class="text-sm text-muted-foreground">Each drawer counts only the sales rung up on its own shift.</p>
                </div>
                {#if openShifts.length && canClose}
                    <Button variant="ghost" size="sm" class="h-9 text-muted-foreground" onclick={() => loadShiftData(false)} aria-label="Refresh drawer totals">
                        <RefreshCw class="size-4" />
                        <span class="hidden sm:inline">{loadedAt ? `As of ${loadedAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "Refresh"}</span>
                    </Button>
                {/if}
            </div>

            {#if loading}
                <div class="flex h-28 items-center justify-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
            {:else if openShifts.length === 0}
                <div class="rounded-2xl border border-dashed bg-background p-8 text-center">
                    <LockKeyhole class="mx-auto mb-2 size-7 text-muted-foreground" />
                    <p class="font-medium">No drawer is open</p>
                    <p class="mt-1 text-sm text-muted-foreground">The POS can't complete a sale until a shift is opened.</p>
                    {#if canOpen && availableTerminals.length}
                        <Button class="mt-4" onclick={openDialogFresh}><Play class="size-4" /> Open a shift</Button>
                    {/if}
                </div>
            {:else}
                <div class="grid gap-4 lg:grid-cols-2">
                    {#each openShifts as shift (shift.id)}
                        {@const terminal = terminalFor(shift.terminal_id)}
                        {@const drawer = shift.drawer_now}
                        {@const variance = liveVariance(shift)}
                        <article class="flex min-w-0 flex-col rounded-2xl border bg-background shadow-sm" aria-labelledby="shift-{shift.id}-title">
                            <div class="flex items-start gap-3 border-b p-4">
                                <div class="flex size-10 shrink-0 items-center justify-center rounded-lg bg-green-500/10 text-green-700"><Monitor class="size-5" /></div>
                                <div class="min-w-0 flex-1">
                                    <div class="flex flex-wrap items-center gap-2">
                                        <h3 id="shift-{shift.id}-title" class="font-semibold">{terminal?.name ?? `Terminal ${shift.terminal_id}`}</h3>
                                        <Badge class="bg-green-600 text-white">Open</Badge>
                                    </div>
                                    <p class="truncate text-xs text-muted-foreground">
                                        {shift.cashier_name ?? `#${shift.cashier_membership_id}`} · since {formatDateTime(shift.opened_at)}{shift.branch_name ? ` · ${shift.branch_name}` : ""}
                                    </p>
                                </div>
                                <Button variant="outline" size="sm" class="h-9 shrink-0" href="/pos" aria-label="Go to POS"><ShoppingCart class="size-4" /><span class="hidden sm:inline">POS</span></Button>
                            </div>

                            {#if drawer}
                                <dl class="space-y-1.5 p-4 text-sm" aria-label="Cash that should be in the drawer">
                                    <div class="flex justify-between"><dt class="text-muted-foreground">Opening cash</dt><dd class="tabular-nums">{peso(drawer.opening_cash)}</dd></div>
                                    <div class="flex justify-between"><dt class="text-muted-foreground">Cash sales</dt><dd class="tabular-nums">+ {peso(drawer.cash_sales)}</dd></div>
                                    {#each [["Expenses paid from drawer", drawer.expenses], ["Cash advances (vale)", drawer.cash_advances], ["Salaries paid", drawer.salaries], ["Refunds", drawer.refunds]] as [label, amount]}
                                        {#if Number(amount) > 0}
                                            <div class="flex justify-between"><dt class="text-muted-foreground">{label}</dt><dd class="tabular-nums">− {peso(Number(amount))}</dd></div>
                                        {/if}
                                    {/each}
                                    <div class="flex justify-between border-t pt-2 text-base font-semibold"><dt>Should be in the drawer</dt><dd class="tabular-nums">{peso(drawer.expected_cash)}</dd></div>
                                </dl>
                            {:else}
                                <dl class="grid grid-cols-2 gap-3 p-4 text-sm">
                                    <div><dt class="text-xs text-muted-foreground">Opening cash</dt><dd class="font-medium">{money(shift.opening_cash)}</dd></div>
                                    <div><dt class="text-xs text-muted-foreground">Business date</dt><dd class="font-medium">{dateOnly(shift.business_date)}</dd></div>
                                </dl>
                            {/if}
                            {#if shift.notes}<p class="px-4 pb-3 text-sm text-muted-foreground">{shift.notes}</p>{/if}

                            <div class="mt-auto border-t bg-muted/30 p-4">
                                {#if canClose}
                                    <form class="space-y-3" onsubmit={(event) => { event.preventDefault(); void closeShift(shift); }}>
                                        <div class="grid gap-3 sm:grid-cols-2">
                                            <div class="space-y-1.5">
                                                <Label for={`counted-cash-${shift.id}`}>Counted cash</Label>
                                                <Input id={`counted-cash-${shift.id}`} type="number" inputmode="decimal" min="0" step="0.01" placeholder="0.00"
                                                    value={countedCash[shift.id] ?? ""} oninput={(event) => countedCash[shift.id] = event.currentTarget.value}
                                                    aria-describedby={`variance-${shift.id}`} />
                                            </div>
                                            <div class="space-y-1.5">
                                                <Label for={`close-notes-${shift.id}`}>Notes <span class="font-normal text-muted-foreground">(optional)</span></Label>
                                                <Input id={`close-notes-${shift.id}`} value={closeNotes[shift.id] ?? ""} oninput={(event) => closeNotes[shift.id] = event.currentTarget.value} />
                                            </div>
                                        </div>
                                        <div class="flex flex-wrap items-center gap-3">
                                            <p id={`variance-${shift.id}`} class="flex-1 text-sm font-medium {varianceTone(variance)}" aria-live="polite">
                                                {#if variance !== null}{varianceLabel(variance)}{:else if drawer}Count the drawer, then enter the total.{/if}
                                            </p>
                                            <Button type="submit" class="h-10" disabled={closingShiftId !== null || !countedCash[shift.id]} aria-busy={closingShiftId === shift.id}>
                                                {#if closingShiftId === shift.id}<Loader2 class="size-4 animate-spin" />{/if}
                                                Close shift
                                            </Button>
                                        </div>
                                    </form>
                                {:else}
                                    <p class="text-sm text-muted-foreground">A manager or owner counts this drawer and closes the shift.</p>
                                {/if}
                            </div>
                        </article>
                    {/each}
                </div>
            {/if}
        </section>

        <section class="rounded-2xl border bg-background shadow-sm" aria-labelledby="recent-shifts-heading">
            <div class="border-b px-4 py-3 md:px-5">
                <h2 id="recent-shifts-heading" class="font-semibold">Closed shifts</h2>
                <p class="text-xs text-muted-foreground">The latest 20 you can see.</p>
            </div>
            {#if !loading && closedShifts.length === 0}
                <p class="p-6 text-center text-sm text-muted-foreground">No closed shifts yet.</p>
            {:else}
                <div class="hidden grid-cols-[minmax(0,1.3fr)_repeat(3,minmax(0,0.8fr))_minmax(0,1fr)] gap-4 border-b px-5 py-2 text-xs text-muted-foreground md:grid">
                    <span>Shift</span><span class="text-right">Expected</span><span class="text-right">Counted</span><span class="text-right">Over / short</span><span>Closed by</span>
                </div>
                <ul class="divide-y">
                    {#each closedShifts as shift (shift.id)}
                        {@const terminal = terminalFor(shift.terminal_id)}
                        {@const later = shift.reconciliation?.adjustment_count ?? 0}
                        <li class="grid grid-cols-2 gap-x-4 gap-y-1 px-4 py-3 text-sm md:grid-cols-[minmax(0,1.3fr)_repeat(3,minmax(0,0.8fr))_minmax(0,1fr)] md:items-center md:px-5">
                            <div class="col-span-2 md:col-span-1">
                                <p class="font-medium">{formatDateTime(shift.closed_at)}</p>
                                <p class="truncate text-xs text-muted-foreground">{terminal?.name ?? `Terminal ${shift.terminal_id}`} · {shift.cashier_name ?? `#${shift.cashier_membership_id}`}</p>
                            </div>
                            <p class="md:text-right"><span class="mr-1 text-xs text-muted-foreground md:hidden">Expected</span><span class="tabular-nums">{money(shift.expected_cash)}</span></p>
                            <p class="text-right"><span class="mr-1 text-xs text-muted-foreground md:hidden">Counted</span><span class="tabular-nums">{money(shift.counted_cash)}</span></p>
                            <div class="md:text-right">
                                <p class="font-medium tabular-nums {varianceTone(shift.cash_variance)}">{varianceLabel(shift.cash_variance)}</p>
                                {#if later}
                                    <p class="text-xs text-muted-foreground">{varianceLabel(shift.reconciliation?.reconciled_cash_variance ?? null)} after {later} later {later === 1 ? "change" : "changes"}</p>
                                {/if}
                            </div>
                            <p class="truncate text-right text-xs text-muted-foreground md:text-left md:text-sm md:text-foreground">
                                {shift.closed_by_name ?? (shift.closed_by_membership_id ? `#${shift.closed_by_membership_id}` : "—")}
                            </p>
                        </li>
                    {/each}
                </ul>
            {/if}
        </section>
    </main>
</div>

<Dialog.Root bind:open={openDialog}>
    <Dialog.Content class="sm:max-w-md">
        <Dialog.Header>
            <Dialog.Title>Open a shift</Dialog.Title>
            <Dialog.Description>Count the cash in the drawer before the first sale.</Dialog.Description>
        </Dialog.Header>
        <form class="space-y-4" onsubmit={(event) => { event.preventDefault(); void openShift(); }}>
            <div class="space-y-1.5">
                <Label for="shift-terminal">Terminal</Label>
                <Select.Root type="single" bind:value={selectedTerminalId}>
                    <Select.Trigger id="shift-terminal" class="h-10 w-full">
                        <span data-slot="select-value">
                            {#if selectedTerminalId}
                                {@const selected = terminals.find((terminal) => String(terminal.id) === selectedTerminalId)}
                                {selected?.name} ({selected?.code})
                            {:else}
                                No free terminal
                            {/if}
                        </span>
                    </Select.Trigger>
                    <Select.Content>
                        {#each availableTerminals as terminal (terminal.id)}
                            <Select.Item value={String(terminal.id)}>{terminal.name} ({terminal.code})</Select.Item>
                        {/each}
                    </Select.Content>
                </Select.Root>
            </div>
            <div class="space-y-1.5">
                <Label for="opening-cash">Opening cash</Label>
                <Input id="opening-cash" type="number" inputmode="decimal" min="0" step="0.01" bind:value={openingCash} />
            </div>
            <div class="space-y-1.5">
                <Label for="opening-notes">Notes <span class="font-normal text-muted-foreground">(optional)</span></Label>
                <Input id="opening-notes" bind:value={openingNotes} placeholder="Drawer count verified" />
            </div>
            <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (openDialog = false)}>Cancel</Button>
                <Button type="submit" disabled={saving || !selectedTerminalId} aria-busy={saving}>
                    {#if saving}<Loader2 class="size-4 animate-spin" />{/if}
                    Open shift
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>
