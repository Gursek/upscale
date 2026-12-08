<script lang="ts">
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import { Ellipsis, LogOut } from "lucide-svelte";
    import * as Sheet from "$lib/components/ui/sheet";
    import { revokeCurrentSession } from "$lib/api";
    import { auth } from "$lib/stores/auth";
    import { canOpen } from "$lib/permissions";
    import { NAV_FOOTER, NAV_GROUPS, PHONE_TABS, isActive } from "$lib/navigation";

    let moreOpen = $state(false);

    let tabs = $derived(PHONE_TABS.filter((t) => canOpen($auth, t.path)));
    let tabPaths = $derived(new Set(tabs.map((t) => t.path)));
    // Under More: every page that is not already a tab, in the sidebar's groups.
    let moreGroups = $derived(
        [...NAV_GROUPS, { label: "You", links: NAV_FOOTER }]
            .map((group) => ({
                ...group,
                links: group.links.filter((l) => !tabPaths.has(l.path) && canOpen($auth, l.path)),
            }))
            .filter((group) => group.links.length > 0)
    );
    let moreActive = $derived(
        !tabs.some((t) => isActive(page.url.pathname, t.path))
    );

    function open(path: string) {
        moreOpen = false;
        void goto(path);
    }

    async function signOut() {
        moreOpen = false;
        await revokeCurrentSession();
        auth.logout();
        await goto("/login", { replaceState: true });
    }
</script>

<nav
    class="fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden print:hidden"
    aria-label="Main"
>
    <div class="flex h-16">
        {#each tabs as tab (tab.path)}
            {@const Icon = tab.icon}
            {@const active = isActive(page.url.pathname, tab.path)}
            <a
                href={tab.path}
                class="flex flex-1 flex-col items-center justify-center gap-1 text-[11px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring
                    {active ? 'font-semibold text-primary' : 'text-muted-foreground'}"
                aria-current={active ? "page" : undefined}
            >
                <Icon class="size-[22px]" />
                {tab.label}
            </a>
        {/each}
        <button
            class="flex flex-1 flex-col items-center justify-center gap-1 text-[11px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring
                {moreActive ? 'font-semibold text-primary' : 'text-muted-foreground'}"
            aria-haspopup="dialog"
            aria-expanded={moreOpen}
            onclick={() => (moreOpen = true)}
        >
            <Ellipsis class="size-[22px]" />
            More
        </button>
    </div>
</nav>

<Sheet.Root bind:open={moreOpen}>
    <Sheet.Content side="bottom" class="max-h-[85dvh] gap-0 rounded-t-2xl px-3 pt-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Sheet.Header class="px-3 pb-2">
            <Sheet.Title>More</Sheet.Title>
        </Sheet.Header>
        <div class="flex flex-col gap-3 overflow-y-auto">
            {#each moreGroups as group (group.label)}
                <div>
                    <p class="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{group.label}</p>
                    {#each group.links as item (item.path)}
                        {@const Icon = item.icon}
                        {@const active = isActive(page.url.pathname, item.path)}
                        <button
                            class="flex h-12 w-full items-center gap-3 rounded-lg px-3 text-left text-[15px]
                                {active ? 'bg-primary/10 font-semibold text-primary' : 'hover:bg-muted'}"
                            aria-current={active ? "page" : undefined}
                            onclick={() => open(item.path)}
                        >
                            <Icon class="size-5 shrink-0" />
                            {item.label}
                        </button>
                    {/each}
                </div>
            {/each}
            <button class="flex h-12 w-full items-center gap-3 rounded-lg px-3 text-left text-[15px] text-destructive hover:bg-destructive/10" onclick={signOut}>
                <LogOut class="size-5 shrink-0" />
                Sign out
            </button>
        </div>
    </Sheet.Content>
</Sheet.Root>
