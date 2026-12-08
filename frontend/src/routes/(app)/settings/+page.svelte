<script lang="ts">
    import { onMount } from "svelte";
    import { beforeNavigate } from "$app/navigation";
    import { page } from "$app/state";
    import { auth } from "$lib/stores/auth";
    import { apiJson } from "$lib/api";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import { Beef, Carrot, Check, Fish, Loader2, ShoppingBag, UserRound } from "lucide-svelte";

    type Form = {
        registered_name: string;
        business_name: string;
        business_address: string;
        tin: string;
        vat_status: string;
        sells_meat: boolean;
        sells_fish: boolean;
        sells_retail: boolean;
        sells_veggies: boolean;
        branch_code: string;
        machine_identification_number: string;
        machine_serial_number: string;
        software_license_number: string;
        accreditation_number: string;
        accreditation_date_issued: string;
        accreditation_valid_until: string;
        ptu_number: string;
        ptu_date_issued: string;
        business_day_cutoff: string;
        accredited_supplier_name: string;
        accredited_supplier_tin: string;
        accredited_supplier_branch_code: string;
        accredited_supplier_address: string;
        software_version: string;
    };
    type FieldKey = keyof Form;
    type SectionKey = "business" | "products" | "bir" | "supplier" | "account";

    const SECTIONS: { key: SectionKey; label: string; hint: string; fields: FieldKey[] }[] = [
        {
            key: "business", label: "Business", hint: "Shown on receipts and BIR reports.",
            fields: ["registered_name", "business_name", "business_address", "tin", "vat_status"],
        },
        {
            key: "products", label: "Products sold", hint: "The categories your POS shows.",
            fields: ["sells_meat", "sells_fish", "sells_retail", "sells_veggies"],
        },
        {
            key: "bir", label: "BIR registration", hint: "Printed on invoices and readings.",
            fields: [
                "branch_code", "machine_identification_number", "machine_serial_number", "software_license_number",
                "accreditation_number", "accreditation_date_issued", "accreditation_valid_until",
                "ptu_number", "ptu_date_issued", "business_day_cutoff",
            ],
        },
        {
            key: "supplier", label: "Software supplier", hint: "The accredited developer of this POS.",
            fields: [
                "accredited_supplier_name", "accredited_supplier_tin", "accredited_supplier_branch_code",
                "accredited_supplier_address", "software_version",
            ],
        },
        { key: "account", label: "Sign-in", hint: "The email and password for this account.", fields: [] },
    ];

    const PRODUCT_TYPES = [
        { key: "sells_meat", label: "Meat", icon: Beef },
        { key: "sells_fish", label: "Fish", icon: Fish },
        { key: "sells_retail", label: "Retail products", icon: ShoppingBag },
        { key: "sells_veggies", label: "Vegetables", icon: Carrot },
    ] as const;

    function fromUser(user: any): Form {
        return {
            registered_name: user.registered_name ?? user.business_name ?? "",
            business_name: user.business_name ?? "",
            business_address: user.business_address ?? "",
            tin: user.tin ?? "",
            vat_status: user.vat_status ?? "non_vat",
            sells_meat: Boolean(user.sells_meat),
            sells_fish: Boolean(user.sells_fish),
            sells_retail: Boolean(user.sells_retail),
            sells_veggies: Boolean(user.sells_veggies),
            branch_code: user.branch_code ?? "00000",
            machine_identification_number: user.machine_identification_number ?? "",
            machine_serial_number: user.machine_serial_number ?? "",
            software_license_number: user.software_license_number ?? "",
            accreditation_number: user.accreditation_number ?? "",
            accreditation_date_issued: user.accreditation_date_issued ?? "",
            accreditation_valid_until: user.accreditation_valid_until ?? "",
            ptu_number: user.ptu_number ?? "",
            ptu_date_issued: user.ptu_date_issued ?? "",
            business_day_cutoff: user.business_day_cutoff ?? "00:00",
            accredited_supplier_name: user.accredited_supplier_name ?? "",
            accredited_supplier_tin: user.accredited_supplier_tin ?? "",
            accredited_supplier_branch_code: user.accredited_supplier_branch_code ?? "",
            accredited_supplier_address: user.accredited_supplier_address ?? "",
            software_version: user.software_version ?? "1.0.0",
        };
    }

    let loading = $state(true);
    let loadError = $state("");
    let saving = $state(false);
    let saveError = $state("");
    let savedNote = $state("");
    let email = $state("");
    let form = $state<Form>(fromUser({}));
    let saved = $state<Form>(fromUser({}));
    let missing = $state<string[]>([]);

    const sectionKeys = SECTIONS.map((s) => s.key);
    let section = $state<SectionKey>(
        (sectionKeys.find((k) => k === page.url.searchParams.get("section")) ?? "business") as SectionKey
    );
    let current = $derived(SECTIONS.find((s) => s.key === section)!);

    const same = (a: unknown, b: unknown) =>
        (typeof a === "string" ? a.trim() : a) === (typeof b === "string" ? b.trim() : b);
    let changed = $derived(
        (Object.keys(form) as FieldKey[]).filter((key) => !same(form[key], saved[key]))
    );
    let dirty = $derived(changed.length > 0);
    const sectionChanged = (key: SectionKey) =>
        SECTIONS.find((s) => s.key === key)!.fields.some((f) => changed.includes(f));

    // BIR readiness lists what is still blank; a serial number or a license number will do.
    const needs = (key: FieldKey) =>
        missing.includes(key) ||
        ((key === "machine_serial_number" || key === "software_license_number") && missing.includes("machine_serial_or_license"));
    const sectionNeeds = (key: SectionKey) => SECTIONS.find((s) => s.key === key)!.fields.some(needs);

    let noProducts = $derived(!form.sells_meat && !form.sells_fish && !form.sells_retail && !form.sells_veggies);
    let blocker = $derived(
        !form.business_name.trim() ? "Add a business name to save" : noProducts ? "Pick at least one product type to save" : ""
    );

    onMount(async () => {
        try {
            const user = await apiJson<any>("/auth/me");
            email = user.email ?? "";
            form = fromUser(user);
            saved = fromUser(user);
            missing = user.compliance?.missing_fields ?? [];
        } catch {
            loadError = "Settings could not be loaded. Check your connection and refresh.";
        } finally {
            loading = false;
        }
    });

    beforeNavigate(({ cancel, type }) => {
        if (!dirty || saving) return;
        if (type === "leave") {
            cancel(); // the browser asks before closing the tab
        } else if (!confirm(`You have ${changed.length} unsaved ${changed.length === 1 ? "change" : "changes"}. Leave without saving?`)) {
            cancel();
        }
    });

    // On phones the section list scrolls sideways: keep the chosen one in view.
    function showWhenActive(node: HTMLElement, active: boolean) {
        const show = (on: boolean) => {
            if (on) node.scrollIntoView({ block: "nearest", inline: "nearest" });
        };
        show(active);
        return { update: show };
    }

    function choose(key: SectionKey) {
        section = key;
        const url = new URL(page.url);
        url.searchParams.set("section", key);
        history.replaceState(history.state, "", url);
    }

    function discard() {
        form = { ...saved };
        saveError = "";
    }

    const textOrNull = (value: string) => value.trim() || null;

    async function save() {
        if (blocker) return;
        saving = true;
        saveError = "";
        savedNote = "";
        try {
            const user = await apiJson<any>("/auth/me", {
                method: "PUT",
                body: JSON.stringify({
                    business_name: form.business_name.trim(),
                    registered_name: textOrNull(form.registered_name),
                    business_address: textOrNull(form.business_address),
                    tin: textOrNull(form.tin),
                    vat_status: form.vat_status,
                    branch_code: form.branch_code,
                    machine_identification_number: textOrNull(form.machine_identification_number),
                    machine_serial_number: textOrNull(form.machine_serial_number),
                    software_license_number: textOrNull(form.software_license_number),
                    accreditation_number: textOrNull(form.accreditation_number),
                    accreditation_date_issued: form.accreditation_date_issued || null,
                    accreditation_valid_until: form.accreditation_valid_until || null,
                    ptu_number: textOrNull(form.ptu_number),
                    ptu_date_issued: form.ptu_date_issued || null,
                    accredited_supplier_name: textOrNull(form.accredited_supplier_name),
                    accredited_supplier_address: textOrNull(form.accredited_supplier_address),
                    accredited_supplier_tin: textOrNull(form.accredited_supplier_tin),
                    accredited_supplier_branch_code: textOrNull(form.accredited_supplier_branch_code),
                    software_version: form.software_version.trim() || "1.0.0",
                    business_day_cutoff: form.business_day_cutoff,
                    sells_meat: form.sells_meat,
                    sells_fish: form.sells_fish,
                    sells_retail: form.sells_retail,
                    sells_veggies: form.sells_veggies,
                }),
            });
            auth.update((u) => (u ? { ...u, ...user } : u));
            form = fromUser(user);
            saved = fromUser(user);
            missing = user.compliance?.missing_fields ?? [];
            savedNote = "All changes saved";
        } catch (e: any) {
            saveError = e.message || "Could not save settings";
        } finally {
            saving = false;
        }
    }
</script>

{#snippet field(key: FieldKey, label: string, opts: { type?: string; placeholder?: string; maxlength?: number; help?: string } = {})}
    <div class="space-y-1.5">
        <Label for={key} class="flex items-center gap-2">
            {label}
            {#if needs(key)}<span class="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-800">Needed for BIR</span>{/if}
        </Label>
        <Input
            id={key}
            type={opts.type ?? "text"}
            placeholder={opts.placeholder}
            maxlength={opts.maxlength}
            bind:value={form[key] as string}
            aria-describedby={opts.help ? `${key}-help` : undefined}
        />
        {#if opts.help}<p id="{key}-help" class="text-xs text-muted-foreground">{opts.help}</p>{/if}
    </div>
{/snippet}

<svelte:head><title>Settings · UpScale POS</title></svelte:head>

<div class="min-h-app bg-muted/30">
    <PageHeader title="Settings" subtitle="Business, products and BIR details" />

    {#if loading}
        <div class="flex h-40 items-center justify-center">
            <Loader2 class="size-6 animate-spin text-muted-foreground" />
        </div>
    {:else if loadError}
        <p class="mx-auto max-w-md p-6 text-center text-sm text-destructive" role="alert">{loadError}</p>
    {:else}
        <form
            class="mx-auto flex max-w-5xl flex-col gap-4 p-4 md:flex-row md:items-start md:gap-6 md:p-6"
            onsubmit={(e) => { e.preventDefault(); void save(); }}
        >
            <nav aria-label="Settings sections" class="md:sticky md:top-24 md:w-52 md:shrink-0">
                <div class="-mx-4 flex gap-1 overflow-x-auto px-4 pb-1 md:mx-0 md:flex-col md:overflow-visible md:px-0 md:pb-0">
                    {#each SECTIONS as s (s.key)}
                        {@const active = s.key === section}
                        <button
                            type="button"
                            class="relative flex h-10 shrink-0 items-center gap-2 rounded-lg px-3 text-sm whitespace-nowrap transition-colors
                                focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring
                                {active ? 'bg-primary/10 font-semibold text-primary' : 'text-foreground/80 hover:bg-muted'}"
                            aria-current={active ? "true" : undefined}
                            use:showWhenActive={active}
                            onclick={() => choose(s.key)}
                        >
                            <span class="md:flex-1 md:text-left">{s.label}</span>
                            {#if sectionChanged(s.key)}
                                <span class="size-2 rounded-full bg-amber-500" aria-hidden="true" title="Unsaved changes"></span>
                                <span class="sr-only">(unsaved changes)</span>
                            {:else if sectionNeeds(s.key)}
                                <span class="rounded-full bg-amber-500/15 px-1.5 text-[11px] font-medium text-amber-800" aria-hidden="true" title="Needed for BIR">!</span>
                                <span class="sr-only">(details needed for BIR)</span>
                            {/if}
                        </button>
                    {/each}
                </div>
            </nav>

            <div class="min-w-0 flex-1 space-y-4">
                <section class="rounded-2xl border bg-background p-5 shadow-sm" aria-labelledby="section-title">
                    <div class="mb-5">
                        <h2 id="section-title" class="text-base font-semibold">{current.label}</h2>
                        <p class="text-sm text-muted-foreground">{current.hint}</p>
                    </div>

                    {#if section === "business"}
                        <div class="grid gap-4 sm:grid-cols-2">
                            {@render field("registered_name", "Registered taxpayer name", { placeholder: "Juan Dela Cruz" })}
                            <div class="space-y-1.5">
                                <Label for="business_name">Business or trade name</Label>
                                <Input id="business_name" placeholder="VDA Meat Shop" bind:value={form.business_name}
                                    aria-invalid={!form.business_name.trim()} />
                                {#if !form.business_name.trim()}<p class="text-xs text-destructive">A business name is required.</p>{/if}
                            </div>
                            <div class="space-y-1.5 sm:col-span-2">
                                <Label for="business_address" class="flex items-center gap-2">
                                    Business address
                                    {#if needs("business_address")}<span class="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-800">Needed for BIR</span>{/if}
                                </Label>
                                <textarea
                                    id="business_address"
                                    rows="2"
                                    placeholder="Bagac, Bataan, Philippines"
                                    bind:value={form.business_address}
                                    class="w-full resize-none rounded-lg border border-input bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                                ></textarea>
                            </div>
                            {@render field("tin", "TIN", { placeholder: "000-000-000", help: "The 9-digit TIN. The branch code is under BIR registration." })}
                            <div class="space-y-1.5">
                                <Label id="vat-label">VAT status</Label>
                                <div class="grid grid-cols-2 gap-2" role="radiogroup" aria-labelledby="vat-label">
                                    <Button type="button" role="radio" aria-checked={form.vat_status === "non_vat"}
                                        variant={form.vat_status === "non_vat" ? "default" : "outline"} class="h-9"
                                        onclick={() => (form.vat_status = "non_vat")}>Non-VAT</Button>
                                    <Button type="button" role="radio" aria-checked={form.vat_status === "vat"}
                                        variant={form.vat_status === "vat" ? "default" : "outline"} class="h-9"
                                        onclick={() => (form.vat_status = "vat")}>VAT 12%</Button>
                                </div>
                                <p class="text-xs text-muted-foreground">Basic food stays VAT-exempt where the law allows.</p>
                            </div>
                        </div>
                    {:else if section === "products"}
                        <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
                            {#each PRODUCT_TYPES as type (type.key)}
                                {@const on = form[type.key]}
                                {@const Icon = type.icon}
                                <button
                                    type="button"
                                    aria-pressed={on}
                                    onclick={() => (form[type.key] = !on)}
                                    class="relative min-h-24 rounded-xl border-2 p-4 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-ring
                                        {on ? 'border-primary bg-primary/5' : 'border-border bg-background hover:border-primary/40'}"
                                >
                                    {#if on}
                                        <span class="absolute right-2 top-2 rounded-full bg-primary p-0.5 text-primary-foreground"><Check class="size-3" /></span>
                                    {/if}
                                    <Icon class="mb-2 size-6 {on ? 'text-primary' : 'text-muted-foreground'}" />
                                    <span class="text-sm font-medium">{type.label}</span>
                                </button>
                            {/each}
                        </div>
                        {#if noProducts}<p class="mt-3 text-sm text-destructive" role="alert">Pick at least one product type.</p>{/if}
                    {:else if section === "bir"}
                        <div class="grid gap-4 sm:grid-cols-2">
                            {@render field("branch_code", "Branch code", { maxlength: 5, placeholder: "00000" })}
                            {@render field("machine_identification_number", "Machine identification number (MIN)")}
                            {@render field("machine_serial_number", "Machine serial number", { help: "A serial number or a software license number is enough." })}
                            {@render field("software_license_number", "Software license number")}
                            {@render field("accreditation_number", "Accreditation number")}
                            {@render field("accreditation_date_issued", "Accreditation issued", { type: "date" })}
                            {@render field("accreditation_valid_until", "Accreditation valid until", { type: "date" })}
                            {@render field("ptu_number", "Permit to Use (PTU) number")}
                            {@render field("ptu_date_issued", "PTU date issued", { type: "date" })}
                            {@render field("business_day_cutoff", "Business day rolls over at", { type: "time", help: "Sales after this time count toward the next day's Z-Reading." })}
                        </div>
                    {:else if section === "supplier"}
                        <div class="grid gap-4 sm:grid-cols-2">
                            {@render field("accredited_supplier_name", "Registered name")}
                            {@render field("accredited_supplier_tin", "TIN", { placeholder: "000-000-000" })}
                            {@render field("accredited_supplier_branch_code", "Branch code", { maxlength: 5, placeholder: "00000" })}
                            {@render field("software_version", "Accredited software version")}
                            <div class="sm:col-span-2">
                                {@render field("accredited_supplier_address", "Address")}
                            </div>
                        </div>
                    {:else}
                        <div class="space-y-4">
                            <div class="space-y-1.5">
                                <Label for="email">Email</Label>
                                <Input id="email" type="email" value={email} disabled aria-describedby="email-help" />
                                <p id="email-help" class="text-xs text-muted-foreground">Contact support if this email needs to change.</p>
                            </div>
                            <div class="flex flex-col gap-3 rounded-xl border p-4 sm:flex-row sm:items-center">
                                <div class="flex-1">
                                    <p class="text-sm font-medium">Password</p>
                                    <p class="text-xs text-muted-foreground">Used to sign in and to confirm Z-Readings. Change it on My account.</p>
                                </div>
                                <Button href="/account" variant="outline" class="h-9"><UserRound class="size-4" /> Open My account</Button>
                            </div>
                        </div>
                    {/if}
                </section>

                {#if missing.length}
                    <p class="px-1 text-xs text-muted-foreground">
                        BIR details still needed: {missing.length}. Sections marked ! have fields to fill in.
                    </p>
                {/if}

                <div class="sticky bottom-[calc(var(--app-bottom-nav,0px)+0.75rem)] z-10 flex flex-wrap items-center gap-2 rounded-2xl border bg-background/95 p-3 shadow-lg backdrop-blur sm:flex-nowrap">
                    <p class="min-w-0 flex-1 text-sm" role="status" aria-live="polite">
                        {#if saveError}
                            <span class="text-destructive">{saveError}</span>
                        {:else if dirty}
                            <span class="inline-flex items-center gap-2 text-amber-800">
                                <span class="size-2 rounded-full bg-amber-500"></span>
                                {changed.length} unsaved {changed.length === 1 ? "change" : "changes"}{blocker ? ` · ${blocker}` : ""}
                            </span>
                        {:else}
                            <span class="text-muted-foreground">{savedNote || "No unsaved changes"}</span>
                        {/if}
                    </p>
                    <Button type="button" variant="outline" class="h-9" disabled={!dirty || saving} onclick={discard}>Discard</Button>
                    <Button type="submit" class="h-9 min-w-32" disabled={!dirty || saving || Boolean(blocker)} aria-busy={saving}>
                        {#if saving}<Loader2 class="size-4 animate-spin" /> Saving…{:else}Save changes{/if}
                    </Button>
                </div>
            </div>
        </form>
    {/if}
</div>
