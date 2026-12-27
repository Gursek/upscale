<script lang="ts">
    import { onMount } from "svelte";
    import { apiFetch, apiJson, apiJsonShared } from "$lib/api";
    import { Button } from "$lib/components/ui/button";
    import { Loader2, RefreshCw, ShieldAlert, ShieldCheck } from "lucide-svelte";

    type Problem = {
        subject: "audit_log" | "e_journal";
        problem: string;
        event_id?: number;
        business_date?: string;
        terminal_code?: string | null;
    };
    type Run = {
        id: number;
        trigger: "scheduled" | "catch_up" | "manual";
        ran_at: string;
        valid: boolean;
        stale: boolean;
        audit_events_checked: number;
        journals_checked: number;
        problems: Problem[];
    };

    const SHOWN = 4;

    let run = $state<Run | null>(null);
    let loading = $state(true);
    let checking = $state(false);
    let error = $state("");
    let showAll = $state(false);
    let visible = $derived(showAll ? run?.problems ?? [] : (run?.problems ?? []).slice(0, SHOWN));

    onMount(load);

    async function load() {
        loading = true;
        try {
            // May take a moment: the server runs a catch-up if the last check is stale.
            run = (await apiJsonShared<{ last_run: Run | null }>("/compliance/integrity-status")).last_run;
        } catch (e: any) {
            error = e.message || "Couldn't load the integrity check";
        } finally {
            loading = false;
        }
    }

    async function checkNow() {
        checking = true;
        error = "";
        try {
            const response = await apiFetch("/compliance/integrity-checks", { method: "POST" });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || "Check failed");
            run = data.last_run;
        } catch (e: any) {
            error = e.message;
        } finally {
            checking = false;
        }
    }

    function when(value: string) {
        return new Intl.DateTimeFormat("en-PH", {
            timeZone: "Asia/Manila",
            month: "short",
            day: "numeric",
            hour: "numeric",
            minute: "2-digit",
        }).format(new Date(value));
    }

    function describe(problem: Problem) {
        if (problem.subject === "audit_log") {
            return `Activity log, event #${problem.event_id}: ${problem.problem}`;
        }
        const where = [problem.terminal_code, problem.business_date].filter(Boolean).join(", ");
        return `E-journal ${where}: ${problem.problem}`;
    }

    function checkedWhat(value: Run) {
        const journals = `${value.journals_checked} saved ${value.journals_checked === 1 ? "journal" : "journals"}`;
        return `${value.audit_events_checked} activity log events and ${journals}`;
    }
</script>

{#if loading}
    <div class="flex items-center gap-2 text-xs text-muted-foreground">
        <Loader2 class="size-3.5 animate-spin" /> Checking records…
    </div>
{:else if run && !run.valid}
    <section class="rounded-xl border border-destructive/40 bg-destructive/10 p-4 space-y-3" role="alert" aria-label="Record integrity warning">
        <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="flex items-start gap-3">
                <ShieldAlert class="size-5 text-destructive shrink-0 mt-0.5" />
                <div>
                    <h2 class="font-semibold text-destructive">
                        Records may have been changed: {run.problems.length} {run.problems.length === 1 ? "problem" : "problems"} found
                    </h2>
                    <p class="text-sm text-muted-foreground mt-0.5">
                        Integrity check on {when(run.ran_at)}. Sales records, readings and the activity log are meant to be permanent; find out who had database access before trusting these days.
                    </p>
                </div>
            </div>
            <Button size="sm" variant="outline" onclick={checkNow} disabled={checking}>
                {#if checking}<Loader2 class="animate-spin" />{:else}<RefreshCw />{/if} Check again
            </Button>
        </div>
        <ul class="list-disc pl-11 text-sm text-destructive space-y-0.5">
            {#each visible as problem}
                <li>{describe(problem)}</li>
            {/each}
        </ul>
        {#if run.problems.length > SHOWN}
            <button class="pl-8 text-xs underline text-muted-foreground" onclick={() => showAll = !showAll}>
                {showAll ? "Show fewer" : `Show all ${run.problems.length}`}
            </button>
        {/if}
    </section>
{:else if run}
    <div class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <ShieldCheck class="size-3.5 text-green-700" />
        <span>Records verified {when(run.ran_at)}: {checkedWhat(run)} unchanged.</span>
        <button class="underline disabled:opacity-50" onclick={checkNow} disabled={checking}>
            {checking ? "Checking…" : "Check now"}
        </button>
    </div>
{/if}
{#if error}
    <p class="text-xs text-destructive">{error}</p>
{/if}
