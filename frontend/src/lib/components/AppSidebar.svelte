<script lang="ts">
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import { LogOut } from "lucide-svelte";
    import { revokeCurrentSession } from "$lib/api";
    import { auth } from "$lib/stores/auth";
    import { canOpen, ROLE_LABELS } from "$lib/permissions";
    import { NAV_FOOTER, NAV_GROUPS, isActive, type NavLink } from "$lib/navigation";

    /** compact: always the narrow icon rail (the POS wants the room). Otherwise the
     *  rail on tablets and the full sidebar from the lg breakpoint up. */
    let { compact = false }: { compact?: boolean } = $props();

    let groups = $derived(
        NAV_GROUPS.map((group) => ({ ...group, links: group.links.filter((l) => canOpen($auth, l.path)) }))
            .filter((group) => group.links.length > 0)
    );
    let footer = $derived(NAV_FOOTER.filter((l) => canOpen($auth, l.path)));
    let initial = $derived(($auth?.business_name ?? "U").trim().charAt(0).toUpperCase() || "U");

    // Text that only shows in the full sidebar; the rail keeps it for screen readers.
    let wide = $derived(compact ? "sr-only" : "sr-only lg:not-sr-only");

    async function signOut() {
        await revokeCurrentSession();
        auth.logout();
        await goto("/login", { replaceState: true });
    }
</script>

{#snippet navLink(item: NavLink)}
    {@const Icon = item.icon}
    {@const active = isActive(page.url.pathname, item.path)}
    <a
        href={item.path}
        data-tour={item.path === "/settings" ? "settings" : undefined}
        class="flex h-10 items-center gap-3 rounded-lg px-3 text-sm transition-colors
            focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring
            {compact ? 'justify-center' : 'justify-center lg:justify-start'}
            {active ? 'bg-primary/10 font-semibold text-primary' : 'text-foreground/80 hover:bg-muted hover:text-foreground'}"
        aria-current={active ? "page" : undefined}
        title={item.label}
    >
        <Icon class="size-[18px] shrink-0" />
        <span class="{wide} truncate">{item.label}</span>
    </a>
{/snippet}

<aside
    class="sticky top-0 hidden h-dvh shrink-0 flex-col border-r bg-background md:flex print:hidden
        {compact ? 'w-[72px]' : 'w-[72px] lg:w-60'}"
    aria-label="Main"
>
    <a href="/dashboard" class="flex h-16 shrink-0 items-center gap-3 border-b px-4 {compact ? 'justify-center' : 'justify-center lg:justify-start'}" title={$auth?.business_name}>
        <span class="grid size-9 shrink-0 place-items-center rounded-lg bg-primary text-base font-bold text-primary-foreground" aria-hidden="true">{initial}</span>
        <span class="{wide} min-w-0">
            <span class="block truncate text-sm font-semibold">{$auth?.business_name ?? "UpScale POS"}</span>
            <span class="block truncate text-xs text-muted-foreground">{$auth?.context.branch_name ?? "All branches"}</span>
        </span>
    </a>

    <nav class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-3 py-4" aria-label="Pages">
        {#each groups as group (group.label)}
            <div class="flex flex-col gap-0.5">
                <p class="{compact ? 'sr-only' : 'sr-only lg:not-sr-only'} px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{group.label}</p>
                {#each group.links as item (item.path)}
                    {@render navLink(item)}
                {/each}
            </div>
        {/each}
    </nav>

    <div class="flex shrink-0 flex-col gap-0.5 border-t px-3 py-3">
        {#each footer as item (item.path)}
            {@render navLink(item)}
        {/each}
        <div class="mt-2 flex items-center gap-2 {compact ? 'justify-center' : 'justify-center lg:justify-between lg:pl-3'}">
            <span class="{wide} min-w-0">
                <span class="block truncate text-sm font-medium">{$auth?.display_name}</span>
                <span class="block truncate text-xs text-muted-foreground">{ROLE_LABELS[$auth?.context.role ?? ""] ?? ""}</span>
            </span>
            <button
                class="grid size-10 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label="Sign out"
                title="Sign out"
                onclick={signOut}
            >
                <LogOut class="size-[18px]" />
            </button>
        </div>
    </div>
</aside>
