<script lang="ts">
    import { peso } from "$lib/format";
    import { onMount } from "svelte";
    import { apiFetch, apiJson, apiJsonShared } from "$lib/api";
    import { refreshNotifications } from "$lib/stores/notifications";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Badge } from "$lib/components/ui/badge";
    import * as Select from "$lib/components/ui/select";
    import { CloudAlert, Loader2 } from "lucide-svelte";

    type Terminal = { id: number; branch_id: number; code: string; name: string };
    type LateSale = {
        id: number;
        refusal_code: "CASHIER_SHIFT_CLOSED" | "TERMINAL_DAY_CLOSED" | "SALE_REFUSED";
        refusal_detail: string | null;
        branch_id: number;
        terminal_id: number;
        terminal_code: string | null;
        cashier_shift_id: number;
        cashier_shift_status: "open" | "closed" | null;
        cashier_name: string | null;
        rung_up_at: string;
        submitted_at: string;
        items: { product_id: number; name: string; unit: string | null; quantity: number }[];
        estimated_total: number;
    };

    let { terminals = [], onresolved = () => {} }: {
        terminals?: Terminal[];
        onresolved?: () => void;
    } = $props();

    let sales = $state<LateSale[]>([]);
    let loading = $state(true);
    let busyId = $state<number | null>(null);
    let message = $state("");
    let errors = $state<Record<number, string>>({});
    let targetTerminal = $state<Record<number, string>>({});
    let discarding = $state<Record<number, boolean>>({});
    let reasons = $state<Record<number, string>>({});

    onMount(load);

    async function load() {
        loading = true;
        try {
            sales = await apiJsonShared<LateSale[]>("/late-sales/");
        } catch (e: any) {
            message = e.message || "Couldn't load late sales";
        } finally {
            loading = false;
        }
    }

    function when(value: string) {
        return new Intl.DateTimeFormat("en-PH", {
            timeZone: "Asia/Manila", month: "short", day: "numeric",
            hour: "numeric", minute: "2-digit",
        }).format(new Date(value));
    }

    function money(value: number) {
        return peso(value);
    }

    function why(sale: LateSale) {
        if (sale.refusal_code === "SALE_REFUSED") return `Refused: ${sale.refusal_detail ?? "the server couldn't accept it"}`;
        return sale.refusal_code === "TERMINAL_DAY_CLOSED"
            ? `Arrived after ${sale.terminal_code}'s Z-Reading`
            : `Arrived after shift #${sale.cashier_shift_id} closed`;
    }

    // A refused sale on a still-open shift just joins that shift; a late one
    // waits for the shift's final drawer count.
    function waitsForShiftClose(sale: LateSale) {
        return sale.cashier_shift_status === "open" && sale.refusal_code !== "SALE_REFUSED";
    }

    function otherTerminals(sale: LateSale) {
        return terminals.filter((t) => t.branch_id === sale.branch_id && t.id !== sale.terminal_id);
    }

    async function send(sale: LateSale, action: "record" | "discard", body: Record<string, any>) {
        busyId = sale.id;
        errors = { ...errors, [sale.id]: "" };
        try {
            const response = await apiFetch(`/late-sales/${sale.id}/${action}`, {
                method: "POST",
                body: JSON.stringify(body),
            });
            const data = await response.json();
            if (!response.ok) {
                if (data.code === "TERMINAL_DAY_CLOSED" && !targetTerminal[sale.id]) {
                    const first = otherTerminals(sale)[0];
                    if (first) targetTerminal = { ...targetTerminal, [sale.id]: String(first.id) };
                }
                throw new Error(data.error || "Couldn't update the sale");
            }
            message = action === "record"
                ? `Recorded as invoice ${data.invoice.terminal_code} ${data.invoice.display_invoice_number}. Shift #${sale.cashier_shift_id}'s drawer now includes it.`
                : "Sale discarded.";
            refreshNotifications();
            setTimeout(() => message = "", 6000);
            await load();
            onresolved();
        } catch (e: any) {
            errors = { ...errors, [sale.id]: e.message };
        } finally {
            busyId = null;
        }
    }

    function record(sale: LateSale) {
        const chosen = targetTerminal[sale.id];
        void send(sale, "record", chosen ? { terminal_id: Number(chosen) } : {});
    }

    function discard(sale: LateSale) {
        void send(sale, "discard", { reason: (reasons[sale.id] ?? "").trim() });
    }
</script>

{#if loading}
    <div class="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 class="size-4 animate-spin" /> Checking for late sales…</div>
{:else if sales.length || message}
    <section class="rounded-2xl border border-amber-500/40 bg-background shadow-sm" aria-labelledby="late-sales-heading">
        <div class="flex items-start gap-3 border-b px-5 py-4">
            <CloudAlert class="mt-0.5 size-5 text-amber-700" />
            <div class="flex-1">
                <h2 id="late-sales-heading" class="font-semibold">Sales waiting for a manager</h2>
                <p class="text-sm text-muted-foreground">
                    Sales rung up offline that couldn't sync: they arrived after their shift or terminal day had closed, or the server refused them (for example, stock ran out). The customer has paid; fix the cause if needed and record each one so stock and the drawer are right, or discard it with a reason.
                </p>
            </div>
            <Badge variant="outline">{sales.length} waiting</Badge>
        </div>
        {#if message}<p class="border-b bg-green-500/10 px-5 py-2 text-sm text-green-700" role="status">{message}</p>{/if}
        <div class="divide-y">
            {#each sales as sale (sale.id)}
                {@const choices = otherTerminals(sale)}
                <article class="space-y-3 px-5 py-4 text-sm">
                    <div class="flex flex-wrap items-baseline justify-between gap-2">
                        <div>
                            <p class="font-medium">{sale.terminal_code} · rung up {when(sale.rung_up_at)} by {sale.cashier_name ?? "a cashier"}</p>
                            <p class="text-xs text-muted-foreground">{why(sale)} · received {when(sale.submitted_at)}</p>
                        </div>
                        <p class="font-semibold">{money(sale.estimated_total)} <span class="text-xs font-normal text-muted-foreground">at today's prices</span></p>
                    </div>
                    <ul class="text-muted-foreground">
                        {#each sale.items as item}
                            <li>{item.name} × {item.quantity}{item.unit ? ` ${item.unit}` : ""}</li>
                        {/each}
                    </ul>

                    {#if waitsForShiftClose(sale)}
                        <p class="rounded-lg bg-amber-500/10 px-3 py-2 text-amber-800">Shift #{sale.cashier_shift_id} is still open. Close it first so its drawer count is final, then record this sale.</p>
                    {/if}

                    {#if discarding[sale.id]}
                        <div class="flex flex-col gap-2 sm:flex-row">
                            <Input placeholder="Why is this sale being discarded?" value={reasons[sale.id] ?? ""} oninput={(e) => reasons = { ...reasons, [sale.id]: e.currentTarget.value }} aria-label="Reason for discarding" />
                            <Button variant="destructive" onclick={() => discard(sale)} disabled={busyId !== null || !(reasons[sale.id] ?? "").trim()}>Discard sale</Button>
                            <Button variant="ghost" onclick={() => discarding = { ...discarding, [sale.id]: false }}>Cancel</Button>
                        </div>
                    {:else}
                        <div class="flex flex-col gap-2 sm:flex-row sm:items-center">
                            {#if sale.refusal_code === "TERMINAL_DAY_CLOSED" || targetTerminal[sale.id]}
                                <Select.Root type="single" value={targetTerminal[sale.id] ?? ""} onValueChange={(v) => targetTerminal = { ...targetTerminal, [sale.id]: v }}>
                                    <Select.Trigger class="sm:w-64" aria-label="Terminal to record the sale on">
                                        <span data-slot="select-value">
                                            {#if targetTerminal[sale.id]}
                                                Record on {terminals.find((t) => String(t.id) === targetTerminal[sale.id])?.code}
                                            {:else}
                                                Choose an open terminal
                                            {/if}
                                        </span>
                                    </Select.Trigger>
                                    <Select.Content>
                                        {#each choices as terminal}
                                            <Select.Item value={String(terminal.id)}>{terminal.code} · {terminal.name}</Select.Item>
                                        {/each}
                                    </Select.Content>
                                </Select.Root>
                            {/if}
                            <Button onclick={() => record(sale)} disabled={busyId !== null || waitsForShiftClose(sale) || (sale.refusal_code === "TERMINAL_DAY_CLOSED" && !targetTerminal[sale.id])}>
                                {#if busyId === sale.id}<Loader2 class="mr-2 size-4 animate-spin" />{/if}
                                Record late
                            </Button>
                            <Button variant="outline" onclick={() => discarding = { ...discarding, [sale.id]: true }} disabled={busyId !== null}>Discard…</Button>
                        </div>
                    {/if}
                    {#if errors[sale.id]}<p class="text-destructive" role="alert">{errors[sale.id]}</p>{/if}
                </article>
            {/each}
        </div>
    </section>
{/if}
