<script lang="ts">
    import { onMount } from "svelte";
    import { apiJson } from "$lib/api";
    import {
        loadOpenShifts, METHOD_LABELS, peso, selectClass, shortDate,
        type Advance, type Employee, type OpenShift, type Terminal,
    } from "$lib/payroll";
    import PaymentSourcePicker from "$lib/components/PaymentSourcePicker.svelte";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Ban, HandCoins, Loader2 } from "lucide-svelte";

    let advances = $state<Advance[]>([]);
    let employees = $state<Employee[]>([]);
    let shifts = $state<OpenShift[]>([]);
    let terminals = $state<Terminal[]>([]);
    let loading = $state(true);
    let error = $state("");
    let message = $state("");

    let dialogOpen = $state(false);
    let saving = $state(false);
    let formError = $state("");
    let form = $state(blank());

    let voiding = $state<Advance | null>(null);
    let voidReason = $state("");
    let voidError = $state("");

    function blank() {
        return {
            employee_id: "",
            amount: "",
            advance_date: "",
            notes: "",
            paid_from: "separate" as "drawer" | "separate",
            payment_method: "cash",
            cashier_shift_id: "",
        };
    }

    let withBalance = $derived(employees.filter((e) => e.outstanding_advance > 0));
    let selectedEmployee = $derived(employees.find((e) => String(e.id) === form.employee_id));

    onMount(load);

    async function load() {
        loading = true;
        try {
            [advances, employees] = await Promise.all([
                apiJson<Advance[]>("/payroll/advances"),
                apiJson<Employee[]>("/payroll/employees"),
            ]);
        } catch (e: any) {
            error = e.message || "Could not load vale";
        } finally {
            loading = false;
        }
    }

    async function openNew() {
        form = blank();
        formError = "";
        dialogOpen = true;
        ({ shifts, terminals } = await loadOpenShifts());
    }

    async function save() {
        saving = true;
        formError = "";
        try {
            await apiJson("/payroll/advances", {
                method: "POST",
                body: JSON.stringify({
                    ...form,
                    employee_id: Number(form.employee_id),
                    advance_date: form.advance_date || null,
                    cashier_shift_id: form.paid_from === "drawer" ? Number(form.cashier_shift_id) || null : null,
                }),
            });
            dialogOpen = false;
            message = "Vale recorded. It will be deducted on the next pay run.";
            setTimeout(() => (message = ""), 4000);
            await load();
        } catch (e: any) {
            formError = e.message;
        } finally {
            saving = false;
        }
    }

    async function confirmVoid() {
        if (!voiding) return;
        voidError = "";
        try {
            await apiJson(`/payroll/advances/${voiding.id}/void`, {
                method: "POST",
                body: JSON.stringify({ reason: voidReason }),
            });
            voiding = null;
            await load();
        } catch (e: any) {
            voidError = e.message;
        }
    }
</script>

<div class="space-y-3">
    {#if withBalance.length}
        <div class="bg-background rounded-xl border p-4">
            <p class="text-xs text-muted-foreground mb-2">Outstanding vale (deducted automatically on the next pay run)</p>
            <div class="flex flex-wrap gap-2">
                {#each withBalance as e}
                    <Badge variant="secondary" class="font-normal">{e.full_name}: {peso(e.outstanding_advance)}</Badge>
                {/each}
            </div>
        </div>
    {/if}

    <div class="flex items-center justify-between">
        <p class="text-sm text-muted-foreground">Cash advances given to employees.</p>
        <Button size="sm" onclick={openNew} disabled={!employees.length}>
            <HandCoins class="size-4 mr-1" /> Give vale
        </Button>
    </div>

    {#if message}<p class="text-sm text-green-700" role="status">{message}</p>{/if}
    {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}

    {#if loading}
        <div class="flex justify-center h-32 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
    {:else if advances.length === 0}
        <div class="bg-background rounded-xl border p-8 text-center text-sm text-muted-foreground">No vale recorded.</div>
    {:else}
        <ul class="space-y-2">
            {#each advances as a (a.id)}
                <li class="bg-background rounded-xl border p-4 flex items-center gap-4 {a.status === 'voided' ? 'opacity-60 border-dashed' : ''}">
                    <div class="flex-1 min-w-0">
                        <p class="font-medium text-sm {a.status === 'voided' ? 'line-through' : ''}">{a.employee_name}</p>
                        <p class="text-xs text-muted-foreground">
                            {shortDate(a.advance_date)}
                            · {a.paid_from === "drawer" ? `drawer (shift #${a.cashier_shift_id})` : METHOD_LABELS[a.payment_method] ?? a.payment_method}
                            {#if a.notes}· {a.notes}{/if}
                            {#if a.status === "voided"}· voided: {a.void_reason}{/if}
                        </p>
                    </div>
                    <span class="font-semibold text-sm tabular-nums">{peso(a.amount)}</span>
                    {#if a.status === "active"}
                        <Button variant="ghost" size="icon" aria-label="Void vale"
                            onclick={() => { voiding = a; voidReason = ""; voidError = ""; }}>
                            <Ban class="size-4" />
                        </Button>
                    {/if}
                </li>
            {/each}
        </ul>
    {/if}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="sm:max-w-md">
        <Dialog.Header>
            <Dialog.Title>Give vale</Dialog.Title>
            <Dialog.Description>Recorded now, deducted from the employee's next pay run.</Dialog.Description>
        </Dialog.Header>
        <div class="space-y-4 py-2">
            <div class="space-y-1">
                <Label for="vale-employee">Employee</Label>
                <select id="vale-employee" class={selectClass} bind:value={form.employee_id}>
                    <option value="">Choose…</option>
                    {#each employees.filter((e) => e.status === "active") as e}
                        <option value={String(e.id)}>{e.full_name}</option>
                    {/each}
                </select>
                {#if selectedEmployee?.outstanding_advance}
                    <p class="text-xs text-muted-foreground">Already owes {peso(selectedEmployee.outstanding_advance)}</p>
                {/if}
            </div>
            <div class="grid grid-cols-2 gap-3">
                <div class="space-y-1">
                    <Label for="vale-amount">Amount (₱)</Label>
                    <Input id="vale-amount" type="number" min="0" step="0.01" bind:value={form.amount} />
                </div>
                <div class="space-y-1">
                    <Label for="vale-date">Date</Label>
                    <Input id="vale-date" type="date" bind:value={form.advance_date} />
                </div>
            </div>
            <div class="space-y-1">
                <Label for="vale-notes">Note <span class="text-muted-foreground">(optional)</span></Label>
                <Input id="vale-notes" maxlength={500} bind:value={form.notes} />
            </div>
            <div class="space-y-1">
                <span class="text-sm font-medium">Paid from</span>
                <PaymentSourcePicker
                    bind:paidFrom={form.paid_from}
                    bind:method={form.payment_method}
                    bind:shiftId={form.cashier_shift_id}
                    {shifts}
                    {terminals}
                    branchId={selectedEmployee?.branch_id ?? null}
                />
            </div>
            {#if formError}<p class="text-sm text-destructive" role="alert">{formError}</p>{/if}
        </div>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (dialogOpen = false)}>Cancel</Button>
            <Button onclick={save} disabled={saving || !form.employee_id || !(Number(form.amount) > 0)}>
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                Record vale
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root open={voiding !== null} onOpenChange={(open) => { if (!open) voiding = null; }}>
    <Dialog.Content class="sm:max-w-sm">
        <Dialog.Header>
            <Dialog.Title>Void vale</Dialog.Title>
            <Dialog.Description>
                {voiding?.employee_name}, {peso(voiding?.amount)}. Not possible once part of it was deducted from a finalized pay run.
            </Dialog.Description>
        </Dialog.Header>
        <Input placeholder="Reason (required)" bind:value={voidReason} />
        {#if voidError}<p class="text-sm text-destructive" role="alert">{voidError}</p>{/if}
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (voiding = null)}>Cancel</Button>
            <Button variant="destructive" disabled={!voidReason.trim()} onclick={confirmVoid}>Void</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
