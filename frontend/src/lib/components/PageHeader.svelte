<script lang="ts">
    import type { Snippet } from "svelte";
    import { ArrowLeft } from "lucide-svelte";
    import NotificationBell from "$lib/components/NotificationBell.svelte";

    /**
     * The one header every app page uses: title, an optional line under it,
     * the page's own buttons (keep it to one main action), then notifications.
     */
    let {
        title,
        subtitle = "",
        back = "",
        backLabel = "Back",
        actions,
        class: className = "",
    }: {
        title: string;
        subtitle?: string;
        /** A path to go back to, for pages that sit under another one. */
        back?: string;
        backLabel?: string;
        actions?: Snippet;
        class?: string;
    } = $props();
</script>

<header class="sticky top-0 z-20 flex min-h-16 shrink-0 items-center gap-2 border-b bg-background px-4 py-2 sm:gap-3 md:px-6 {className}">
    {#if back}
        <a
            href={back}
            class="-ml-2 grid size-10 shrink-0 place-items-center rounded-lg hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={backLabel}
            title={backLabel}
        >
            <ArrowLeft class="size-5" />
        </a>
    {/if}
    <div class="min-w-0 flex-1">
        <h1 class="truncate text-base font-semibold md:text-lg">{title}</h1>
        {#if subtitle}
            <p class="truncate text-xs text-muted-foreground md:text-sm">{subtitle}</p>
        {/if}
    </div>
    {#if actions}
        <div class="flex shrink-0 items-center gap-2">{@render actions()}</div>
    {/if}
    <NotificationBell />
</header>
