<script lang="ts">
    import { onMount } from "svelte";
    import { branchState, defaultBranchId, loadBranches, needsBranchPick } from "$lib/branches";
    import { Label } from "$lib/components/ui/label";

    /**
     * Branch dropdown for create forms. Renders nothing unless the person's
     * login covers several branches; then it preselects the last one used.
     */
    let {
        value = $bindable(""),
        id = "branch-select",
        label = "Branch",
        allowAll = false,
    }: { value?: string; id?: string; label?: string; allowAll?: boolean } = $props();

    onMount(async () => {
        const state = await loadBranches();
        if (!value && !allowAll) value = defaultBranchId(state);
    });

    let show = $derived(needsBranchPick($branchState));
</script>

{#if show}
    <div class="space-y-1">
        <Label for={id} class={allowAll ? "text-xs" : ""}>{label}</Label>
        <select
            {id}
            bind:value
            class="h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
        >
            <option value="">{allowAll ? "All branches" : "Choose a branch…"}</option>
            {#each $branchState.branches as branch}
                <option value={String(branch.id)}>{branch.name}</option>
            {/each}
        </select>
    </div>
{/if}
