<script lang="ts">
    import { peso } from "$lib/format";
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { auth } from "$lib/stores/auth";
    import { apiJson } from "$lib/api";
    import AppQuickNav from "$lib/components/AppQuickNav.svelte";
    import LateSalesPanel from "$lib/components/LateSalesPanel.svelte";
    import { getSalesWaitingForShift } from "$lib/offline-queue";
    import { can } from "$lib/permissions";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Select from "$lib/components/ui/select";
    import { Clock3, Loader2, LockKeyhole, Monitor, Play, Store, WalletCards } from "lucide-svelte";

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

    let canClose = $derived(user?.context.role === "owner" || user?.context.role === "manager");
    let openShifts = $derived(shifts.filter((shift) => shift.status === "open"));
    let closedShifts = $derived(shifts.filter((shift) => shift.status === "closed").slice(0, 20));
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
            flash(`Shift closed. Cash variance: ${money(closed.cash_variance)}`);
        } catch (e: any) {
            flash(e.message || "Could not close shift", true);
        } finally {
            closingShiftId = null;
        }
    }
</script>

<svelte:head><title>Cashier shifts · UpScale POS</title></svelte:head>

<div class="min-h-screen bg-muted/30">
    <header class="sticky top-0 z-10 flex items-center gap-3 border-b bg-background px-4 py-3">
        <Clock3 class="size-5 text-primary" />
        <h1 class="min-w-0 flex-1 truncate font-semibold text-sm">Cashier Shifts</h1>
        <AppQuickNav current="/shifts" />
    </header>

    {#if error}
        <div class="bg-destructive/10 px-4 py-2 text-center text-sm text-destructive" role="alert">{error}</div>
    {/if}
    {#if successMessage}
        <div class="bg-green-500/10 px-4 py-2 text-center text-sm text-green-700" role="status">{successMessage}</div>
    {/if}

    <main class="mx-auto max-w-6xl space-y-5 p-4 pb-24">
        {#if can(user, "sales.late")}
            <LateSalesPanel {terminals} onresolved={() => loadShiftData(false)} />
        {/if}
        <section class="rounded-2xl border bg-background p-5 shadow-sm">
            <div class="flex flex-col gap-3 sm:flex-row sm:items-center">
                <div class="flex size-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
                    <WalletCards class="size-5" />
                </div>
                <div class="flex-1">
                    <h2 class="text-lg font-semibold">Open a shift</h2>
                    <p class="text-sm text-muted-foreground">Count the drawer and select the physical terminal before accepting sales.</p>
                </div>
                <Button variant="outline" onclick={() => goto("/pos")} disabled={openShifts.length === 0}>
                    Go to POS
                </Button>
            </div>

            {#if loading}
                <div class="flex h-28 items-center justify-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
            {:else}
                <form class="mt-5 grid gap-4 md:grid-cols-[minmax(0,1.4fr)_minmax(0,0.7fr)_minmax(0,1fr)_auto] md:items-end" onsubmit={(event) => { event.preventDefault(); openShift(); }}>
                    <div class="space-y-2">
                        <Label for="shift-terminal">Available terminal</Label>
                        <Select.Root type="single" bind:value={selectedTerminalId}>
                            <Select.Trigger id="shift-terminal" class="h-11 w-full" aria-label="Available terminal">
                                <span data-slot="select-value">
                                    {#if selectedTerminalId}
                                        {@const selected = terminals.find((terminal) => String(terminal.id) === selectedTerminalId)}
                                        {selected?.name} ({selected?.code})
                                    {:else}
                                        No available terminal
                                    {/if}
                                </span>
                            </Select.Trigger>
                            <Select.Content>
                                {#each availableTerminals as terminal}
                                    <Select.Item value={String(terminal.id)}>{terminal.name} ({terminal.code})</Select.Item>
                                {/each}
                            </Select.Content>
                        </Select.Root>
                    </div>
                    <div class="space-y-2">
                        <Label for="opening-cash">Opening cash</Label>
                        <Input id="opening-cash" type="number" min="0" step="0.01" bind:value={openingCash} />
                    </div>
                    <div class="space-y-2">
                        <Label for="opening-notes">Opening notes <span class="font-normal text-muted-foreground">(optional)</span></Label>
                        <Input id="opening-notes" bind:value={openingNotes} placeholder="Drawer count verified" />
                    </div>
                    <Button type="submit" class="h-11" disabled={saving || !selectedTerminalId} aria-busy={saving}>
                        {#if saving}<Loader2 class="mr-2 size-4 animate-spin" />{:else}<Play class="mr-2 size-4" />{/if}
                        Open shift
                    </Button>
                </form>
            {/if}
        </section>

        <section class="space-y-3" aria-labelledby="open-shifts-heading">
            <div class="flex items-center justify-between">
                <div>
                    <h2 id="open-shifts-heading" class="font-semibold">Open shifts</h2>
                    <p class="text-sm text-muted-foreground">Each drawer counts only the sales its own cashier rings up.</p>
                </div>
                <Badge variant="outline">{openShifts.length} open</Badge>
            </div>

            {#if !loading && openShifts.length === 0}
                <div class="rounded-2xl border border-dashed bg-background p-8 text-center">
                    <LockKeyhole class="mx-auto mb-2 size-7 text-muted-foreground" />
                    <p class="font-medium">No open shift</p>
                    <p class="mt-1 text-sm text-muted-foreground">The POS cannot complete a sale until a shift is opened.</p>
                </div>
            {:else}
                <div class="grid gap-4 lg:grid-cols-2">
                    {#each openShifts as shift (shift.id)}
                        {@const terminal = terminalFor(shift.terminal_id)}
                        <article class="rounded-2xl border bg-background p-5 shadow-sm">
                            <div class="flex items-start gap-3">
                                <div class="flex size-10 items-center justify-center rounded-lg bg-green-500/10 text-green-700"><Monitor class="size-5" /></div>
                                <div class="min-w-0 flex-1">
                                    <div class="flex flex-wrap items-center gap-2">
                                        <h3 class="font-semibold">{terminal?.name ?? `Terminal ${shift.terminal_id}`}</h3>
                                        <Badge class="bg-green-600 text-white">Open</Badge>
                                    </div>
                                    <p class="text-xs text-muted-foreground">{terminal?.code}{shift.branch_name ? ` · ${shift.branch_name}` : ""} · Business date {shift.business_date}</p>
                                </div>
                            </div>
                            <dl class="mt-4 grid grid-cols-2 gap-3 rounded-xl bg-muted/40 p-3 text-sm">
                                <div><dt class="text-xs text-muted-foreground">Opened</dt><dd class="font-medium">{formatDateTime(shift.opened_at)}</dd></div>
                                <div><dt class="text-xs text-muted-foreground">Opening cash</dt><dd class="font-medium">{money(shift.opening_cash)}</dd></div>
                                <div><dt class="text-xs text-muted-foreground">Cashier</dt><dd class="font-medium break-words">{shift.cashier_name ?? `#${shift.cashier_membership_id}`}</dd></div>
                                <div><dt class="text-xs text-muted-foreground">Opened by</dt><dd class="font-medium break-words">{shift.opened_by_name ?? `#${shift.opened_by_membership_id}`}</dd></div>
                                {#if shift.drawer_payouts > 0}
                                    <div class="col-span-2"><dt class="text-xs text-muted-foreground">Paid out of this drawer</dt><dd class="font-medium">−{money(shift.drawer_payouts)} <span class="text-xs font-normal text-muted-foreground">· expenses, refunds and pay, taken off expected cash at close</span></dd></div>
                                {/if}
                            </dl>
                            {#if shift.notes}<p class="mt-3 text-sm text-muted-foreground">{shift.notes}</p>{/if}

                            {#if canClose}
                                <div class="mt-4 grid gap-3 sm:grid-cols-2">
                                    <div class="space-y-2">
                                        <Label for={`counted-cash-${shift.id}`}>Counted cash</Label>
                                        <Input id={`counted-cash-${shift.id}`} type="number" min="0" step="0.01" value={countedCash[shift.id] ?? ""} oninput={(event) => countedCash[shift.id] = event.currentTarget.value} />
                                    </div>
                                    <div class="space-y-2">
                                        <Label for={`close-notes-${shift.id}`}>Manager notes <span class="font-normal text-muted-foreground">(optional)</span></Label>
                                        <Input id={`close-notes-${shift.id}`} value={closeNotes[shift.id] ?? ""} oninput={(event) => closeNotes[shift.id] = event.currentTarget.value} />
                                    </div>
                                </div>
                                <Button class="mt-3 w-full" variant="outline" onclick={() => closeShift(shift)} disabled={closingShiftId !== null || !countedCash[shift.id]} aria-busy={closingShiftId === shift.id}>
                                    {#if closingShiftId === shift.id}<Loader2 class="mr-2 size-4 animate-spin" />{/if}
                                    Close with manager approval
                                </Button>
                            {:else}
                                <p class="mt-4 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-800">A manager or owner must verify the counted cash and close this shift.</p>
                            {/if}
                        </article>
                    {/each}
                </div>
            {/if}
        </section>

        <section class="rounded-2xl border bg-background shadow-sm" aria-labelledby="recent-shifts-heading">
            <div class="flex items-center gap-3 border-b px-5 py-4">
                <Store class="size-4 text-primary" />
                <div class="flex-1"><h2 id="recent-shifts-heading" class="font-semibold">Recent closed shifts</h2><p class="text-xs text-muted-foreground">The latest 20 closed shifts you can see.</p></div>
            </div>
            {#if closedShifts.length === 0}
                <p class="p-6 text-center text-sm text-muted-foreground">No closed shifts yet.</p>
            {:else}
                <div class="divide-y">
                    {#each closedShifts as shift (shift.id)}
                        {@const terminal = terminalFor(shift.terminal_id)}
                        <article class="grid gap-3 px-5 py-4 text-sm sm:grid-cols-[minmax(0,1.4fr)_repeat(4,minmax(0,0.7fr))] sm:items-center">
                            <div><p class="font-medium">{terminal?.name ?? `Terminal ${shift.terminal_id}`}</p><p class="text-xs text-muted-foreground">Closed {formatDateTime(shift.closed_at)}</p></div>
                            <div><p class="text-xs text-muted-foreground">Expected</p><p class="font-medium">{money(shift.expected_cash)}</p>{#if shift.drawer_payouts > 0}<p class="text-xs text-muted-foreground">after {money(shift.drawer_payouts)} payouts</p>{/if}</div>
                            <div><p class="text-xs text-muted-foreground">Counted</p><p class="font-medium">{money(shift.counted_cash)}</p></div>
                            <div><p class="text-xs text-muted-foreground">Variance</p><p class="font-medium {Number(shift.cash_variance) < 0 ? 'text-destructive' : ''}">{money(shift.cash_variance)}</p>{#if shift.reconciliation?.adjustment_count}<p class="text-xs text-muted-foreground">{money(shift.reconciliation.reconciled_cash_variance)} after {shift.reconciliation.adjustment_count} later {shift.reconciliation.adjustment_count === 1 ? "change" : "changes"}</p>{/if}</div>
                            <div><p class="text-xs text-muted-foreground">Approved by</p><p class="font-medium break-words">{shift.closed_by_name ?? (shift.closed_by_membership_id ? `#${shift.closed_by_membership_id}` : "—")}</p></div>
                        </article>
                    {/each}
                </div>
            {/if}
        </section>
    </main>
</div>
