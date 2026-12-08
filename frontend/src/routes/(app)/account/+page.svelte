<script lang="ts">
    import { goto } from "$app/navigation";
    import { apiJson, revokeCurrentSession } from "$lib/api";
    import { auth } from "$lib/stores/auth";
    import { homePath, ROLE_LABELS } from "$lib/permissions";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import AppQuickNav from "$lib/components/AppQuickNav.svelte";
    import { KeyRound, Loader2, LogOut, UserRound } from "lucide-svelte";

    let currentPassword = $state("");
    let newPassword = $state("");
    let confirmPassword = $state("");
    let saving = $state(false);
    let error = $state("");
    let message = $state("");

    let mustChange = $derived(Boolean($auth?.must_change_password));
    let mismatch = $derived(confirmPassword.length > 0 && newPassword !== confirmPassword);

    async function changePassword() {
        error = "";
        message = "";
        if (newPassword !== confirmPassword) {
            error = "The new passwords do not match";
            return;
        }
        saving = true;
        const wasForced = mustChange;
        try {
            await apiJson("/auth/change-password", {
                method: "POST",
                body: JSON.stringify({
                    current_password: currentPassword,
                    new_password: newPassword,
                }),
            });
            const user = await apiJson<any>("/auth/me");
            auth.set(user);
            currentPassword = newPassword = confirmPassword = "";
            if (wasForced) {
                await goto(homePath(user), { replaceState: true });
                return;
            }
            message = "Password changed";
        } catch (e: any) {
            error = e.message;
        } finally {
            saving = false;
        }
    }

    async function signOut() {
        await revokeCurrentSession();
        auth.logout();
        await goto("/login", { replaceState: true });
    }
</script>

<svelte:head><title>My account · UpScale POS</title></svelte:head>

<div class="min-h-screen bg-muted/30">
    <header class="bg-background border-b px-4 py-3 flex items-center gap-3 sticky top-0 z-10">
        <UserRound class="size-5 text-primary" />
        <h1 class="min-w-0 flex-1 truncate font-semibold text-sm">My account</h1>
        {#if !mustChange}<AppQuickNav current="/account" />{/if}
    </header>

    <main class="max-w-md mx-auto p-4 space-y-4">
        {#if mustChange}
            <div class="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900" role="status">
                Welcome! Please replace the temporary password your manager gave you before you continue.
            </div>
        {/if}

        <section class="bg-background rounded-xl border p-4 space-y-1" aria-label="Signed in as">
            <p class="font-semibold">{$auth?.display_name}</p>
            <p class="text-sm text-muted-foreground">
                {ROLE_LABELS[$auth?.role ?? ""] ?? $auth?.role}
                · {$auth?.username ?? $auth?.email}
                · {$auth?.context?.organization_name}
            </p>
        </section>

        <form
            class="bg-background rounded-xl border p-4 space-y-3"
            aria-labelledby="change-password-heading"
            onsubmit={(event) => { event.preventDefault(); void changePassword(); }}
        >
            <h2 id="change-password-heading" class="font-semibold text-sm flex items-center gap-2">
                <KeyRound class="size-4" /> Change password
            </h2>
            <div class="space-y-1">
                <Label for="current-password">{mustChange ? "Temporary password" : "Current password"}</Label>
                <Input id="current-password" type="password" autocomplete="current-password" bind:value={currentPassword} />
            </div>
            <div class="space-y-1">
                <Label for="new-password">New password</Label>
                <Input id="new-password" type="password" autocomplete="new-password" bind:value={newPassword} aria-describedby="password-rules" />
                <p id="password-rules" class="text-xs text-muted-foreground">
                    At least 8 characters with an uppercase letter, a number and a symbol.
                </p>
            </div>
            <div class="space-y-1">
                <Label for="confirm-password">Confirm new password</Label>
                <Input
                    id="confirm-password"
                    type="password"
                    autocomplete="new-password"
                    bind:value={confirmPassword}
                    aria-invalid={mismatch}
                    aria-describedby={mismatch ? "confirm-error" : undefined}
                />
                {#if mismatch}<p id="confirm-error" class="text-xs text-destructive">Passwords do not match</p>{/if}
            </div>
            {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}
            {#if message}<p class="text-sm text-green-700" role="status">{message}</p>{/if}
            <Button type="submit" class="w-full" disabled={saving || !currentPassword || !newPassword || mismatch}>
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                Save new password
            </Button>
        </form>

        <Button variant="outline" class="w-full" onclick={signOut}>
            <LogOut class="size-4 mr-1" /> Sign out
        </Button>
    </main>
</div>
