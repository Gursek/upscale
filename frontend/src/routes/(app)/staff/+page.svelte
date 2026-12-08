<script lang="ts">
    import { onMount } from "svelte";
    import { apiJson } from "$lib/api";
    import { MODULE_LABELS, ROLE_LABELS } from "$lib/permissions";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import * as DropdownMenu from "$lib/components/ui/dropdown-menu";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import { Check, Ellipsis, KeyRound, Loader2, Lock, Minus, Pencil, Plus, Search, UserCheck, UserX, Users } from "lucide-svelte";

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

    // People / Roles views
    let activeTab = $state<"people" | "roles">("people");
    let search = $state("");
    let roleFilter = $state("all");
    let activeCount = $derived(staff.filter((m) => m.status === "active").length);
    let suspendedCount = $derived(staff.filter((m) => m.status === "suspended").length);
    let filteredStaff = $derived.by(() => {
        const term = search.trim().toLowerCase();
        return staff.filter((m) =>
            (roleFilter === "all" || m.role === roleFilter)
            && (!term || [m.display_name, m.username, m.email].some((v) => v?.toLowerCase().includes(term)))
        );
    });
    let roleColumns = $derived(["owner", ...options.roles.map((r) => r.role)]);

    const ROLE_STYLES: Record<string, string> = {
        owner: "border-primary/30 bg-primary/10 text-primary",
        manager: "border-blue-500/30 bg-blue-500/10 text-blue-700",
        cashier: "border-green-500/30 bg-green-500/10 text-green-700",
        stock_counter: "border-amber-500/30 bg-amber-500/10 text-amber-700",
        auditor: "border-violet-500/30 bg-violet-500/10 text-violet-700",
    };

    function roleCount(role: string) {
        return staff.filter((m) => m.role === role && m.status === "active").length;
    }

    /** "on" = in the role's starting set, "optional" = can be switched on, "off" = never. */
    function moduleAccess(role: string, key: string): "on" | "optional" | "off" {
        if (role === "owner") return "on";
        const option = options.roles.find((r) => r.role === role);
        if (option?.preset.includes(key)) return "on";
        return option?.allowed_modules.includes(key) ? "optional" : "off";
    }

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

<div class="min-h-app bg-muted/30">
    <PageHeader title="Staff & access" subtitle="Who can sign in, and what they can open" />

    {#if error}<div class="bg-destructive/10 text-destructive text-sm px-4 py-2 text-center" role="alert">{error}</div>{/if}
    {#if message}<div class="bg-green-500/10 text-green-700 text-sm px-4 py-2 text-center" role="status">{message}</div>{/if}

    <main class="max-w-5xl mx-auto p-4 space-y-4">
        <div class="flex flex-wrap items-center gap-2">
            <div class="inline-flex rounded-lg border bg-background p-0.5" role="tablist" aria-label="Staff view">
                {#each [{ value: "people", label: "People" }, { value: "roles", label: "Roles" }] as tab (tab.value)}
                    <button
                        type="button"
                        role="tab"
                        aria-selected={activeTab === tab.value}
                        class="h-8 rounded-md px-3 text-sm transition-colors {activeTab === tab.value ? 'bg-primary font-semibold text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}"
                        onclick={() => (activeTab = tab.value as "people" | "roles")}
                    >{tab.label}</button>
                {/each}
            </div>
            {#if !loading}
                <p class="text-sm text-muted-foreground">
                    {activeCount} active{suspendedCount ? ` · ${suspendedCount} suspended` : ""}
                </p>
            {/if}
            <Button class="ml-auto" onclick={openCreate}><Plus class="size-4" /> Add staff</Button>
        </div>

        {#if loading}
            <div class="flex justify-center h-40 items-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
        {:else if activeTab === "people"}
            <div class="flex flex-wrap gap-2">
                <div class="relative min-w-48 flex-1">
                    <Search class="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                    <Input class="pl-9" type="search" placeholder="Search name or username" aria-label="Search staff" bind:value={search} />
                </div>
                <select
                    class="h-9 rounded-md border bg-background px-3 text-sm"
                    aria-label="Filter by role"
                    bind:value={roleFilter}
                >
                    <option value="all">All roles</option>
                    {#each roleColumns as role}
                        <option value={role}>{ROLE_LABELS[role] ?? role}</option>
                    {/each}
                </select>
            </div>

            {#if filteredStaff.length === 0}
                <div class="flex h-40 flex-col items-center justify-center gap-2 rounded-xl border bg-background text-muted-foreground">
                    <Users class="size-8" />
                    <p class="text-sm">No one matches your search</p>
                </div>
            {:else}
                <div class="overflow-hidden rounded-xl border bg-background">
                    <div class="hidden grid-cols-[minmax(0,1.2fr)_8rem_minmax(0,1.6fr)_auto] gap-4 border-b bg-muted/40 px-4 py-2 text-xs font-medium text-muted-foreground md:grid">
                        <span>Name</span><span>Role</span><span>Access</span><span class="w-9"><span class="sr-only">Actions</span></span>
                    </div>
                    <ul class="divide-y" aria-label="Staff members">
                        {#each filteredStaff as member (member.membership_id)}
                            <li class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 px-4 py-3 md:grid-cols-[minmax(0,1.2fr)_8rem_minmax(0,1.6fr)_auto] {member.status === 'suspended' ? 'bg-muted/30' : ''}">
                                <div class="min-w-0 {member.status === 'suspended' ? 'opacity-60' : ''}">
                                    <p class="truncate text-sm font-medium">{member.display_name}</p>
                                    <p class="truncate text-xs text-muted-foreground">
                                        {member.username ?? member.email}{member.has_pin ? " · PIN set" : ""}
                                    </p>
                                </div>
                                <div class="col-start-1 row-start-2 flex flex-wrap items-center gap-1 md:col-start-auto md:row-start-auto">
                                    <span class="inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium {ROLE_STYLES[member.role] ?? 'text-muted-foreground'}">
                                        {ROLE_LABELS[member.role] ?? member.role}
                                    </span>
                                    {#if member.status === "suspended"}<Badge variant="destructive" class="text-xs">Suspended</Badge>{/if}
                                    {#if member.must_change_password}<Badge variant="secondary" class="text-xs">Temp password</Badge>{/if}
                                </div>
                                <p class="col-span-2 row-start-3 min-w-0 text-xs text-muted-foreground md:col-span-1 md:row-start-auto md:text-sm {member.status === 'suspended' ? 'opacity-60' : ''}">
                                    {#if member.role === "owner"}
                                        <span class="text-foreground">Full access</span>
                                    {:else}
                                        <span class="line-clamp-2 md:text-foreground">{member.modules.map((m) => MODULE_LABELS[m] ?? m).join(" · ") || "No modules"}</span>
                                        {#if !member.uses_role_preset}<span class="text-xs text-muted-foreground">Customised</span>{/if}
                                    {/if}
                                </p>
                                <div class="col-start-2 row-span-2 row-start-1 md:col-start-auto md:row-span-1 md:row-start-auto">
                                    <DropdownMenu.Root>
                                        <DropdownMenu.Trigger>
                                            {#snippet child({ props })}
                                                <Button {...props} variant="ghost" size="icon" class="size-9" aria-label="Actions for {member.display_name}">
                                                    <Ellipsis class="size-4" />
                                                </Button>
                                            {/snippet}
                                        </DropdownMenu.Trigger>
                                        <DropdownMenu.Content align="end">
                                            {#if member.role !== "owner"}
                                                <DropdownMenu.Item onSelect={() => openEdit(member)}><Pencil /> Edit access</DropdownMenu.Item>
                                                <DropdownMenu.Item onSelect={() => openCredential(member, "password")}><KeyRound /> Reset password</DropdownMenu.Item>
                                            {/if}
                                            <DropdownMenu.Item onSelect={() => openCredential(member, "pin")}><Lock /> {member.has_pin ? "Change PIN" : "Set PIN"}</DropdownMenu.Item>
                                            {#if member.role !== "owner"}
                                                <DropdownMenu.Separator />
                                                {#if member.status === "active"}
                                                    <DropdownMenu.Item variant="destructive" onSelect={() => setStatus(member, "suspended")}><UserX /> Suspend</DropdownMenu.Item>
                                                {:else}
                                                    <DropdownMenu.Item onSelect={() => setStatus(member, "active")}><UserCheck /> Reactivate</DropdownMenu.Item>
                                                {/if}
                                            {/if}
                                        </DropdownMenu.Content>
                                    </DropdownMenu.Root>
                                </div>
                            </li>
                        {/each}
                    </ul>
                </div>
            {/if}
            <p class="text-xs text-muted-foreground">
                Give each person their own sign-in so the activity log shows who made each sale, void and stock change.
            </p>
        {:else}
            <section class="rounded-xl border bg-background">
                <div class="p-4 pb-3">
                    <h2 class="font-semibold">What each role opens</h2>
                    <p class="text-sm text-muted-foreground">The starting access for each role. You can switch optional modules on for one person under Edit access.</p>
                </div>
                <div class="overflow-x-auto">
                    <table class="w-full text-sm">
                        <thead>
                            <tr class="border-y bg-muted/40 text-xs text-muted-foreground">
                                <th class="min-w-44 px-4 py-2 text-left font-medium">Module</th>
                                {#each roleColumns as role}
                                    <th class="px-3 py-2 text-center font-medium whitespace-nowrap">
                                        <span class="inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium {ROLE_STYLES[role] ?? ''}">{ROLE_LABELS[role] ?? role}</span>
                                        <span class="mt-0.5 block font-normal">{roleCount(role)} active</span>
                                    </th>
                                {/each}
                            </tr>
                        </thead>
                        <tbody class="divide-y">
                            {#each options.modules as module (module.key)}
                                <tr>
                                    <td class="px-4 py-2.5">
                                        <p class="font-medium">{MODULE_LABELS[module.key] ?? module.key}</p>
                                        <p class="text-xs text-muted-foreground">{module.description}</p>
                                    </td>
                                    {#each roleColumns as role}
                                        {@const access = moduleAccess(role, module.key)}
                                        <td class="px-3 py-2.5 text-center">
                                            {#if access === "on"}
                                                <Check class="mx-auto size-4 text-green-600" aria-label="Included" />
                                            {:else if access === "optional"}
                                                <span class="text-xs text-muted-foreground">Optional</span>
                                            {:else}
                                                <Minus class="mx-auto size-4 text-muted-foreground/50" aria-label="Not available" />
                                            {/if}
                                        </td>
                                    {/each}
                                </tr>
                            {/each}
                        </tbody>
                    </table>
                </div>
                <p class="border-t px-4 py-3 text-xs text-muted-foreground">
                    Managers can also void sales, run Z-Readings and manage terminals. Settings and staff stay with the owner.
                </p>
            </section>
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
