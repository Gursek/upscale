<script lang="ts">
    import { onMount } from "svelte";
    import { apiJson } from "$lib/api";
    import { MODULE_LABELS, ROLE_LABELS } from "$lib/permissions";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import AppQuickNav from "$lib/components/AppQuickNav.svelte";
    import { KeyRound, Loader2, Lock, Pencil, Plus, UserCog } from "lucide-svelte";

    interface StaffMember {
        membership_id: number;
        display_name: string;
        username: string | null;
        email: string | null;
        role: string;
        status: string;
        modules: string[];
        uses_role_preset: boolean;
        has_pin: boolean;
        must_change_password: boolean;
    }
    interface RoleOption { role: string; preset: string[]; allowed_modules: string[] }
    interface Options { roles: RoleOption[]; modules: { key: string; description: string }[] }

    let staff = $state<StaffMember[]>([]);
    let options = $state<Options>({ roles: [], modules: [] });
    let loading = $state(true);
    let error = $state("");
    let message = $state("");

    // Create / edit dialog
    let dialogOpen = $state(false);
    let editing = $state<StaffMember | null>(null);
    let form = $state({
        display_name: "",
        username: "",
        role: "cashier",
        modules: [] as string[],
        temporary_password: "",
        pin: "",
    });
    let saving = $state(false);
    let formError = $state("");

    // Reset password / PIN dialog
    let credentialOpen = $state(false);
    let credentialMode = $state<"password" | "pin">("password");
    let credentialTarget = $state<StaffMember | null>(null);
    let credentialValue = $state("");

    let roleOption = $derived(options.roles.find((r) => r.role === form.role));

    onMount(load);

    async function load() {
        loading = true;
        try {
            [staff, options] = await Promise.all([
                apiJson<StaffMember[]>("/staff/"),
                apiJson<Options>("/staff/options"),
            ]);
        } catch (e: any) {
            error = e.message;
        } finally {
            loading = false;
        }
    }

    function flash(text: string) {
        message = text;
        setTimeout(() => (message = ""), 3000);
    }

    function presetFor(role: string) {
        return [...(options.roles.find((r) => r.role === role)?.preset ?? [])];
    }

    function openCreate() {
        editing = null;
        form = { display_name: "", username: "", role: "cashier", modules: presetFor("cashier"), temporary_password: "", pin: "" };
        formError = "";
        dialogOpen = true;
    }

    function openEdit(member: StaffMember) {
        editing = member;
        form = { display_name: member.display_name, username: member.username ?? "", role: member.role, modules: [...member.modules], temporary_password: "", pin: "" };
        formError = "";
        dialogOpen = true;
    }

    function changeRole(role: string) {
        form.role = role;
        form.modules = presetFor(role);
    }

    function toggleModule(key: string, on: boolean) {
        form.modules = on ? [...new Set([...form.modules, key])] : form.modules.filter((m) => m !== key);
    }

    function matchesPreset() {
        const preset = presetFor(form.role).sort().join(",");
        return [...form.modules].sort().join(",") === preset;
    }

    async function save() {
        saving = true;
        formError = "";
        // Send null when the boxes still match the role preset, so future
        // preset changes reach this person automatically.
        const modules = matchesPreset() ? null : form.modules;
        try {
            if (editing) {
                await apiJson(`/staff/${editing.membership_id}`, {
                    method: "PATCH",
                    body: JSON.stringify({ display_name: form.display_name, role: form.role, modules }),
                });
                flash(`${form.display_name} updated`);
            } else {
                await apiJson("/staff/", {
                    method: "POST",
                    body: JSON.stringify({
                        display_name: form.display_name,
                        username: form.username,
                        role: form.role,
                        modules,
                        temporary_password: form.temporary_password,
                        ...(form.pin ? { pin: form.pin } : {}),
                    }),
                });
                flash(`${form.display_name} can now sign in as “${form.username.toLowerCase()}”`);
            }
            dialogOpen = false;
            await load();
        } catch (e: any) {
            formError = e.message;
        } finally {
            saving = false;
        }
    }

    async function setStatus(member: StaffMember, status: "active" | "suspended") {
        try {
            await apiJson(`/staff/${member.membership_id}`, {
                method: "PATCH",
                body: JSON.stringify({ status }),
            });
            flash(status === "suspended" ? `${member.display_name} suspended and signed out` : `${member.display_name} reactivated`);
            await load();
        } catch (e: any) {
            error = e.message;
        }
    }

    function openCredential(member: StaffMember, mode: "password" | "pin") {
        credentialTarget = member;
        credentialMode = mode;
        credentialValue = "";
        formError = "";
        credentialOpen = true;
    }

    async function saveCredential() {
        if (!credentialTarget) return;
        saving = true;
        formError = "";
        try {
            if (credentialMode === "password") {
                await apiJson(`/staff/${credentialTarget.membership_id}/reset-password`, {
                    method: "POST",
                    body: JSON.stringify({ temporary_password: credentialValue }),
                });
                flash(`Temporary password set. ${credentialTarget.display_name} must change it at next sign-in.`);
            } else {
                await apiJson(`/staff/${credentialTarget.membership_id}/pin`, {
                    method: "PUT",
                    body: JSON.stringify({ pin: credentialValue }),
                });
                flash(`PIN set for ${credentialTarget.display_name}`);
            }
            credentialOpen = false;
            await load();
        } catch (e: any) {
            formError = e.message;
        } finally {
            saving = false;
        }
    }
</script>

<svelte:head><title>Staff & access · UpScale POS</title></svelte:head>

<div class="min-h-screen bg-muted/30">
    <header class="bg-background border-b px-4 py-3 flex items-center gap-3 sticky top-0 z-10">
        <UserCog class="size-5 text-primary" />
        <h1 class="min-w-0 flex-1 truncate font-semibold text-sm">Staff & access</h1>
        <AppQuickNav current="/staff" />
    </header>

    {#if error}<div class="bg-destructive/10 text-destructive text-sm px-4 py-2 text-center" role="alert">{error}</div>{/if}
    {#if message}<div class="bg-green-500/10 text-green-700 text-sm px-4 py-2 text-center" role="status">{message}</div>{/if}

    <main class="max-w-4xl mx-auto p-4 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-sm text-muted-foreground max-w-xl">
                Give each person their own sign-in so the activity log shows who made each sale, void and stock change.
            </p>
            <Button onclick={openCreate}><Plus class="size-4 mr-1" /> Add staff</Button>
        </div>

        {#if loading}
            <div class="flex justify-center h-40 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
        {:else}
            <ul class="space-y-2" aria-label="Staff members">
                {#each staff as member (member.membership_id)}
                    <li class="bg-background rounded-xl border p-4 flex flex-wrap items-start gap-3 {member.status === 'suspended' ? 'opacity-60' : ''}">
                        <div class="flex-1 min-w-48">
                            <div class="flex items-center gap-2 flex-wrap">
                                <p class="font-semibold text-sm">{member.display_name}</p>
                                <Badge variant="outline" class="text-xs">{ROLE_LABELS[member.role] ?? member.role}</Badge>
                                {#if member.status === "suspended"}<Badge variant="destructive" class="text-xs">Suspended</Badge>{/if}
                                {#if member.must_change_password}<Badge variant="secondary" class="text-xs">Temporary password</Badge>{/if}
                            </div>
                            <p class="text-xs text-muted-foreground mt-1">
                                {member.username ?? member.email}{member.has_pin ? " · PIN set" : ""}
                            </p>
                            <p class="text-xs mt-2">
                                {#if member.role === "owner"}
                                    Full access
                                {:else}
                                    {member.modules.map((m) => MODULE_LABELS[m] ?? m).join(" · ") || "No modules"}
                                    {#if !member.uses_role_preset}<span class="text-muted-foreground"> (customised)</span>{/if}
                                {/if}
                            </p>
                        </div>
                        <div class="flex flex-wrap gap-1">
                            {#if member.role !== "owner"}
                                <Button variant="outline" size="sm" onclick={() => openEdit(member)}><Pencil class="size-4 mr-1" /> Access</Button>
                                <Button variant="outline" size="sm" onclick={() => openCredential(member, "password")}><KeyRound class="size-4 mr-1" /> Password</Button>
                            {/if}
                            <Button variant="outline" size="sm" onclick={() => openCredential(member, "pin")}><Lock class="size-4 mr-1" /> PIN</Button>
                            {#if member.role !== "owner"}
                                {#if member.status === "active"}
                                    <Button variant="ghost" size="sm" class="text-destructive" onclick={() => setStatus(member, "suspended")}>Suspend</Button>
                                {:else}
                                    <Button variant="ghost" size="sm" onclick={() => setStatus(member, "active")}>Reactivate</Button>
                                {/if}
                            {/if}
                        </div>
                    </li>
                {/each}
            </ul>
        {/if}
    </main>
</div>

<Dialog.Root bind:open={dialogOpen}>
    <Dialog.Content class="max-w-md max-h-[90vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>{editing ? `Access for ${editing.display_name}` : "Add staff member"}</Dialog.Title>
            <Dialog.Description>
                Pick a role to start from, then switch modules on or off.
            </Dialog.Description>
        </Dialog.Header>

        <form class="space-y-4 py-2" onsubmit={(e) => { e.preventDefault(); void save(); }}>
            <div class="space-y-1">
                <Label for="staff-name">Name</Label>
                <Input id="staff-name" bind:value={form.display_name} placeholder="e.g. Ana Santos" />
            </div>
            {#if !editing}
                <div class="space-y-1">
                    <Label for="staff-username">Username</Label>
                    <Input id="staff-username" bind:value={form.username} placeholder="e.g. ana" autocapitalize="none" autocomplete="off" aria-describedby="username-help" />
                    <p id="username-help" class="text-xs text-muted-foreground">Lowercase letters, numbers, dot, dash or underscore.</p>
                </div>
            {/if}

            <div class="space-y-1">
                <Label for="staff-role">Role</Label>
                <select
                    id="staff-role"
                    class="h-10 w-full rounded-md border bg-background px-3 text-sm"
                    value={form.role}
                    onchange={(e) => changeRole((e.currentTarget as HTMLSelectElement).value)}
                >
                    {#each options.roles as option}
                        <option value={option.role}>{ROLE_LABELS[option.role] ?? option.role}</option>
                    {/each}
                </select>
            </div>

            <fieldset class="space-y-2">
                <legend class="text-sm font-medium">Modules</legend>
                {#each options.modules as module}
                    {@const allowed = roleOption?.allowed_modules.includes(module.key) ?? false}
                    <label class="flex items-start gap-2 text-sm {allowed ? '' : 'opacity-50'}">
                        <input
                            type="checkbox"
                            class="mt-1 size-4"
                            checked={form.modules.includes(module.key)}
                            disabled={!allowed}
                            onchange={(e) => toggleModule(module.key, (e.currentTarget as HTMLInputElement).checked)}
                        />
                        <span>
                            <span class="font-medium">{MODULE_LABELS[module.key] ?? module.key}</span>
                            <span class="block text-xs text-muted-foreground">{module.description}</span>
                        </span>
                    </label>
                {/each}
                {#if form.role === "auditor"}
                    <p class="text-xs text-muted-foreground">Auditors get read-only modules only.</p>
                {/if}
                <p class="text-xs text-muted-foreground">
                    {#if form.role === "manager"}
                        Managers can also void sales, run Z-readings and manage terminals. Settings and staff stay with the owner.
                    {:else}
                        Voids and Z-readings stay with managers and the owner. Settings and staff stay with the owner.
                    {/if}
                </p>
            </fieldset>

            {#if !editing}
                <div class="space-y-1">
                    <Label for="staff-password">Temporary password</Label>
                    <Input id="staff-password" type="text" autocomplete="off" bind:value={form.temporary_password} aria-describedby="temp-help" />
                    <p id="temp-help" class="text-xs text-muted-foreground">8+ characters with an uppercase letter, a number and a symbol. They must change it at first sign-in.</p>
                </div>
                <div class="space-y-1">
                    <Label for="staff-pin">Quick-switch PIN <span class="text-muted-foreground">(optional, 4–6 digits)</span></Label>
                    <Input id="staff-pin" inputmode="numeric" autocomplete="off" maxlength={6} bind:value={form.pin} />
                </div>
            {/if}

            {#if formError}<p class="text-sm text-destructive" role="alert">{formError}</p>{/if}
            <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (dialogOpen = false)}>Cancel</Button>
                <Button type="submit" disabled={saving || !form.display_name || (!editing && (!form.username || !form.temporary_password))}>
                    {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                    {editing ? "Save access" : "Create account"}
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={credentialOpen}>
    <Dialog.Content class="max-w-sm">
        <Dialog.Header>
            <Dialog.Title>
                {credentialMode === "password" ? "Set temporary password" : "Set quick-switch PIN"}
            </Dialog.Title>
            <Dialog.Description>
                {#if credentialMode === "password"}
                    {credentialTarget?.display_name} will be signed out and must choose a new password at next sign-in.
                {:else}
                    {credentialTarget?.display_name} can take over a signed-in terminal with their username and this PIN.
                {/if}
            </Dialog.Description>
        </Dialog.Header>
        <form class="space-y-3" onsubmit={(e) => { e.preventDefault(); void saveCredential(); }}>
            <Label for="credential-value">{credentialMode === "password" ? "Temporary password" : "PIN (4–6 digits)"}</Label>
            <Input
                id="credential-value"
                type="text"
                autocomplete="off"
                inputmode={credentialMode === "pin" ? "numeric" : "text"}
                maxlength={credentialMode === "pin" ? 6 : undefined}
                bind:value={credentialValue}
            />
            {#if formError}<p class="text-sm text-destructive" role="alert">{formError}</p>{/if}
            <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (credentialOpen = false)}>Cancel</Button>
                <Button type="submit" disabled={saving || !credentialValue}>
                    {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                    Save
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>
