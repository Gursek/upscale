<script lang="ts">
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import { auth } from "$lib/stores/auth";
    import { apiJson } from "$lib/api";
    import {
        loadOpenShifts, METHOD_LABELS, peso, periodLabel, shortDate,
        type OpenShift, type PayLine, type PayRun, type Terminal,
    } from "$lib/payroll";
    import AppQuickNav from "$lib/components/AppQuickNav.svelte";
    import PaymentSourcePicker from "$lib/components/PaymentSourcePicker.svelte";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import {
        ArrowLeft, Ban, Check, ChevronDown, ChevronRight, HandCoins, Loader2, Lock, Printer,
        RefreshCw, Trash2, Undo2, Wallet,
    } from "lucide-svelte";

    const runId = Number(page.params.id);

    let run = $state<PayRun | null>(null);
    let loading = $state(true);
    let busy = $state(false);
    let error = $state("");
    let message = $state("");
    let expanded = $state<Record<number, boolean>>({});

    let shifts = $state<OpenShift[]>([]);
    let terminals = $state<Terminal[]>([]);
    let payLine = $state<PayLine | null>(null);
    let payForm = $state({ paid_from: "separate" as "drawer" | "separate", method: "cash", shift: "" });
    let payError = $state("");

    let confirm = $state<"finalize" | "void" | "delete" | null>(null);
    let voidReason = $state("");

    let lines = $derived(run?.lines ?? []);
    let draft = $derived(run?.status === "draft");
    let deductionCols = $derived((run?.columns ?? []).filter((c) => c.kind === "deduction"));
    let earningCols = $derived((run?.columns ?? []).filter((c) => c.kind === "earning"));

    onMount(async () => {
        if (!localStorage.getItem("access_token")) {
            goto("/login");
            return;
        }
        await load();
    });

    async function load() {
        loading = true;
        try {
            run = await apiJson<PayRun>(`/payroll/runs/${runId}`);
        } catch (e: any) {
            error = e.message || "Could not load this pay run";
        } finally {
            loading = false;
        }
    }

    function flash(text: string) {
        message = text;
        setTimeout(() => (message = ""), 4000);
    }

    async function call(path: string, method = "POST", body?: unknown) {
        busy = true;
        error = "";
        try {
            const result = await apiJson<PayRun>(path, {
                method,
                body: body === undefined ? undefined : JSON.stringify(body),
            });
            run = result;
            return true;
        } catch (e: any) {
            error = e.message;
            return false;
        } finally {
            busy = false;
        }
    }

    async function updateLine(line: PayLine, fields: Record<string, unknown>) {
        await call(`/payroll/runs/${runId}/lines/${line.id}`, "PATCH", fields);
    }

    function onNumber(line: PayLine, field: string) {
        return (event: Event) => {
            const value = (event.currentTarget as HTMLInputElement).value;
            void updateLine(line, { [field]: value === "" ? "0" : value });
        };
    }

    function columnAmount(line: PayLine, id: number) {
        return line.components.find((c) => c.id === id);
    }

    async function finalize() {
        if (await call(`/payroll/runs/${runId}/finalize`)) flash("Pay run finalized and locked");
        confirm = null;
    }

    async function voidRun() {
        if (await call(`/payroll/runs/${runId}/void`, "POST", { reason: voidReason })) flash("Pay run voided");
        confirm = null;
    }

    async function deleteDraft() {
        busy = true;
        try {
            await apiJson(`/payroll/runs/${runId}`, { method: "DELETE" });
            goto("/payroll");
        } catch (e: any) {
            error = e.message;
        } finally {
            busy = false;
            confirm = null;
        }
    }

    async function openPay(line: PayLine) {
        payLine = line;
        payForm = { paid_from: "separate", method: "cash", shift: "" };
        payError = "";
        ({ shifts, terminals } = await loadOpenShifts());
    }

    async function recordPayment() {
        if (!payLine) return;
        payError = "";
        try {
            run = await apiJson<PayRun>(`/payroll/runs/${runId}/lines/${payLine.id}/pay`, {
                method: "POST",
                body: JSON.stringify({
                    paid_from: payForm.paid_from,
                    payment_method: payForm.method,
                    cashier_shift_id: payForm.paid_from === "drawer" ? Number(payForm.shift) || null : null,
                }),
            });
            flash(`${payLine.employee_name} marked as paid`);
            payLine = null;
        } catch (e: any) {
            payError = e.message;
        }
    }

    async function undoPayment(line: PayLine) {
        if (await call(`/payroll/runs/${runId}/lines/${line.id}/unpay`)) flash("Payment undone");
    }

    const STATUS_VARIANT = { draft: "secondary", finalized: "default", voided: "destructive" } as const;
</script>

<svelte:head><title>Pay run · UpScale POS</title></svelte:head>

<div class="min-h-screen bg-muted/30 print:bg-white">
    <header class="bg-background border-b px-4 py-3 flex items-center gap-3 sticky top-0 z-10 print:hidden">
        <Button variant="ghost" size="icon" aria-label="Back to payroll" onclick={() => goto("/payroll")}>
            <ArrowLeft class="size-4" />
        </Button>
        <h1 class="min-w-0 flex-1 truncate font-semibold text-sm">{run ? periodLabel(run) : "Pay run"}</h1>
        <AppQuickNav current="/payroll" />
    </header>

    {#if message}
        <div class="bg-green-500/10 text-green-700 text-sm px-4 py-2 text-center print:hidden" role="status">{message}</div>
    {/if}
    {#if error}
        <div class="bg-destructive/10 text-destructive text-sm px-4 py-2 text-center print:hidden" role="alert">{error}</div>
    {/if}

    {#if loading}
        <div class="flex justify-center h-40 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
    {:else if run}
        <div class="max-w-6xl mx-auto p-4 space-y-4 print:hidden">
            <section class="bg-background rounded-xl border p-4 flex flex-wrap items-center gap-4">
                <div class="flex-1 min-w-48">
                    <div class="flex items-center gap-2">
                        <Badge variant={STATUS_VARIANT[run.status]} class="capitalize">{run.status}</Badge>
                        {#if run.status === "finalized"}<Lock class="size-3.5 text-muted-foreground" />{/if}
                    </div>
                    <p class="text-xs text-muted-foreground mt-1">
                        {shortDate(run.period_start)} – {shortDate(run.period_end)} · pay date {shortDate(run.pay_date)}
                        · overtime ×{run.overtime_rate}
                        {#if run.finalized_by}· finalized by {run.finalized_by}{/if}
                        {#if run.void_reason}· voided: {run.void_reason}{/if}
                    </p>
                </div>
                <div class="text-right"><p class="text-xs text-muted-foreground">Gross</p><p class="font-semibold tabular-nums">{peso(run.total_gross)}</p></div>
                <div class="text-right"><p class="text-xs text-muted-foreground">Deductions</p><p class="font-semibold tabular-nums">{peso(run.total_deductions)}</p></div>
                <div class="text-right"><p class="text-xs text-muted-foreground">Net pay</p><p class="font-semibold tabular-nums text-lg">{peso(run.total_net)}</p></div>
            </section>

            <div class="flex flex-wrap gap-2">
                {#if draft}
                    <Button size="sm" disabled={busy} onclick={() => (confirm = "finalize")}>
                        <Lock class="size-4 mr-1" /> Finalize
                    </Button>
                    <Button size="sm" variant="outline" disabled={busy} onclick={() => call(`/payroll/runs/${runId}/refresh`)}>
                        <RefreshCw class="size-4 mr-1" /> Refresh employees & rates
                    </Button>
                    <Button size="sm" variant="ghost" class="text-destructive" disabled={busy} onclick={() => (confirm = "delete")}>
                        <Trash2 class="size-4 mr-1" /> Delete draft
                    </Button>
                {:else}
                    <Button size="sm" variant="outline" onclick={() => window.print()}>
                        <Printer class="size-4 mr-1" /> Print payslips
                    </Button>
                    {#if run.status === "finalized" && run.paid_count === 0}
                        <Button size="sm" variant="ghost" class="text-destructive" onclick={() => { voidReason = ""; confirm = "void"; }}>
                            <Ban class="size-4 mr-1" /> Void pay run
                        </Button>
                    {/if}
                {/if}
                {#if busy}<Loader2 class="size-4 animate-spin text-muted-foreground self-center" />{/if}
            </div>

            {#if draft}
                <p class="text-xs text-muted-foreground">
                    Enter days worked and overtime hours. Amounts recalculate as you go. Vale is deducted automatically.
                    Expand a row for allowances, other deductions and per-column overrides.
                </p>
            {/if}

            <div class="bg-background rounded-xl border overflow-x-auto">
                <table class="w-full text-sm">
                    <thead class="text-xs text-muted-foreground border-b">
                        <tr>
                            <th class="w-8"></th>
                            <th class="text-left font-medium px-2 py-2">Employee</th>
                            <th class="text-right font-medium px-2 py-2 w-24">Days</th>
                            <th class="text-right font-medium px-2 py-2 w-24">OT hrs</th>
                            <th class="text-right font-medium px-2 py-2">Gross</th>
                            <th class="text-right font-medium px-2 py-2">Deductions</th>
                            <th class="text-right font-medium px-2 py-2">Vale</th>
                            <th class="text-right font-medium px-2 py-2">Net</th>
                            <th class="px-2 py-2 w-28"></th>
                        </tr>
                    </thead>
                    <tbody>
                        {#each lines as line (line.id)}
                            <tr class="border-b last:border-0 align-middle">
                                <td class="pl-2">
                                    <button class="p-1 rounded hover:bg-muted" aria-label="Details for {line.employee_name}"
                                        aria-expanded={!!expanded[line.id]}
                                        onclick={() => (expanded[line.id] = !expanded[line.id])}>
                                        {#if expanded[line.id]}<ChevronDown class="size-4" />{:else}<ChevronRight class="size-4" />{/if}
                                    </button>
                                </td>
                                <td class="px-2 py-2">
                                    <p class="font-medium">{line.employee_name}</p>
                                    <p class="text-xs text-muted-foreground">{peso(line.daily_rate)}/day</p>
                                </td>
                                <td class="px-2 py-2 text-right">
                                    {#if draft}
                                        <Input type="number" min="0" max="31" step="0.5" class="h-8 text-right"
                                            aria-label="Days worked by {line.employee_name}"
                                            value={line.days_worked} onchange={onNumber(line, "days_worked")} />
                                    {:else}{line.days_worked}{/if}
                                </td>
                                <td class="px-2 py-2 text-right">
                                    {#if draft}
                                        <Input type="number" min="0" step="0.5" class="h-8 text-right"
                                            aria-label="Overtime hours for {line.employee_name}"
                                            value={line.overtime_hours} onchange={onNumber(line, "overtime_hours")} />
                                    {:else}{line.overtime_hours}{/if}
                                </td>
                                <td class="px-2 py-2 text-right tabular-nums">{peso(line.gross_pay)}</td>
                                <td class="px-2 py-2 text-right tabular-nums">{peso(line.total_deductions - line.advance_deduction)}</td>
                                <td class="px-2 py-2 text-right tabular-nums">{line.advance_deduction ? peso(line.advance_deduction) : "—"}</td>
                                <td class="px-2 py-2 text-right tabular-nums font-semibold {line.net_pay < 0 ? 'text-destructive' : ''}">{peso(line.net_pay)}</td>
                                <td class="px-2 py-2 text-right">
                                    {#if run.status === "finalized"}
                                        {#if line.paid_at}
                                            <Badge variant="secondary" class="text-[10px]"><Check class="size-3 mr-0.5" />Paid</Badge>
                                        {:else if line.net_pay > 0}
                                            <Button size="sm" variant="outline" class="h-8" onclick={() => openPay(line)}>
                                                <Wallet class="size-3.5 mr-1" /> Pay
                                            </Button>
                                        {/if}
                                    {/if}
                                </td>
                            </tr>
                            {#if expanded[line.id]}
                                <tr class="border-b bg-muted/30">
                                    <td></td>
                                    <td colspan="8" class="px-2 py-3">
                                        <div class="grid gap-4 md:grid-cols-3">
                                            <div class="space-y-1 text-xs">
                                                <p class="font-medium text-sm">Earnings</p>
                                                <p class="flex justify-between"><span>Basic ({line.days_worked} days)</span><span class="tabular-nums">{peso(line.basic_pay)}</span></p>
                                                <p class="flex justify-between"><span>Overtime ({line.overtime_hours} h)</span><span class="tabular-nums">{peso(line.overtime_pay)}</span></p>
                                                {#each earningCols as col}
                                                    {@const result = columnAmount(line, col.id)}
                                                    {#if result}
                                                        <div class="flex justify-between items-center gap-2">
                                                            <span>{col.name}{#if result.overridden} <span class="text-muted-foreground">(edited)</span>{/if}</span>
                                                            {#if draft}
                                                                <Input type="number" min="0" step="0.01" class="h-7 w-28 text-right text-xs"
                                                                    aria-label="{col.name} for {line.employee_name}" value={result.amount}
                                                                    onchange={(e) => updateLine(line, { overrides: { [col.id]: e.currentTarget.value } })} />
                                                            {:else}<span class="tabular-nums">{peso(result.amount)}</span>{/if}
                                                        </div>
                                                    {/if}
                                                {/each}
                                                {#if draft}
                                                    <div class="flex items-center gap-2 pt-1">
                                                        <Input placeholder="Other earnings note (e.g. holiday pay)" class="h-7 text-xs" maxlength={150}
                                                            value={line.other_earnings_note ?? ""}
                                                            onchange={(e) => updateLine(line, { other_earnings_note: e.currentTarget.value })} />
                                                        <Input type="number" min="0" step="0.01" class="h-7 w-28 text-right text-xs"
                                                            aria-label="Other earnings" value={line.other_earnings}
                                                            onchange={onNumber(line, "other_earnings")} />
                                                    </div>
                                                {:else if line.other_earnings}
                                                    <p class="flex justify-between"><span>{line.other_earnings_note || "Other earnings"}</span><span class="tabular-nums">{peso(line.other_earnings)}</span></p>
                                                {/if}
                                            </div>

                                            <div class="space-y-1 text-xs">
                                                <p class="font-medium text-sm">Deductions</p>
                                                {#each deductionCols as col}
                                                    {@const result = columnAmount(line, col.id)}
                                                    {#if result}
                                                        <div class="flex justify-between items-center gap-2">
                                                            <span>{col.name}{#if result.overridden} <span class="text-muted-foreground">(edited)</span>{/if}</span>
                                                            {#if draft}
                                                                <span class="flex items-center gap-1">
                                                                    {#if result.overridden}
                                                                        <button class="text-muted-foreground hover:text-foreground" aria-label="Use computed {col.name}"
                                                                            title="Use computed amount"
                                                                            onclick={() => updateLine(line, { overrides: { [col.id]: null } })}>
                                                                            <Undo2 class="size-3.5" />
                                                                        </button>
                                                                    {/if}
                                                                    <Input type="number" min="0" step="0.01" class="h-7 w-28 text-right text-xs"
                                                                        aria-label="{col.name} for {line.employee_name}" value={result.amount}
                                                                        onchange={(e) => updateLine(line, { overrides: { [col.id]: e.currentTarget.value } })} />
                                                                </span>
                                                            {:else}<span class="tabular-nums">{peso(result.amount)}</span>{/if}
                                                        </div>
                                                    {/if}
                                                {/each}
                                                {#if draft}
                                                    <div class="flex items-center gap-2 pt-1">
                                                        <Input placeholder="Other deduction note" class="h-7 text-xs" maxlength={150}
                                                            value={line.other_deductions_note ?? ""}
                                                            onchange={(e) => updateLine(line, { other_deductions_note: e.currentTarget.value })} />
                                                        <Input type="number" min="0" step="0.01" class="h-7 w-28 text-right text-xs"
                                                            aria-label="Other deductions" value={line.other_deductions}
                                                            onchange={onNumber(line, "other_deductions")} />
                                                    </div>
                                                {:else if line.other_deductions}
                                                    <p class="flex justify-between"><span>{line.other_deductions_note || "Other deductions"}</span><span class="tabular-nums">{peso(line.other_deductions)}</span></p>
                                                {/if}
                                            </div>

                                            <div class="space-y-1 text-xs">
                                                <p class="font-medium text-sm">Vale & payment</p>
                                                {#if draft}
                                                    <div class="flex justify-between items-center gap-2">
                                                        <span>Vale deduction{#if line.advance_overridden} <span class="text-muted-foreground">(edited)</span>{/if}</span>
                                                        <span class="flex items-center gap-1">
                                                            {#if line.advance_overridden}
                                                                <button class="text-muted-foreground hover:text-foreground" aria-label="Deduct vale automatically"
                                                                    title="Deduct automatically"
                                                                    onclick={() => updateLine(line, { advance_deduction: null })}>
                                                                    <Undo2 class="size-3.5" />
                                                                </button>
                                                            {/if}
                                                            <Input type="number" min="0" step="0.01" class="h-7 w-28 text-right text-xs"
                                                                aria-label="Vale deduction for {line.employee_name}" value={line.advance_deduction}
                                                                onchange={(e) => updateLine(line, { advance_deduction: e.currentTarget.value })} />
                                                        </span>
                                                    </div>
                                                    <p class="text-muted-foreground">Taxable income {peso(line.taxable_income)}</p>
                                                    <button class="text-destructive underline pt-2"
                                                        onclick={() => call(`/payroll/runs/${runId}/lines/${line.id}`, "DELETE")}>
                                                        Remove from this pay run
                                                    </button>
                                                {:else}
                                                    <p class="flex justify-between"><span>Vale deducted</span><span class="tabular-nums">{peso(line.advance_deduction)}</span></p>
                                                    <p class="flex justify-between"><span>Taxable income</span><span class="tabular-nums">{peso(line.taxable_income)}</span></p>
                                                    {#if line.paid_at}
                                                        <p class="pt-1">
                                                            Paid by {line.paid_by} ·
                                                            {line.paid_from === "drawer"
                                                                ? `cash drawer (shift #${line.cashier_shift_id})`
                                                                : METHOD_LABELS[line.payment_method ?? ""] ?? line.payment_method}
                                                        </p>
                                                        <button class="underline text-muted-foreground" onclick={() => undoPayment(line)}>Undo payment</button>
                                                    {/if}
                                                {/if}
                                            </div>
                                        </div>
                                    </td>
                                </tr>
                            {/if}
                        {:else}
                            <tr><td colspan="9" class="p-6 text-center text-muted-foreground">
                                No employees in this pay run. Add employees, then use "Refresh employees & rates".
                            </td></tr>
                        {/each}
                    </tbody>
                </table>
            </div>
        </div>

        <!-- Printable payslips -->
        {#if run.status !== "draft"}
            <div class="hidden print:block">
                {#each lines as line (line.id)}
                    <article class="break-inside-avoid border border-black p-4 mb-4 text-xs text-black">
                        <div class="flex justify-between mb-2">
                            <div>
                                <p class="font-bold text-sm">{$auth?.context.organization_name ?? ""}</p>
                                <p>PAYSLIP · {periodLabel(run)}</p>
                            </div>
                            <div class="text-right">
                                <p class="font-bold">{line.employee_name}</p>
                                <p>{line.position ?? ""}</p>
                            </div>
                        </div>
                        <div class="grid grid-cols-2 gap-6">
                            <div>
                                <p class="font-bold border-b border-black mb-1">Earnings</p>
                                <p class="flex justify-between"><span>Basic: {line.days_worked} days × {peso(line.daily_rate)}</span><span>{peso(line.basic_pay)}</span></p>
                                {#if line.overtime_pay}<p class="flex justify-between"><span>Overtime {line.overtime_hours} h</span><span>{peso(line.overtime_pay)}</span></p>{/if}
                                {#each line.components.filter((c) => c.kind === "earning" && c.amount) as c}
                                    <p class="flex justify-between"><span>{c.name}</span><span>{peso(c.amount)}</span></p>
                                {/each}
                                {#if line.other_earnings}<p class="flex justify-between"><span>{line.other_earnings_note || "Other earnings"}</span><span>{peso(line.other_earnings)}</span></p>{/if}
                                <p class="flex justify-between font-bold border-t border-black mt-1"><span>Gross pay</span><span>{peso(line.gross_pay)}</span></p>
                            </div>
                            <div>
                                <p class="font-bold border-b border-black mb-1">Deductions</p>
                                {#each line.components.filter((c) => c.kind === "deduction" && c.amount) as c}
                                    <p class="flex justify-between"><span>{c.name}</span><span>{peso(c.amount)}</span></p>
                                {/each}
                                {#if line.other_deductions}<p class="flex justify-between"><span>{line.other_deductions_note || "Other deductions"}</span><span>{peso(line.other_deductions)}</span></p>{/if}
                                {#if line.advance_deduction}<p class="flex justify-between"><span>Vale</span><span>{peso(line.advance_deduction)}</span></p>{/if}
                                <p class="flex justify-between font-bold border-t border-black mt-1"><span>Total deductions</span><span>{peso(line.total_deductions)}</span></p>
                            </div>
                        </div>
                        <p class="flex justify-between font-bold text-sm mt-3 border-t-2 border-black pt-1"><span>NET PAY</span><span>{peso(line.net_pay)}</span></p>
                        <p class="mt-6">Received by: ______________________ Date: __________</p>
                    </article>
                {/each}
            </div>
        {/if}
    {/if}
</div>

<Dialog.Root open={payLine !== null} onOpenChange={(open) => { if (!open) payLine = null; }}>
    <Dialog.Content class="sm:max-w-md">
        <Dialog.Header>
            <Dialog.Title>Pay {payLine?.employee_name}</Dialog.Title>
            <Dialog.Description>Net pay {peso(payLine?.net_pay)}</Dialog.Description>
        </Dialog.Header>
        <PaymentSourcePicker
            bind:paidFrom={payForm.paid_from}
            bind:method={payForm.method}
            bind:shiftId={payForm.shift}
            {shifts}
            {terminals}
            branchId={run?.branch_id ?? null}
        />
        {#if payError}<p class="text-sm text-destructive" role="alert">{payError}</p>{/if}
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (payLine = null)}>Cancel</Button>
            <Button onclick={recordPayment} disabled={payForm.paid_from === "drawer" && !payForm.shift}>
                <HandCoins class="size-4 mr-1" /> Mark as paid
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root open={confirm !== null} onOpenChange={(open) => { if (!open) confirm = null; }}>
    <Dialog.Content class="sm:max-w-sm">
        {#if confirm === "finalize"}
            <Dialog.Header>
                <Dialog.Title>Finalize this pay run?</Dialog.Title>
                <Dialog.Description>
                    Amounts are locked and vale balances are updated. Employees with no pay are left out.
                    To change it afterwards you'd void it and start again.
                </Dialog.Description>
            </Dialog.Header>
            <Dialog.Footer>
                <Button variant="outline" onclick={() => (confirm = null)}>Cancel</Button>
                <Button onclick={finalize} disabled={busy}><Lock class="size-4 mr-1" /> Finalize</Button>
            </Dialog.Footer>
        {:else if confirm === "void"}
            <Dialog.Header>
                <Dialog.Title>Void this pay run?</Dialog.Title>
                <Dialog.Description>It stays on record as voided. Vale it deducted becomes outstanding again.</Dialog.Description>
            </Dialog.Header>
            <Label for="void-run-reason" class="sr-only">Reason</Label>
            <Input id="void-run-reason" placeholder="Reason (required)" bind:value={voidReason} />
            <Dialog.Footer>
                <Button variant="outline" onclick={() => (confirm = null)}>Cancel</Button>
                <Button variant="destructive" disabled={!voidReason.trim() || busy} onclick={voidRun}>Void</Button>
            </Dialog.Footer>
        {:else if confirm === "delete"}
            <Dialog.Header>
                <Dialog.Title>Delete this draft?</Dialog.Title>
                <Dialog.Description>The days and amounts you entered for this cutoff are discarded. Nothing was paid yet.</Dialog.Description>
            </Dialog.Header>
            <Dialog.Footer>
                <Button variant="outline" onclick={() => (confirm = null)}>Cancel</Button>
                <Button variant="destructive" disabled={busy} onclick={deleteDraft}>Delete draft</Button>
            </Dialog.Footer>
        {/if}
    </Dialog.Content>
</Dialog.Root>
