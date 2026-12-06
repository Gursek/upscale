<script lang="ts">
    import { onMount } from "svelte";
    import { branchName, branchState, loadBranches, needsBranchPick } from "$lib/branches";
    import { defaultTerminalId, loadTerminals, needsTerminalPick, terminalState } from "$lib/terminals";
    import { Label } from "$lib/components/ui/label";

    /**
     * Terminal dropdown for readings. Renders nothing when there is only one
     * terminal (the server uses it); otherwise preselects the last one used.
     */
    let { value = $bindable(""), id = "terminal-select" }: { value?: string; id?: string } = $props();

    onMount(async () => {
        const [terminals] = await Promise.all([loadTerminals(), loadBranches()]);
        if (!value) value = defaultTerminalId(terminals);
    });

    let show = $derived(needsTerminalPick($terminalState.terminals));
    let multiBranch = $derived(needsBranchPick($branchState));
</script>

{#if show}
    <div class="space-y-1">
        <Label for={id} class="text-xs">Terminal</Label>
        <select
            {id}
            bind:value
            class="h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
        >
            <option value="">Choose a terminal…</option>
            {#each $terminalState.terminals as terminal}
                <option value={String(terminal.id)}>
                    {multiBranch ? `${branchName($branchState, terminal.branch_id)} · ` : ""}{terminal.name} ({terminal.code})
                </option>
            {/each}
        </select>
    </div>
{/if}
