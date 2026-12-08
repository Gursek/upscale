<script lang="ts">
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import {  } from "lucide-svelte";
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

<div class="min-h-app bg-muted/30">
    <PageHeader title="Payroll" subtitle="Pay runs, employees and cash advances" />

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
