<script lang="ts">
    import { onMount, tick } from "svelte";
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import { apiJson } from "$lib/api";
    import type { Column, Employee, PayRun } from "$lib/payroll";
    import { Button } from "$lib/components/ui/button";
    import { Check } from "lucide-svelte";
    import RunsTab from "./RunsTab.svelte";
    import EmployeesTab from "./EmployeesTab.svelte";
    import ValeTab from "./ValeTab.svelte";
    import ColumnsTab from "./ColumnsTab.svelte";

    const TABS = [
        { key: "runs", label: "Pay runs" },
        { key: "employees", label: "Employees" },
        { key: "vale", label: "Vale" },
        { key: "columns", label: "Columns" },
    ] as const;
    type TabKey = (typeof TABS)[number]["key"];

    let tab = $state<TabKey>(
        (TABS.find((t) => t.key === page.url.searchParams.get("tab"))?.key ?? "runs") as TabKey
    );

    let runsTab = $state<ReturnType<typeof RunsTab>>();
    let employeesTab = $state<ReturnType<typeof EmployeesTab>>();

    // Setup progress, read from what actually exists so it can't drift.
    // null until loaded, so the checklist doesn't flash for set-up businesses.
    let setup = $state<{ columns: number; employees: number; runs: number } | null>(null);
    let steps = $derived(setup ? [
        {
            key: "columns",
            title: "Set up pay columns",
            detail: "Earnings and deductions on every payslip. Quick-add SSS, PhilHealth, Pag-IBIG and tax from ready-made tables.",
            done: setup.columns > 0,
            action: "Choose columns",
            run: () => select("columns"),
        },
        {
            key: "employees",
            title: "Add your employees",
            detail: "Name, daily rate and hours per day for each person you pay.",
            done: setup.employees > 0,
            action: "Add an employee",
            run: async () => { select("employees"); await tick(); employeesTab?.openNew(); },
        },
        {
            key: "run",
            title: "Run your first payroll",
            detail: "Pick the cutoff, enter days worked, then finalize to print payslips.",
            done: setup.runs > 0,
            action: "Start a pay run",
            run: async () => { select("runs"); await tick(); runsTab?.openNew(); },
            // A pay run with nobody on it isn't useful.
            blocked: setup.employees === 0 ? "Add an employee first" : "",
        },
    ] : []);
    let doneCount = $derived(steps.filter((step) => step.done).length);
    let nextKey = $derived(steps.find((step) => !step.done)?.key);
    let showSetup = $derived(setup !== null && doneCount < steps.length);

    onMount(() => {
        if (!localStorage.getItem("access_token")) { goto("/login"); return; }
        void loadSetup();
    });

    async function loadSetup() {
        try {
            const [columns, employees, runs] = await Promise.all([
                apiJson<Column[]>("/payroll/components"),
                apiJson<Employee[]>("/payroll/employees"),
                apiJson<PayRun[]>("/payroll/runs"),
            ]);
            setup = {
                columns: columns.filter((column) => column.is_active !== false).length,
                employees: employees.filter((employee) => employee.status === "active").length,
                runs: runs.length,
            };
        } catch {
            // The tabs show their own load errors; leave the checklist hidden.
        }
    }

    function select(key: TabKey) {
        tab = key;
        const url = new URL(page.url);
        url.searchParams.set("tab", key);
        history.replaceState(history.state, "", url);
    }
</script>

<svelte:head><title>Payroll · UpScale POS</title></svelte:head>

<div class="min-h-app bg-muted/30">
    <PageHeader title="Payroll" subtitle="Pay runs, employees and cash advances" />

    <div class="mx-auto max-w-5xl space-y-4 p-4">
        {#if showSetup}
            <section class="overflow-hidden rounded-xl border bg-background" aria-labelledby="setup-heading">
                <div class="flex items-center gap-3 border-b px-4 py-3">
                    <div class="min-w-0 flex-1">
                        <h2 id="setup-heading" class="text-sm font-semibold">Set up payroll</h2>
                        <p class="text-xs text-muted-foreground">Three steps, then this goes away.</p>
                    </div>
                    <span class="text-xs text-muted-foreground tabular-nums">{doneCount} of {steps.length} done</span>
                </div>
                <div class="h-1 bg-muted" aria-hidden="true">
                    <div class="h-full bg-primary transition-[width]" style="width: {(doneCount / steps.length) * 100}%"></div>
                </div>
                <ol class="divide-y">
                    {#each steps as step, index (step.key)}
                        {@const current = step.key === nextKey}
                        <li class="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-2 px-4 py-3 sm:grid-cols-[auto_minmax(0,1fr)_auto] {current ? 'bg-primary/[0.04]' : ''}">
                            <span
                                class="flex size-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold
                                    {step.done ? 'bg-primary text-primary-foreground' : current ? 'border-2 border-primary text-primary' : 'border text-muted-foreground'}"
                                aria-hidden="true"
                            >
                                {#if step.done}<Check class="size-4" />{:else}{index + 1}{/if}
                            </span>
                            <div class="min-w-0 flex-1">
                                <p class="text-sm font-medium {step.done ? 'text-muted-foreground' : ''}">
                                    {step.title}
                                    <span class="sr-only">{step.done ? "(done)" : "(not done)"}</span>
                                </p>
                                {#if !step.done}
                                    <p class="text-xs text-muted-foreground">{step.blocked || step.detail}</p>
                                {/if}
                            </div>
                            {#if !step.done}
                                <Button
                                    size="sm"
                                    variant={current ? "default" : "outline"}
                                    class="col-start-2 h-9 w-fit sm:col-start-auto"
                                    disabled={!!step.blocked}
                                    onclick={step.run}
                                >{step.action}</Button>
                            {/if}
                        </li>
                    {/each}
                </ol>
            </section>
        {/if}

        <div class="flex w-fit max-w-full overflow-x-auto rounded-lg border bg-background p-0.5" role="tablist" aria-label="Payroll sections">
            {#each TABS as t}
                <button
                    role="tab"
                    aria-selected={tab === t.key}
                    class="h-8 shrink-0 whitespace-nowrap rounded-md px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring
                        {tab === t.key ? 'bg-primary font-semibold text-primary-foreground' : 'text-foreground/80 hover:bg-muted'}"
                    onclick={() => select(t.key)}
                >{t.label}</button>
            {/each}
        </div>

        {#if tab === "runs"}
            <RunsTab bind:this={runsTab} />
        {:else if tab === "employees"}
            <EmployeesTab bind:this={employeesTab} onChanged={loadSetup} />
        {:else if tab === "vale"}
            <ValeTab />
        {:else}
            <ColumnsTab onChanged={loadSetup} />
        {/if}
    </div>
</div>
