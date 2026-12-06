<script lang="ts">
    import { apiJson } from "$lib/api";
    import { loadOpenShifts, peso, type OpenShift, type Terminal } from "$lib/payroll";
    import PaymentSourcePicker from "$lib/components/PaymentSourcePicker.svelte";
    import TerminalSelect from "$lib/components/TerminalSelect.svelte";
    import { needsTerminalPick, rememberTerminal, terminalPayload, terminalState } from "$lib/terminals";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Loader2, Undo2 } from "lucide-svelte";

    /** Return some or all items of a sale, with a numbered return slip. */
    let {
        open = $bindable(false),
        invoice,
        onDone,
    }: { open?: boolean; invoice: any; onDone: (returned: any) => void } = $props();

    type LineState = { qty: string; restock: boolean };
    let lines = $state<Record<number, LineState>>({});
    let reason = $state("");
    let paidFrom = $state<"drawer" | "separate">("drawer");
    let method = $state("cash");
    let shiftId = $state("");
    let terminalId = $state("");
    let shifts = $state<OpenShift[]>([]);
    let terminals = $state<Terminal[]>([]);
    let saving = $state(false);
    let error = $state("");

    $effect(() => {
        if (!open || !invoice) return;
        lines = Object.fromEntries(
            invoice.items.map((item: any) => [item.id, { qty: "", restock: true }])
        );
        reason = "";
        error = "";
        shiftId = "";
        void loadOpenShifts().then((data) => {
            shifts = data.shifts;
            terminals = data.terminals;
            const usable = shifts.filter((s) => s.branch_id === invoice.branch_id);
            paidFrom = usable.length ? "drawer" : "separate";
            if (usable.length === 1) shiftId = String(usable[0].id);
        });
    });

    function remaining(item: any) {
        return Math.round((Number(item.quantity) - Number(item.returned_quantity ?? 0)) * 1000) / 1000;
    }

    let chosen = $derived(
        (invoice?.items ?? [])
            .map((item: any) => ({ item, qty: Number(lines[item.id]?.qty || 0) }))
            .filter((row: any) => row.qty > 0)
    );
    let overLimit = $derived(chosen.some((row: any) => row.qty > remaining(row.item) + 1e-9));
    let paidRatio = $derived(invoice && Number(invoice.subtotal) > 0
        ? Number(invoice.total_amount) / Number(invoice.subtotal) : 0);
    let estimate = $derived(
        chosen.reduce(
            (sum: number, row: any) =>
                sum + (Number(row.item.line_total) * row.qty) / Number(row.item.quantity) * paidRatio,
            0
        )
    );
    let multiTerminal = $derived(needsTerminalPick($terminalState.terminals));
    let ready = $derived(
        chosen.every((row: any) => lines[row.item.id]) && chosen.length > 0 && !overLimit && reason.trim() !== "" &&
        (paidFrom === "drawer" ? shiftId !== "" : !(multiTerminal && !terminalId))
    );

    async function submit() {
        saving = true;
        error = "";
        try {
            const body: Record<string, unknown> = {
                invoice_id: invoice.id,
                reason: reason.trim(),
                paid_from: paidFrom,
                lines: chosen.map((row: any) => ({
                    invoice_item_id: row.item.id,
                    quantity: row.qty,
                    restock: lines[row.item.id].restock,
                })),
            };
            if (paidFrom === "drawer") body.cashier_shift_id = Number(shiftId);
            else Object.assign(body, { payment_method: method }, terminalPayload(terminalId));
            const returned = await apiJson<any>("/returns/", { method: "POST", body: JSON.stringify(body) });
            if (paidFrom === "separate") rememberTerminal(terminalId);
            open = false;
            // Printing is a click in the invoice view: a tab opened after this
            // request would be blocked as a popup.
            onDone(returned);
        } catch (e: any) {
            error = e.message || "Could not record the return";
        } finally {
            saving = false;
        }
    }
</script>

<Dialog.Root bind:open>
    <Dialog.Content class="sm:max-w-lg max-h-[92vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>Return items</Dialog.Title>
            <Dialog.Description>
                Invoice {invoice?.display_invoice_number ?? invoice?.invoice_number}. A numbered return slip is issued and
                the refund is what the customer paid for those items, after any discount.
            </Dialog.Description>
        </Dialog.Header>

        {#if invoice}
            <div class="space-y-4 py-2">
                <div class="space-y-3">
                    {#each invoice.items as item (item.id)}
                        {@const left = remaining(item)}
                        <div class="rounded-lg border p-3 space-y-2 {left <= 0 ? 'opacity-50' : ''}">
                            <div class="flex justify-between gap-3 text-sm">
                                <div>
                                    <p class="font-medium">{item.description}</p>
                                    <p class="text-xs text-muted-foreground">
                                        Sold {item.quantity} · {left > 0 ? `${left} can be returned` : "all returned"}
                                    </p>
                                </div>
                                <span class="shrink-0">{peso(item.line_total)}</span>
                            </div>
                            {#if left > 0 && lines[item.id]}
                                <div class="flex items-center gap-3">
                                    <Input
                                        type="number" min="0" max={left} step="0.001" class="w-28"
                                        placeholder="Qty" aria-label="Quantity to return of {item.description}"
                                        bind:value={lines[item.id].qty}
                                    />
                                    <button type="button" class="text-xs underline text-muted-foreground"
                                        onclick={() => (lines[item.id].qty = String(left))}>All</button>
                                    <label class="flex items-center gap-2 text-sm ml-auto">
                                        <input type="checkbox" class="size-4" bind:checked={lines[item.id].restock} />
                                        Put back in stock
                                    </label>
                                </div>
                                {#if Number(lines[item.id].qty) > left}
                                    <p class="text-xs text-destructive">At most {left} can be returned.</p>
                                {:else if Number(lines[item.id].qty) > 0 && !lines[item.id].restock}
                                    <p class="text-xs text-muted-foreground">Written off as spoiled or damaged; stock stays as it is.</p>
                                {/if}
                            {/if}
                        </div>
                    {/each}
                </div>

                <div class="space-y-1">
                    <Label for="return-reason">Reason</Label>
                    <Input id="return-reason" maxlength={255} placeholder="e.g. Spoiled, wrong cut" bind:value={reason} />
                </div>

                <div class="space-y-1">
                    <Label>Refund paid from</Label>
                    <PaymentSourcePicker bind:paidFrom bind:method bind:shiftId {shifts} {terminals} branchId={invoice.branch_id} />
                    {#if paidFrom === "separate"}
                        <TerminalSelect id="return-terminal" bind:value={terminalId} />
                        <p class="text-xs text-muted-foreground">The return slip is numbered on this terminal.</p>
                    {/if}
                </div>

                <div class="flex justify-between font-semibold border-t pt-3">
                    <span>Refund</span>
                    <span class="tabular-nums">{peso(estimate)}</span>
                </div>

                {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}
            </div>
        {/if}

        <Dialog.Footer>
            <Button variant="outline" onclick={() => (open = false)}>Cancel</Button>
            <Button onclick={submit} disabled={!ready || saving}>
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{:else}<Undo2 class="size-4 mr-1" />{/if}
                Record return
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
