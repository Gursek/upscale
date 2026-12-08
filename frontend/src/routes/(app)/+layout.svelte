<script lang="ts">
    import { page } from "$app/state";
    import { auth } from "$lib/stores/auth";
    import AppSidebar from "$lib/components/AppSidebar.svelte";
    import AppTabBar from "$lib/components/AppTabBar.svelte";
    import { isActive } from "$lib/navigation";

    let { children } = $props();

    // Someone who must change their password sees only that page.
    let showNav = $derived(!!$auth && !$auth.must_change_password);
    let onPos = $derived(isActive(page.url.pathname, "/pos"));
</script>

<!-- Desktop: sidebar (an icon rail on tablets and on the POS). Phones: a bottom tab bar. -->
<div class="md:flex {showNav ? 'app-shell' : ''}">
    {#if showNav}<AppSidebar compact={onPos} />{/if}
    <div class="min-w-0 flex-1 pb-[var(--app-bottom-nav,0px)]">
        {@render children()}
    </div>
    {#if showNav}<AppTabBar />{/if}
</div>
