<script lang="ts">
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import BranchSelect from "$lib/components/BranchSelect.svelte";
    import {
        branchName, branchPayload, branchState, loadBranches, needsBranchPick, rememberBranch,
    } from "$lib/branches";
    import { apiFetch, apiJson } from "$lib/api";
    import { peso, periodLabel, selectClass, shortDate, type PayRun } from "$lib/payroll";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import { CalendarPlus, ChevronRight, Loader2 } from "lucide-svelte";

    let runs = $state<PayRun[]>([]);
    let loading = $state(true);
    let error = $state("");

    let dialogOpen = $state(false);
    let saving = $state(false);
    let formError = $state("");
    let existingRunId = $state<number | null>(null);

    function defaultPeriod() {
        const now = new Date();
        const month = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
        return { month, cutoff: now.getDate() <= 15 ? "1" : "2", overtime_rate: "1.25" };
    }
    let form = $state(defaultPeriod());
    let runBranch = $state("");
    let multiBranch = $derived(needsBranchPick($branchState));

    onMount(() => {
        void loadBranches();
        void load();
    });

    async function load() {
        loading = true;
        try {
            runs = await apiJson<PayRun[]>("/payroll/runs");
        } catch (e: any) {
            error = e.message || "Could not load pay runs";
        } finally {
            loading = false;
        }
    }

    function openNew() {
        form = defaultPeriod();
        formError = "";
        existingRunId = null;
        dialogOpen = true;
    }

    async function create() {
        const [year, month] = form.month.split("-").map(Number);
        saving = true;
        formError = "";
        existingRunId = null;
        try {
            const response = await apiFetch("/payroll/runs", {
                method: "POST",
                body: JSON.stringify({
                    year,
                    month,
                    cutoff: Number(form.cutoff),
                    overtime_rate: form.overtime_rate,
                    branch_id: branchPayload(runBranch),
                }),
            });
            const data = await response.json();
            if (!response.ok) {
                formError = data.error || "Could not start the pay run";
                existingRunId = data.pay_run_id ?? null;
                return;
            }
            rememberBranch(runBranch);
            dialogOpen = false;
            goto(`/payroll/runs/${data.id}`);
        } finally {
            saving = false;
        }
    }

    const STATUS_VARIANT = { draft: "secondary", finalized: "default", voided: "destructive" } as const;
</script>

<div class="space-y-3">
    <div class="flex items-center justify-between">
        <p class="text-sm text-muted-foreground">Semi-monthly: 1st–15th and 16th–end of month.</p>
        <Button size="sm" onclick={openNew}><CalendarPlus class="size-4 mr-1" /> New pay run</Button>
    </div>

    {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}

    {#if loading}
        <div class="flex justify-center h-32 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
    {:else if runs.length === 0}
        <div class="bg-background rounded-xl border p-8 text-center text-sm text-muted-foreground space-y-2">
            <p>No pay runs yet.</p>
            <p>Add employees and columns first, then start a pay run for the cutoff.</p>
        </div>
    {:else}
        <ul class="space-y-2">
            {#each runs as run (run.id)}
                <li>
                    <a
                        href="/payroll/runs/{run.id}"
                        class="bg-background rounded-xl border p-4 flex items-center gap-4 hover:bg-muted/50 transition-colors
                            {run.status === 'voided' ? 'opacity-60 border-dashed' : ''}"
                    >
                        <div class="flex-1 min-w-0">
                            <p class="font-medium text-sm">
                                {periodLabel(run)}
                                {#if multiBranch}<span class="text-xs font-normal text-muted-foreground">· {branchName($branchState, run.branch_id)}</span>{/if}
                            </p>
                            <p class="text-xs text-muted-foreground">
                                {run.employee_count} employee{run.employee_count === 1 ? "" : "s"}
                                · pay date {shortDate(run.pay_date)}
                                {#if run.status === "finalized"}· {run.paid_count}/{run.employee_count} paid{/if}
                            </p>
                        </div>
                        <div class="text-right">
                            <p class="font-semibold text-sm tabular-nums">{peso(run.total_net)}</p>
                            <p class="text-xs text-muted-foreground">net pay</p>
                        </div>
                        <Badge variant={STATUS_VARIANT[run.status]} class="capitalize">{run.status}</Badge>
                        <ChevronRight class="size-4 text-muted-foreground" />
                    </a>
                </li>
            {/each}
        </ul>
    {/if}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="sm:max-w-md">
        <Dialog.Header>
            <Dialog.Title>New pay run</Dialog.Title>
            <Dialog.Description>Every active employee is added. You'll enter days worked next.</Dialog.Description>
        </Dialog.Header>
        <div class="space-y-4 py-2">
            <BranchSelect id="run-branch" bind:value={runBranch} />
            <div class="grid grid-cols-2 gap-3">
                <div class="space-y-1">
                    <Label for="run-month">Month</Label>
                    <Input id="run-month" type="month" bind:value={form.month} />
                </div>
                <div class="space-y-1">
                    <Label for="run-cutoff">Cutoff</Label>
                    <select id="run-cutoff" class={selectClass} bind:value={form.cutoff}>
                        <option value="1">1st – 15th</option>
                        <option value="2">16th – end</option>
                    </select>
                </div>
            </div>
            <div class="space-y-1">
                <Label for="run-ot">Overtime rate</Label>
                <Input id="run-ot" type="number" min="1" step="0.05" bind:value={form.overtime_rate} />
                <p class="text-xs text-muted-foreground">1.25 = hourly rate + 25% (regular-day overtime).</p>
            </div>
            {#if formError}
                <p class="text-sm text-destructive" role="alert">
                    {formError}
                    {#if existingRunId}<a class="underline" href="/payroll/runs/{existingRunId}">Open it</a>{/if}
                </p>
            {/if}
        </div>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (dialogOpen = false)}>Cancel</Button>
            <Button onclick={create} disabled={saving || !form.month || (multiBranch && !runBranch)}>
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                Start pay run
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
