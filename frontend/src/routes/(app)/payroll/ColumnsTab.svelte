<script lang="ts">
    import { onMount } from "svelte";
    import { apiJson } from "$lib/api";
    import {
        BASE_LABELS, COLUMN_METHOD_LABELS, describeColumn, SCHEDULE_LABELS, selectClass,
        type Bracket, type Column, type ColumnTemplate,
    } from "$lib/payroll";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Loader2, Plus, Trash2 } from "lucide-svelte";

    let columns = $state<Column[]>([]);
    let templates = $state<ColumnTemplate[]>([]);
    let loading = $state(true);
    let error = $state("");

    let dialogOpen = $state(false);
    let editing = $state<Column | null>(null);
    let templateNote = $state("");
    let saving = $state(false);
    let formError = $state("");
    let removeOpen = $state(false);

    type Form = {
        name: string;
        kind: Column["kind"];
        method: Column["method"];
        base: Column["base"];
        basis_period: Column["basis_period"];
        schedule: Column["schedule"];
        rate: string;
        amount: string;
        min_base: string;
        max_base: string;
        round_base_to: string;
        brackets: { over: string; fixed: string; rate: string }[];
        pre_tax: boolean;
    };

    const str = (v: number | null | undefined) => (v == null ? "" : String(v));

    function toForm(c: Partial<Column> = {}): Form {
        return {
            name: c.name ?? "",
            kind: c.kind ?? "deduction",
            method: c.method ?? "fixed",
            base: c.base ?? "gross",
            basis_period: c.basis_period ?? "run",
            schedule: c.schedule ?? "every_run",
            rate: str(c.rate),
            amount: str(c.amount),
            min_base: str(c.min_base),
            max_base: str(c.max_base),
            round_base_to: str(c.round_base_to),
            brackets: (c.brackets ?? []).map((b: Bracket) => ({
                over: String(b.over), fixed: String(b.fixed), rate: String(b.rate),
            })),
            pre_tax: c.pre_tax ?? false,
        };
    }
    let form = $state<Form>(toForm());

    let earnings = $derived(columns.filter((c) => c.kind === "earning"));
    let deductions = $derived(columns.filter((c) => c.kind === "deduction"));
    let unusedTemplates = $derived(templates.filter((t) => !columns.some((c) => c.name === t.name)));
    let computed = $derived(form.method === "percent" || form.method === "bracket");

    // Lets the page's setup checklist notice new columns.
    let { onChanged }: { onChanged?: () => void } = $props();

    onMount(load);

    async function load() {
        loading = true;
        try {
            [columns, templates] = await Promise.all([
                apiJson<Column[]>("/payroll/components"),
                apiJson<ColumnTemplate[]>("/payroll/component-templates"),
            ]);
        } catch (e: any) {
            error = e.message || "Could not load columns";
        } finally {
            loading = false;
        }
    }

    function openNew(template?: ColumnTemplate) {
        editing = null;
        form = toForm(template as Partial<Column>);
        templateNote = template?.note ?? "";
        formError = "";
        dialogOpen = true;
    }

    function openEdit(column: Column) {
        editing = column;
        form = toForm(column);
        templateNote = templates.find((t) => t.name === column.name)?.note ?? "";
        formError = "";
        dialogOpen = true;
    }

    function payload() {
        const n = (v: string) => (v === "" ? null : v);
        return {
            name: form.name,
            kind: form.kind,
            method: form.method,
            base: form.base,
            basis_period: form.basis_period,
            schedule: form.schedule,
            rate: form.method === "percent" ? n(form.rate) : null,
            amount: form.method === "fixed" ? n(form.amount) : null,
            min_base: computed ? n(form.min_base) : null,
            max_base: computed ? n(form.max_base) : null,
            round_base_to: computed ? n(form.round_base_to) : null,
            brackets: form.method === "bracket" ? form.brackets : [],
            pre_tax: form.pre_tax,
        };
    }

    async function save() {
        saving = true;
        formError = "";
        try {
            if (editing) {
                await apiJson(`/payroll/components/${editing.id}`, {
                    method: "PATCH",
                    body: JSON.stringify(payload()),
                });
            } else {
                await apiJson("/payroll/components", { method: "POST", body: JSON.stringify(payload()) });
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

    async function remove() {
        if (!editing) return;
        try {
            await apiJson(`/payroll/components/${editing.id}`, { method: "DELETE" });
            removeOpen = false;
            dialogOpen = false;
            await load();
            onChanged?.();
        } catch (e: any) {
            formError = e.message;
            removeOpen = false;
        }
    }
</script>

{#snippet columnList(title: string, list: Column[])}
    <section class="space-y-2">
        <h2 class="text-sm font-medium">{title}</h2>
        {#if list.length === 0}
            <p class="text-xs text-muted-foreground">None.</p>
        {:else}
            <ul class="space-y-2">
                {#each list as column (column.id)}
                    <li>
                        <button
                            class="w-full bg-background rounded-xl border p-4 flex items-center gap-3 text-left hover:bg-muted/50 transition-colors"
                            onclick={() => openEdit(column)}
                        >
                            <div class="flex-1 min-w-0">
                                <p class="font-medium text-sm">{column.name}</p>
                                <p class="text-xs text-muted-foreground">{describeColumn(column)}</p>
                            </div>
                            {#if column.pre_tax}
                                <Badge variant="secondary" class="text-[10px]">
                                    {column.kind === "earning" ? "Non-taxable" : "Before tax"}
                                </Badge>
                            {/if}
                        </button>
                    </li>
                {/each}
            </ul>
        {/if}
    </section>
{/snippet}

<div class="space-y-4">
    <div class="flex flex-wrap items-center gap-2">
        <p class="text-sm text-muted-foreground flex-1">
            Columns appear on every payslip. Change one and draft pay runs update; finalized ones don't.
        </p>
        <Button size="sm" onclick={() => openNew()}><Plus class="size-4 mr-1" /> Add column</Button>
    </div>

    {#if unusedTemplates.length}
        <div class="bg-background rounded-xl border p-4 space-y-2">
            <p class="text-sm font-medium">Quick add (fully editable afterwards)</p>
            <div class="flex flex-wrap gap-2">
                {#each unusedTemplates as template}
                    <Button variant="outline" size="sm" onclick={() => openNew(template)}>
                        <Plus class="size-3.5 mr-1" /> {template.name}
                    </Button>
                {/each}
            </div>
            <p class="text-xs text-muted-foreground">Rates are pre-filled from published tables. Check them against the latest SSS, PhilHealth, Pag-IBIG and BIR notices.</p>
        </div>
    {/if}

    {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}
    {#if loading}
        <div class="flex justify-center h-32 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
    {:else}
        {@render columnList("Deductions", deductions)}
        {@render columnList("Earnings", earnings)}
    {/if}
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="sm:max-w-lg max-h-[92vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>{editing ? `Edit ${editing.name}` : "Add column"}</Dialog.Title>
            {#if templateNote}<Dialog.Description>{templateNote}</Dialog.Description>{/if}
        </Dialog.Header>

        <div class="space-y-4 py-2">
            <div class="grid grid-cols-2 gap-3">
                <div class="space-y-1">
                    <Label for="col-name">Name</Label>
                    <Input id="col-name" maxlength={80} bind:value={form.name} />
                </div>
                <div class="space-y-1">
                    <Label for="col-kind">Type</Label>
                    <select id="col-kind" class={selectClass} bind:value={form.kind}>
                        <option value="deduction">Deduction</option>
                        <option value="earning">Earning (allowance)</option>
                    </select>
                </div>
            </div>

            <div class="space-y-1">
                <Label for="col-method">How it's computed</Label>
                <select id="col-method" class={selectClass} bind:value={form.method}>
                    {#each Object.entries(COLUMN_METHOD_LABELS) as [value, label]}
                        <option {value}>{label}</option>
                    {/each}
                </select>
            </div>

            {#if form.method === "fixed"}
                <div class="space-y-1">
                    <Label for="col-amount">Amount per cutoff (₱)</Label>
                    <Input id="col-amount" type="number" min="0" step="0.01" bind:value={form.amount} />
                </div>
            {/if}

            {#if computed}
                <div class="grid grid-cols-2 gap-3">
                    {#if form.method === "percent"}
                        <div class="space-y-1">
                            <Label for="col-rate">Rate (%)</Label>
                            <Input id="col-rate" type="number" min="0" step="0.0001" bind:value={form.rate} />
                        </div>
                    {/if}
                    <div class="space-y-1">
                        <Label for="col-base">Of</Label>
                        <select id="col-base" class={selectClass} bind:value={form.base}>
                            {#each Object.entries(BASE_LABELS) as [value, label]}
                                <option {value}>{label}</option>
                            {/each}
                        </select>
                    </div>
                    <div class="space-y-1">
                        <Label for="col-period">Worked out</Label>
                        <select id="col-period" class={selectClass} bind:value={form.basis_period}>
                            <option value="run">On this cutoff's pay</option>
                            <option value="monthly">On the month's pay</option>
                        </select>
                    </div>
                    <div class="space-y-1">
                        <Label for="col-round">Round base to</Label>
                        <Input id="col-round" type="number" min="0" step="0.01" placeholder="none" bind:value={form.round_base_to} />
                    </div>
                    <div class="space-y-1">
                        <Label for="col-min">Minimum base</Label>
                        <Input id="col-min" type="number" min="0" step="0.01" placeholder="none" bind:value={form.min_base} />
                    </div>
                    <div class="space-y-1">
                        <Label for="col-max">Maximum base</Label>
                        <Input id="col-max" type="number" min="0" step="0.01" placeholder="none" bind:value={form.max_base} />
                    </div>
                </div>
                {#if form.basis_period === "monthly"}
                    <p class="text-xs text-muted-foreground">
                        The month is estimated as twice this cutoff's pay. On the 2nd cutoff the real month is used
                        and the balance is deducted.
                    </p>
                {/if}
            {/if}

            {#if form.method === "bracket"}
                <fieldset class="space-y-2">
                    <legend class="text-sm font-medium">Brackets</legend>
                    <p class="text-xs text-muted-foreground">Amount = fixed + rate% of the part above "Over".</p>
                    <div class="grid grid-cols-[1fr_1fr_1fr_auto] gap-2 text-xs text-muted-foreground">
                        <span>Over (₱)</span><span>Fixed (₱)</span><span>Rate (%)</span><span></span>
                    </div>
                    {#each form.brackets as row, i}
                        <div class="grid grid-cols-[1fr_1fr_1fr_auto] gap-2">
                            <Input type="number" min="0" step="0.01" aria-label="Over" bind:value={row.over} />
                            <Input type="number" min="0" step="0.01" aria-label="Fixed" bind:value={row.fixed} />
                            <Input type="number" min="0" step="0.0001" aria-label="Rate" bind:value={row.rate} />
                            <Button variant="ghost" size="icon" aria-label="Remove bracket"
                                onclick={() => (form.brackets = form.brackets.filter((_, j) => j !== i))}>
                                <Trash2 class="size-4" />
                            </Button>
                        </div>
                    {/each}
                    <Button variant="outline" size="sm"
                        onclick={() => (form.brackets = [...form.brackets, { over: "", fixed: "0", rate: "0" }])}>
                        <Plus class="size-3.5 mr-1" /> Add bracket
                    </Button>
                </fieldset>
            {/if}

            <div class="space-y-1">
                <Label for="col-schedule">Applies on</Label>
                <select id="col-schedule" class={selectClass} bind:value={form.schedule}>
                    {#each Object.entries(SCHEDULE_LABELS) as [value, label]}
                        <option {value}>{label}</option>
                    {/each}
                </select>
            </div>

            <label class="flex items-start gap-2 text-sm">
                <input type="checkbox" class="size-4 mt-0.5" bind:checked={form.pre_tax} />
                <span>
                    {form.kind === "earning" ? "Non-taxable (not counted in taxable income)" : "Deduct before tax (lowers taxable income)"}
                </span>
            </label>

            {#if formError}<p class="text-sm text-destructive" role="alert">{formError}</p>{/if}
        </div>

        <Dialog.Footer class="gap-2">
            {#if editing}
                <Button variant="ghost" class="text-destructive mr-auto" onclick={() => (removeOpen = true)}>
                    <Trash2 class="size-4 mr-1" /> Remove
                </Button>
            {/if}
            <Button variant="outline" onclick={() => (dialogOpen = false)}>Cancel</Button>
            <Button onclick={save} disabled={saving || !form.name.trim()}>
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                {editing ? "Save" : "Add column"}
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={removeOpen}>
    <Dialog.Content class="sm:max-w-sm">
        <Dialog.Header>
            <Dialog.Title>Remove {editing?.name}?</Dialog.Title>
            <Dialog.Description>
                It disappears from new and draft pay runs. Finalized payslips keep it. You can add it again later.
            </Dialog.Description>
        </Dialog.Header>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (removeOpen = false)}>Cancel</Button>
            <Button variant="destructive" onclick={remove}>Remove</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
