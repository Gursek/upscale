<script lang="ts">
    import { onMount } from "svelte";
    import { apiJson } from "$lib/api";
    import { goto } from "$app/navigation";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import * as Dialog from "$lib/components/ui/dialog";
    import * as AlertDialog from "$lib/components/ui/alert-dialog";
    import * as DropdownMenu from "$lib/components/ui/dropdown-menu";
    import { page } from "$app/state";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import {
        Plus, Pencil, Archive, RotateCcw, Trash2,
        Loader2, Users, Search, Wallet, Ellipsis, PackagePlus
    } from "lucide-svelte";
    import { auth } from "$lib/stores/auth";
    import { can } from "$lib/permissions";
    import BranchSelect from "$lib/components/BranchSelect.svelte";
    import { branchName, branchPayload, branchState, loadBranches, needsBranchPick, rememberBranch } from "$lib/branches";

    interface Supplier {
        id: number;
        branch_id: number;
        name: string;
        contact_info: string | null;
        products_supplied: string | null;
        address: string | null;
        tin: string | null;
        payment_terms: string | null;
        expense_count?: number;
        total_spent?: number;
        last_expense_date?: string | null;
        is_archived: boolean;
        archived_at: string | null;
        created_at: string;
    }

    let suppliers = $state<Supplier[]>([]);
    let archivedSuppliers = $state<Supplier[]>([]);
    let loading = $state(true);
    let error = $state("");
    let successMessage = $state("");
    let searchQuery = $state("");
    let activeTab = $state<"active" | "archived">("active");

    let supplierDialogOpen = $state(false);
    let archiveDialogOpen = $state(false);
    let deleteDialogOpen = $state(false);
    let selectedSupplier = $state<Supplier | null>(null);
    let isEditing = $state(false);

    const blankForm = () => ({
        name: "",
        contact_info: "",
        products_supplied: "",
        address: "",
        tin: "",
        payment_terms: "",
    });
    let form = $state(blankForm());
    let supplierBranch = $state("");
    let multiBranch = $derived(needsBranchPick($branchState));
    let canSeeExpenses = $derived(can($auth, "expenses"));
    let totalSpent = $derived(suppliers.reduce((sum, s) => sum + (s.total_spent ?? 0), 0));

    function money(value: number) {
        return `₱${value.toLocaleString("en-PH", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }

    let filteredSuppliers = $derived(
        suppliers.filter((s) =>
            s.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
            (s.contact_info ?? "").toLowerCase().includes(searchQuery.toLowerCase()) ||
            (s.products_supplied ?? "").toLowerCase().includes(searchQuery.toLowerCase())
        )
    );

    let filteredArchived = $derived(
        archivedSuppliers.filter((s) =>
            s.name.toLowerCase().includes(searchQuery.toLowerCase())
        )
    );

    onMount(async () => {
        const token = localStorage.getItem("access_token");
        if (!token) { goto("/login"); return; }
        void loadBranches();
        // Back from recording a purchase on the Expenses page.
        if (page.url.searchParams.get("purchase_saved")) {
            const restocked = Number(page.url.searchParams.get("restocked") ?? 0);
            flash(restocked
                ? `Purchase saved and ${restocked} product${restocked > 1 ? "s" : ""} restocked`
                : "Purchase saved");
            history.replaceState(history.state, "", "/suppliers");
        }
        await loadSuppliers();
    });

    function recordPurchase(supplier: Supplier) {
        goto(`/expenses?record=purchase&for_supplier=${supplier.id}`);
    }

    function shortDate(value: string) {
        return new Date(`${value}T00:00:00`).toLocaleDateString("en-PH", { month: "short", day: "numeric" });
    }

    async function loadSuppliers() {
        loading = true;
        try {
            [suppliers, archivedSuppliers] = await Promise.all([
                apiJson<Supplier[]>("/suppliers/"),
                apiJson<Supplier[]>("/suppliers/archived"),
            ]);
        } catch {
            error = "Failed to load suppliers";
        } finally {
            loading = false;
        }
    }

    function openCreateDialog() {
        isEditing = false;
        form = blankForm();
        supplierDialogOpen = true;
    }

    function openEditDialog(supplier: Supplier) {
        isEditing = true;
        selectedSupplier = supplier;
        form = {
            name: supplier.name,
            contact_info: supplier.contact_info ?? "",
            products_supplied: supplier.products_supplied ?? "",
            address: supplier.address ?? "",
            tin: supplier.tin ?? "",
            payment_terms: supplier.payment_terms ?? "",
        };
        supplierDialogOpen = true;
    }

    function flash(msg: string, isError = false) {
        if (isError) { error = msg; setTimeout(() => error = "", 4000); }
        else { successMessage = msg; setTimeout(() => successMessage = "", 3000); }
    }

    async function saveSupplier() {
        try {
            const payload = {
                name: form.name.trim(),
                contact_info: form.contact_info.trim() || null,
                products_supplied: form.products_supplied.trim() || null,
                address: form.address.trim() || null,
                tin: form.tin.trim() || null,
                payment_terms: form.payment_terms.trim() || null,
            };
            if (isEditing && selectedSupplier) {
                await apiJson(`/suppliers/${selectedSupplier.id}`, {
                    method: "PUT",
                    body: JSON.stringify(payload),
                });
                flash("Supplier updated");
            } else {
                await apiJson("/suppliers/", {
                    method: "POST",
                    body: JSON.stringify({ ...payload, branch_id: branchPayload(supplierBranch) }),
                });
                rememberBranch(supplierBranch);
                flash("Supplier created");
            }
            supplierDialogOpen = false;
            await loadSuppliers();
        } catch (e: any) {
            flash(e.message, true);
        }
    }

    async function archiveSupplier() {
        if (!selectedSupplier) return;
        try {
            await apiJson(`/suppliers/${selectedSupplier.id}/archive`, { method: "POST" });
            flash("Supplier archived");
            archiveDialogOpen = false;
            await loadSuppliers();
        } catch (e: any) {
            flash(e.message, true);
        }
    }

    async function restoreSupplier(supplier: Supplier) {
        try {
            await apiJson(`/suppliers/${supplier.id}/restore`, { method: "POST" });
            flash("Supplier restored");
            await loadSuppliers();
        } catch (e: any) {
            flash(e.message, true);
        }
    }

    async function deleteSupplier() {
        if (!selectedSupplier) return;
        try {
            await apiJson(`/suppliers/${selectedSupplier.id}`, { method: "DELETE" });
            flash("Supplier permanently deleted");
            deleteDialogOpen = false;
            await loadSuppliers();
        } catch (e: any) {
            flash(e.message, true);
        }
    }

</script>

<svelte:head><title>Suppliers · UpScale POS</title></svelte:head>

<div class="min-h-app bg-muted/30">

    <PageHeader title="Suppliers">
        {#snippet actions()}
            <Button onclick={openCreateDialog} aria-label="Add new supplier"><Plus class="size-4" /> Add supplier</Button>
        {/snippet}
    </PageHeader>

    {#if error}
        <div class="bg-destructive/10 text-destructive text-sm px-4 py-2 text-center" role="alert">{error}</div>
    {/if}
    {#if successMessage}
        <div class="bg-green-500/10 text-green-700 text-sm px-4 py-2 text-center" role="status">{successMessage}</div>
    {/if}

    <div class="mx-auto max-w-6xl space-y-4 p-4">
        <div class="flex flex-wrap items-center gap-2">
            <div class="flex rounded-lg border bg-background p-0.5" role="group" aria-label="Show">
                {#each [["active", `Active (${suppliers.length})`], ["archived", `Archived (${archivedSuppliers.length})`]] as [value, label]}
                    <button
                        class="h-8 shrink-0 whitespace-nowrap rounded-md px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring
                            {activeTab === value ? 'bg-primary font-semibold text-primary-foreground' : 'text-foreground/80 hover:bg-muted'}"
                        aria-pressed={activeTab === value}
                        onclick={() => (activeTab = value as typeof activeTab)}
                    >{label}</button>
                {/each}
            </div>
            <div class="relative min-w-48 flex-1">
                <Search class="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input placeholder="Search name, contact or products" bind:value={searchQuery} class="h-9 pl-9" aria-label="Search suppliers" />
            </div>
            {#if canSeeExpenses && totalSpent > 0}
                <a href="/expenses" class="flex h-9 items-center gap-2 rounded-lg border bg-background px-3 text-sm hover:bg-muted">
                    <Wallet class="size-4 text-primary" />
                    <span class="text-muted-foreground">Spent with suppliers</span>
                    <span class="font-semibold tabular-nums">{money(totalSpent)}</span>
                </a>
            {/if}
        </div>

        {#if loading}
            <div class="flex h-40 items-center justify-center">
                <Loader2 class="size-6 animate-spin text-muted-foreground" />
            </div>
        {:else if activeTab === "active"}
            {#if filteredSuppliers.length === 0}
                <div class="flex h-40 flex-col items-center justify-center gap-2 rounded-xl border bg-background text-muted-foreground">
                    <Users class="size-8" />
                    <p class="text-sm">{suppliers.length === 0 ? "No suppliers yet" : "No suppliers match your search"}</p>
                    {#if suppliers.length === 0}
                        <Button variant="outline" size="sm" onclick={openCreateDialog}>Add your first supplier</Button>
                    {/if}
                </div>
            {:else}
                <div class="overflow-hidden rounded-xl border bg-background">
                    <div class="hidden grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_8rem_9rem_auto] gap-4 border-b bg-muted/40 px-4 py-2 text-xs font-medium text-muted-foreground md:grid">
                        <span>Supplier</span><span>Contact</span><span>Terms</span><span class="text-right">Spent</span><span class="w-[11.5rem]"><span class="sr-only">Actions</span></span>
                    </div>
                    <ul class="divide-y" aria-label="Active suppliers">
                        {#each filteredSuppliers as supplier (supplier.id)}
                            <li class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 px-4 py-3
                                md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_8rem_9rem_auto]">
                                <div class="min-w-0">
                                    <button class="max-w-full truncate text-left text-sm font-medium hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-sm"
                                        onclick={() => openEditDialog(supplier)}>{supplier.name}</button>
                                    <p class="truncate text-xs text-muted-foreground">
                                        {[multiBranch ? branchName($branchState, supplier.branch_id) : "", supplier.products_supplied ?? ""].filter(Boolean).join(" · ") || "—"}
                                    </p>
                                </div>
                                <div class="col-span-2 row-start-2 min-w-0 text-xs text-muted-foreground md:col-span-1 md:row-start-auto md:text-sm md:text-foreground">
                                    <p class="truncate">{supplier.contact_info || "No contact saved"}<span class="md:hidden">{supplier.payment_terms ? ` · ${supplier.payment_terms}` : ""}</span></p>
                                    {#if supplier.address}<p class="truncate text-xs text-muted-foreground">{supplier.address}</p>{/if}
                                </div>
                                <div class="hidden min-w-0 md:block">
                                    <p class="truncate text-sm">{supplier.payment_terms || "—"}</p>
                                    {#if supplier.tin}<p class="truncate text-xs text-muted-foreground">TIN {supplier.tin}</p>{/if}
                                </div>
                                <div class="text-right">
                                    {#if canSeeExpenses && (supplier.expense_count ?? 0) > 0}
                                        <p class="text-sm font-semibold tabular-nums">{money(supplier.total_spent ?? 0)}</p>
                                        <p class="text-xs text-muted-foreground">
                                            {supplier.expense_count} purchase{supplier.expense_count === 1 ? "" : "s"}{supplier.last_expense_date ? ` · last ${shortDate(supplier.last_expense_date)}` : ""}
                                        </p>
                                    {:else if canSeeExpenses}
                                        <p class="text-xs text-muted-foreground">No purchases yet</p>
                                    {/if}
                                </div>
                                <div class="col-span-2 flex items-center justify-end gap-1 md:col-span-1">
                                    {#if canSeeExpenses}
                                        <Button variant="outline" size="sm" class="h-9" onclick={() => recordPurchase(supplier)} aria-label="Record purchase from {supplier.name}">
                                            <PackagePlus class="size-4" /> Record purchase
                                        </Button>
                                    {/if}
                                    <DropdownMenu.Root>
                                        <DropdownMenu.Trigger>
                                            {#snippet child({ props })}
                                                <Button {...props} variant="ghost" size="icon" class="size-9" aria-label="More actions for {supplier.name}">
                                                    <Ellipsis class="size-4" />
                                                </Button>
                                            {/snippet}
                                        </DropdownMenu.Trigger>
                                        <DropdownMenu.Content>
                                            <DropdownMenu.Item onSelect={() => openEditDialog(supplier)}><Pencil /> Edit supplier</DropdownMenu.Item>
                                            {#if canSeeExpenses}
                                                <DropdownMenu.Item onSelect={() => goto(`/expenses?supplier_id=${supplier.id}`)}><Wallet /> Purchase history</DropdownMenu.Item>
                                            {/if}
                                            <DropdownMenu.Separator />
                                            <DropdownMenu.Item variant="destructive" onSelect={() => { selectedSupplier = supplier; archiveDialogOpen = true; }}><Archive /> Archive</DropdownMenu.Item>
                                        </DropdownMenu.Content>
                                    </DropdownMenu.Root>
                                </div>
                            </li>
                        {/each}
                    </ul>
                </div>
            {/if}
        {:else}
            {#if filteredArchived.length === 0}
                <div class="flex h-40 flex-col items-center justify-center gap-2 rounded-xl border bg-background text-muted-foreground">
                    <Archive class="size-8" />
                    <p class="text-sm">No archived suppliers</p>
                </div>
            {:else}
                <ul class="divide-y overflow-hidden rounded-xl border bg-background" aria-label="Archived suppliers">
                    {#each filteredArchived as supplier (supplier.id)}
                        <li class="flex items-center gap-3 px-4 py-3">
                            <div class="min-w-0 flex-1">
                                <p class="truncate text-sm font-medium text-muted-foreground line-through">{supplier.name}</p>
                                <p class="text-xs text-muted-foreground">Archived {supplier.archived_at ? new Date(supplier.archived_at).toLocaleDateString("en-PH") : ""}</p>
                            </div>
                            <Button variant="outline" size="sm" class="h-9" onclick={() => restoreSupplier(supplier)}>
                                <RotateCcw class="size-4" /> Restore
                            </Button>
                            <Button variant="ghost" size="icon" class="size-9" aria-label="Permanently delete {supplier.name}"
                                onclick={() => { selectedSupplier = supplier; deleteDialogOpen = true; }}>
                                <Trash2 class="size-4 text-destructive" />
                            </Button>
                        </li>
                    {/each}
                </ul>
            {/if}
        {/if}
    </div>
</div>

<Dialog.Root bind:open={supplierDialogOpen}>
    <Dialog.Content class="max-w-md max-h-[90vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>{isEditing ? "Edit Supplier" : "Add Supplier"}</Dialog.Title>
            <Dialog.Description>
                {isEditing ? "Update supplier details." : "Add a new supplier to your records."}
            </Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4 py-2">
            {#if !isEditing}
                <BranchSelect id="supplier-branch" bind:value={supplierBranch} />
            {/if}
            <div class="space-y-2">
                <Label for="supplier-name">Supplier Name</Label>
                <Input id="supplier-name" placeholder="e.g. Bataan Livestock" bind:value={form.name} />
            </div>

            <div class="space-y-2">
                <Label for="contact-info">Contact Info <span class="text-muted-foreground">(optional)</span></Label>
                <textarea
                    id="contact-info"
                    placeholder="Phone, email, address..."
                    bind:value={form.contact_info}
                    rows="2"
                    class="w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring resize-none"
                    aria-label="Contact information"
                ></textarea>
            </div>

            <div class="space-y-2">
                <Label for="supplier-address">Address <span class="text-muted-foreground">(optional)</span></Label>
                <Input id="supplier-address" placeholder="e.g. Balanga, Bataan" maxlength={255} bind:value={form.address} />
            </div>

            <div class="grid grid-cols-2 gap-3">
                <div class="space-y-2">
                    <Label for="supplier-tin">TIN <span class="text-muted-foreground">(optional)</span></Label>
                    <Input id="supplier-tin" placeholder="000-000-000-00000" maxlength={20} bind:value={form.tin} />
                </div>
                <div class="space-y-2">
                    <Label for="supplier-terms">Payment terms <span class="text-muted-foreground">(optional)</span></Label>
                    <Input id="supplier-terms" placeholder="e.g. COD, 15 days" maxlength={100} bind:value={form.payment_terms} />
                </div>
            </div>

            <div class="space-y-2">
                <Label for="products-supplied">Products Supplied <span class="text-muted-foreground">(optional)</span></Label>
                <textarea
                    id="products-supplied"
                    placeholder="e.g. Pork belly, ribs, chicken cuts..."
                    bind:value={form.products_supplied}
                    rows="3"
                    class="w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring resize-none"
                    aria-label="Products supplied"
                ></textarea>
            </div>
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={() => supplierDialogOpen = false}>Cancel</Button>
            <Button onclick={saveSupplier} disabled={!form.name.trim() || (!isEditing && multiBranch && !supplierBranch)}>
                {isEditing ? "Save Changes" : "Add Supplier"}
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<AlertDialog.Root bind:open={archiveDialogOpen}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>Archive Supplier?</AlertDialog.Title>
            <AlertDialog.Description>
                "{selectedSupplier?.name}" will be moved to the archive.
                You can restore it at any time.
            </AlertDialog.Description>
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
            <AlertDialog.Action onclick={archiveSupplier}>Archive</AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>

<AlertDialog.Root bind:open={deleteDialogOpen}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>Permanently Delete?</AlertDialog.Title>
            <AlertDialog.Description>
                This will permanently delete "{selectedSupplier?.name}". This action cannot be undone.
            </AlertDialog.Description>
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
            <AlertDialog.Action
                class="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                onclick={deleteSupplier}>
                Delete Forever
            </AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>
