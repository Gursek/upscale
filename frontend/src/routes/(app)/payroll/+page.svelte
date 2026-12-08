<script lang="ts">
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import AppQuickNav from "$lib/components/AppQuickNav.svelte";
    import { HandCoins } from "lucide-svelte";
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

    onMount(() => {
        if (!localStorage.getItem("access_token")) goto("/login");
    });

    function select(key: TabKey) {
        tab = key;
        const url = new URL(page.url);
        url.searchParams.set("tab", key);
        history.replaceState(history.state, "", url);
    }
</script>

<svelte:head><title>Payroll · UpScale POS</title></svelte:head>

<div class="min-h-screen bg-muted/30">
    <header class="bg-background border-b px-4 py-3 flex items-center gap-3 sticky top-0 z-10">
        <HandCoins class="size-5 text-primary" />
        <h1 class="min-w-0 flex-1 truncate font-semibold text-sm">Payroll</h1>
        <AppQuickNav current="/payroll" />
    </header>

    <div class="max-w-5xl mx-auto p-4 space-y-4">
        <div class="flex rounded-md border overflow-hidden text-sm w-fit bg-background" role="tablist">
            {#each TABS as t}
                <button
                    role="tab"
                    aria-selected={tab === t.key}
                    class="px-4 py-2 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-ring
                        {tab === t.key ? 'bg-primary text-primary-foreground' : 'hover:bg-muted'}"
                    onclick={() => select(t.key)}
                >{t.label}</button>
            {/each}
        </div>

        {#if tab === "runs"}
            <RunsTab />
        {:else if tab === "employees"}
            <EmployeesTab />
        {:else if tab === "vale"}
            <ValeTab />
        {:else}
            <ColumnsTab />
        {/if}
    </div>
</div>
