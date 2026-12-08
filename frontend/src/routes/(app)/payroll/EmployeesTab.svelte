<script lang="ts">
    import { onMount } from "svelte";
    import BranchSelect from "$lib/components/BranchSelect.svelte";
    import {
        branchName, branchPayload, branchState, loadBranches, needsBranchPick, rememberBranch,
    } from "$lib/branches";
    import { apiJson } from "$lib/api";
    import { peso, type Column, type Employee } from "$lib/payroll";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Loader2, UserPlus, UserRound } from "lucide-svelte";

    let employees = $state<Employee[]>([]);
    let columns = $state<Column[]>([]);
    let loading = $state(true);
    let error = $state("");
    let showInactive = $state(false);

    let dialogOpen = $state(false);
    let editing = $state<Employee | null>(null);
    let saving = $state(false);
    let formError = $state("");

    function blank() {
        return {
            full_name: "",
            position: "",
            daily_rate: "",
            hours_per_day: "8",
            start_date: "",
            tin: "",
            sss_number: "",
            philhealth_number: "",
            pagibig_number: "",
            status: "active" as "active" | "inactive",
            excluded: [] as number[],
        };
    }
    let form = $state(blank());
    let employeeBranch = $state("");
    let multiBranch = $derived(needsBranchPick($branchState));

    let visible = $derived(employees.filter((e) => showInactive || e.status === "active"));

    // Lets the page's setup checklist notice new employees.
    let { onChanged }: { onChanged?: () => void } = $props();

    onMount(() => {
        void loadBranches();
        void load();
    });

    async function load() {
        loading = true;
        try {
            [employees, columns] = await Promise.all([
                apiJson<Employee[]>("/payroll/employees"),
                apiJson<Column[]>("/payroll/components"),
            ]);
        } catch (e: any) {
            error = e.message || "Could not load employees";
        } finally {
            loading = false;
        }
    }

    export function openNew() {
        editing = null;
        form = blank();
        formError = "";
        dialogOpen = true;
    }

    function openEdit(employee: Employee) {
        editing = employee;
        form = {
            full_name: employee.full_name,
            position: employee.position ?? "",
            daily_rate: String(employee.daily_rate),
            hours_per_day: String(employee.hours_per_day),
            start_date: employee.start_date ?? "",
            tin: employee.tin ?? "",
            sss_number: employee.sss_number ?? "",
            philhealth_number: employee.philhealth_number ?? "",
            pagibig_number: employee.pagibig_number ?? "",
            status: employee.status,
            excluded: [...employee.excluded_components],
        };
        formError = "";
        dialogOpen = true;
    }

    function toggleColumn(id: number, applies: boolean) {
        form.excluded = applies ? form.excluded.filter((x) => x !== id) : [...form.excluded, id];
    }

    async function save() {
        saving = true;
        formError = "";
        const payload = {
            full_name: form.full_name,
            position: form.position,
            daily_rate: form.daily_rate,
            hours_per_day: form.hours_per_day,
            start_date: form.start_date || null,
            tin: form.tin,
            sss_number: form.sss_number,
            philhealth_number: form.philhealth_number,
            pagibig_number: form.pagibig_number,
            status: form.status,
            excluded_components: form.excluded,
        };
        try {
            if (editing) {
                await apiJson(`/payroll/employees/${editing.id}`, {
                    method: "PATCH",
                    body: JSON.stringify(payload),
                });
            } else {
                await apiJson("/payroll/employees", {
                    method: "POST",
                    body: JSON.stringify({ ...payload, branch_id: branchPayload(employeeBranch) }),
                });
                rememberBranch(employeeBranch);
            }
            dialogOpen = false;
            await load();
            onChanged?.();
        } catch (e: any) {
            formError = e.message;
        } finally {
            saving = false;
        }
    }
</script>

<div class="space-y-3">
    <div class="flex items-center justify-between gap-3">
        <label class="flex items-center gap-2 text-sm text-muted-foreground">
            <input type="checkbox" bind:checked={showInactive} class="size-4" /> Show inactive
        </label>
        <Button size="sm" onclick={openNew}><UserPlus class="size-4 mr-1" /> Add employee</Button>
    </div>

    {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}

    {#if loading}
        <div class="flex justify-center h-32 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
    {:else if visible.length === 0}
        <div class="bg-background rounded-xl border p-8 text-center text-sm text-muted-foreground">
            No employees yet. Add the people you pay.
        </div>
    {:else}
        <ul class="space-y-2">
            {#each visible as employee (employee.id)}
                <li>
                    <button
                        class="w-full bg-background rounded-xl border p-4 flex items-center gap-4 text-left hover:bg-muted/50 transition-colors
                            {employee.status === 'inactive' ? 'opacity-60' : ''}"
                        onclick={() => openEdit(employee)}
                    >
                        <div class="bg-primary/10 rounded-full p-2 shrink-0"><UserRound class="size-5 text-primary" /></div>
                        <div class="flex-1 min-w-0">
                            <p class="font-medium text-sm">{employee.full_name}</p>
                            <p class="text-xs text-muted-foreground">
                                {employee.position ?? "No position"} · {peso(employee.daily_rate)}/day
                                {#if multiBranch}· {branchName($branchState, employee.branch_id)}{/if}
                                {#if employee.excluded_components.length}
                                    · skips {employee.excluded_components.length} column{employee.excluded_components.length > 1 ? "s" : ""}
                                {/if}
                            </p>
                        </div>
                        {#if employee.outstanding_advance > 0}
                            <div class="text-right">
                                <p class="text-sm font-semibold tabular-nums">{peso(employee.outstanding_advance)}</p>
                                <p class="text-xs text-muted-foreground">vale balance</p>
                            </div>
                        {/if}
                        {#if employee.status === "inactive"}<Badge variant="outline">Inactive</Badge>{/if}
                    </button>
                </li>
            {/each}
        </ul>
    {/if}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="sm:max-w-lg max-h-[92vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>{editing ? "Edit employee" : "Add employee"}</Dialog.Title>
            <Dialog.Description>Pay is days worked × daily rate. Rate changes apply to draft pay runs.</Dialog.Description>
        </Dialog.Header>
        <div class="space-y-4 py-2">
            {#if !editing}
                <BranchSelect id="emp-branch" bind:value={employeeBranch} />
            {/if}
            <div class="grid grid-cols-2 gap-3">
                <div class="space-y-1 col-span-2">
                    <Label for="emp-name">Full name</Label>
                    <Input id="emp-name" maxlength={150} bind:value={form.full_name} />
                </div>
                <div class="space-y-1">
                    <Label for="emp-position">Position</Label>
                    <Input id="emp-position" maxlength={100} placeholder="e.g. Butcher" bind:value={form.position} />
                </div>
                <div class="space-y-1">
                    <Label for="emp-start">Start date</Label>
                    <Input id="emp-start" type="date" bind:value={form.start_date} />
                </div>
                <div class="space-y-1">
                    <Label for="emp-rate">Daily rate (₱)</Label>
                    <Input id="emp-rate" type="number" min="0" step="0.01" bind:value={form.daily_rate} />
                </div>
                <div class="space-y-1">
                    <Label for="emp-hours">Hours per day</Label>
                    <Input id="emp-hours" type="number" min="1" max="24" step="0.5" bind:value={form.hours_per_day} />
                </div>
            </div>

            <details class="rounded-lg border p-3">
                <summary class="text-sm font-medium cursor-pointer">Government ID numbers (optional)</summary>
                <div class="grid grid-cols-2 gap-3 pt-3">
                    <div class="space-y-1"><Label for="emp-tin">TIN</Label><Input id="emp-tin" maxlength={20} bind:value={form.tin} /></div>
                    <div class="space-y-1"><Label for="emp-sss">SSS</Label><Input id="emp-sss" maxlength={20} bind:value={form.sss_number} /></div>
                    <div class="space-y-1"><Label for="emp-ph">PhilHealth</Label><Input id="emp-ph" maxlength={20} bind:value={form.philhealth_number} /></div>
                    <div class="space-y-1"><Label for="emp-hdmf">Pag-IBIG</Label><Input id="emp-hdmf" maxlength={20} bind:value={form.pagibig_number} /></div>
                </div>
            </details>

            {#if columns.length}
                <fieldset class="space-y-2">
                    <legend class="text-sm font-medium">Columns that apply to this person</legend>
                    <p class="text-xs text-muted-foreground">Untick one to skip it, e.g. withholding tax for a minimum wage earner.</p>
                    {#each columns as column}
                        <label class="flex items-center gap-2 text-sm">
                            <input
                                type="checkbox"
                                class="size-4"
                                checked={!form.excluded.includes(column.id)}
                                onchange={(e) => toggleColumn(column.id, e.currentTarget.checked)}
                            />
                            {column.name}
                            <span class="text-xs text-muted-foreground">({column.kind})</span>
                        </label>
                    {/each}
                </fieldset>
            {/if}

            {#if editing}
                <label class="flex items-center gap-2 text-sm">
                    <input
                        type="checkbox"
                        class="size-4"
                        checked={form.status === "active"}
                        onchange={(e) => (form.status = e.currentTarget.checked ? "active" : "inactive")}
                    />
                    Active (included in new pay runs)
                </label>
            {/if}

            {#if formError}<p class="text-sm text-destructive" role="alert">{formError}</p>{/if}
        </div>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (dialogOpen = false)}>Cancel</Button>
            <Button onclick={save} disabled={saving || !form.full_name.trim() || form.daily_rate === "" || (!editing && multiBranch && !employeeBranch)}>
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                {editing ? "Save" : "Add employee"}
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
