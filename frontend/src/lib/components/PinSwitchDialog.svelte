<script lang="ts">
    import { apiJson } from "$lib/api";
    import { auth } from "$lib/stores/auth";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Loader2 } from "lucide-svelte";

    let { open = $bindable(false) }: { open?: boolean } = $props();

    let username = $state("");
    let pin = $state("");
    let error = $state("");
    let loading = $state(false);

    $effect(() => {
        if (open) {
            username = "";
            pin = "";
            error = "";
        }
    });

    async function switchUser() {
        loading = true;
        error = "";
        try {
            const res = await apiJson<any>("/auth/pin-switch", {
                method: "POST",
                body: JSON.stringify({ username, pin }),
            });
            auth.login(res.user, res.access_token, res.refresh_token);
            // Reload so the shift, terminal and cart state belong to the new person.
            window.location.reload();
        } catch (e: any) {
            error = e.message;
            pin = "";
        } finally {
            loading = false;
        }
    }
</script>

<Dialog.Root bind:open>
    <Dialog.Content class="max-w-sm">
        <Dialog.Header>
            <Dialog.Title>Switch cashier</Dialog.Title>
            <Dialog.Description>
                Enter your username and PIN to take over this terminal. Sales from now on are recorded under your name.
            </Dialog.Description>
        </Dialog.Header>
        <form class="space-y-3" onsubmit={(e) => { e.preventDefault(); void switchUser(); }}>
            <div class="space-y-1">
                <Label for="switch-username">Username</Label>
                <Input id="switch-username" autocapitalize="none" autocomplete="off" bind:value={username} />
            </div>
            <div class="space-y-1">
                <Label for="switch-pin">PIN</Label>
                <Input id="switch-pin" type="password" inputmode="numeric" autocomplete="off" maxlength={6} bind:value={pin} />
            </div>
            {#if error}<p class="text-sm text-destructive" role="alert">{error}</p>{/if}
            <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (open = false)}>Cancel</Button>
                <Button type="submit" disabled={loading || !username || pin.length < 4}>
                    {#if loading}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                    Switch
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>
