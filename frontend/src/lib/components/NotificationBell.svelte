<script lang="ts">
    import { onMount } from "svelte";
    import { goto } from "$app/navigation";
    import { Popover } from "bits-ui";
    import { Bell, ShieldAlert, CloudAlert } from "lucide-svelte";
    import { notifications, refreshNotifications, watchNotifications, type Notice } from "$lib/stores/notifications";

    let open = $state(false);
    let count = $derived($notifications.length);

    onMount(() => watchNotifications());

    function when(value?: string | null) {
        if (!value) return "";
        return new Intl.DateTimeFormat("en-PH", {
            timeZone: "Asia/Manila", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
        }).format(new Date(value));
    }

    function openNotice(notice: Notice) {
        open = false;
        void goto(notice.href);
    }
</script>

<Popover.Root bind:open onOpenChange={(next) => { if (next) void refreshNotifications(false); }}>
    <Popover.Trigger
        class="relative inline-flex size-10 shrink-0 items-center justify-center rounded-md hover:bg-primary hover:text-primary-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:size-9"
        aria-label={count ? `Notifications: ${count} need attention` : "Notifications"}
        title="Notifications"
    >
        <Bell class="size-4" />
        {#if count}
            <span class="absolute right-1 top-1 flex min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-semibold leading-4 text-white" aria-hidden="true">
                {count > 9 ? "9+" : count}
            </span>
        {/if}
    </Popover.Trigger>
    <Popover.Portal>
        <Popover.Content
            align="end"
            sideOffset={6}
            class="z-50 w-[min(22rem,calc(100vw-1rem))] rounded-xl border bg-background shadow-lg outline-none"
        >
            <div class="border-b px-4 py-2.5">
                <p class="text-sm font-semibold">Notifications</p>
            </div>
            {#if count === 0}
                <p class="px-4 py-6 text-center text-sm text-muted-foreground">Nothing needs attention.</p>
            {:else}
                <ul class="max-h-[60vh] divide-y overflow-y-auto">
                    {#each $notifications as notice (notice.id)}
                        <li>
                            <button class="flex w-full gap-3 px-4 py-3 text-left hover:bg-muted/60" onclick={() => openNotice(notice)}>
                                {#if notice.tone === "danger"}
                                    <ShieldAlert class="mt-0.5 size-4 shrink-0 text-destructive" />
                                {:else}
                                    <CloudAlert class="mt-0.5 size-4 shrink-0 text-amber-700" />
                                {/if}
                                <span class="min-w-0 space-y-0.5">
                                    <span class="block text-sm font-medium {notice.tone === 'danger' ? 'text-destructive' : ''}">{notice.title}</span>
                                    {#if notice.detail}<span class="block text-xs text-muted-foreground">{notice.detail}</span>{/if}
                                    {#if notice.at}<span class="block text-[11px] text-muted-foreground">{when(notice.at)}</span>{/if}
                                </span>
                            </button>
                        </li>
                    {/each}
                </ul>
            {/if}
        </Popover.Content>
    </Popover.Portal>
</Popover.Root>
