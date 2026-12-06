<script lang="ts">
    import { METHOD_LABELS, selectClass, shiftLabel, type OpenShift, type Terminal } from "$lib/payroll";

    let {
        paidFrom = $bindable("separate"),
        method = $bindable("cash"),
        shiftId = $bindable(""),
        shifts = [],
        terminals = [],
        branchId = null,
    }: {
        paidFrom?: "drawer" | "separate";
        method?: string;
        shiftId?: string;
        shifts?: OpenShift[];
        terminals?: Terminal[];
        branchId?: number | null;
    } = $props();

    let usable = $derived(branchId == null ? shifts : shifts.filter((s) => s.branch_id === branchId));

    function choose(source: "drawer" | "separate") {
        paidFrom = source;
        if (source === "drawer") {
            method = "cash";
            if (!shiftId && usable.length === 1) shiftId = String(usable[0].id);
        }
    }
</script>

<div class="space-y-2">
    <div class="flex rounded-md border overflow-hidden text-sm" role="group" aria-label="Paid from">
        <button
            type="button"
            class="flex-1 px-3 py-2 {paidFrom === 'drawer' ? 'bg-primary text-primary-foreground' : 'bg-background hover:bg-muted'} disabled:opacity-50"
            aria-pressed={paidFrom === "drawer"}
            disabled={usable.length === 0}
            title={usable.length === 0 ? "No open cashier shift" : undefined}
            onclick={() => choose("drawer")}
        >Cash drawer</button>
        <button
            type="button"
            class="flex-1 px-3 py-2 {paidFrom === 'separate' ? 'bg-primary text-primary-foreground' : 'bg-background hover:bg-muted'}"
            aria-pressed={paidFrom === "separate"}
            onclick={() => choose("separate")}
        >Separate fund</button>
    </div>
    {#if paidFrom === "drawer"}
        <select class={selectClass} bind:value={shiftId} aria-label="Which drawer">
            <option value="">Choose the open drawer…</option>
            {#each usable as shift}
                <option value={String(shift.id)}>{shiftLabel(shift, terminals)}</option>
            {/each}
        </select>
        <p class="text-xs text-muted-foreground">Comes off this shift's expected cash at close. Sales are not affected.</p>
    {:else}
        <select class={selectClass} bind:value={method} aria-label="Payment method">
            {#each Object.entries(METHOD_LABELS) as [value, label]}
                <option {value}>{label}</option>
            {/each}
        </select>
    {/if}
</div>
