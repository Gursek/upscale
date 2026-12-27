<script lang="ts">
    import { onMount, untrack } from "svelte";
    import { goto } from "$app/navigation";
    import { page } from "$app/state";
    import { auth } from "$lib/stores/auth";
    import { apiFetch, apiJson } from "$lib/api";
    import { can } from "$lib/permissions";
    import BranchSelect from "$lib/components/BranchSelect.svelte";
    import {
        branchName, branchPayload, branchState, loadBranches, needsBranchPick, rememberBranch,
    } from "$lib/branches";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import { Button } from "$lib/components/ui/button";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import { Badge } from "$lib/components/ui/badge";
    import * as Dialog from "$lib/components/ui/dialog";
    import { Ban, Camera, ImageIcon, Loader2, PackagePlus, Plus, ReceiptText, Trash2, Truck } from "lucide-svelte";

    type ExpenseItem = {
        id: number;
        product_id: number | null;
        description: string;
        quantity: number;
        unit: string | null;
        unit_cost: number | null;
        restocked: boolean;
    };

    type Expense = {
        id: number;
        branch_id: number;
        expense_date: string;
        category: string;
        supplier_id: number | null;
        supplier_name: string | null;
        reference_number: string | null;
        description: string | null;
        amount: number;
        paid_from: "drawer" | "separate";
        payment_method: string;
        cashier_shift_id: number | null;
        has_receipt: boolean;
        recorded_by: string | null;
        status: "active" | "voided";
        voided_at: string | null;
        voided_by: string | null;
        void_reason: string | null;
        created_at: string | null;
        items: ExpenseItem[];
    };

    type ExpenseList = {
        items: Expense[];
        total_count: number;
        has_more: boolean;
        summary: {
            total: number;
            by_category: Record<string, number>;
            by_source: Record<string, number>;
        };
    };

    type Supplier = { id: number; name: string; branch_id?: number | null };
    type Product = { id: number; name: string; unit: string; stock_quantity: number };
    type Terminal = { id: number; name: string; code: string };
    type Shift = {
        id: number;
        branch_id: number;
        terminal_id: number;
        status: string;
        opening_cash: number;
        drawer_payouts: number;
    };

    type DraftItem = {
        product_id: string;
        description: string;
        quantity: string;
        unit_cost: string;
        restock: boolean;
    };

    const PAGE_SIZE = 25;

    const CATEGORY_LABELS: Record<string, string> = {
        stock_purchase: "Stock delivery",
        delivery_fee: "Delivery fee",
        transport: "Transport / fuel",
        supplies: "Supplies",
        utilities: "Utilities",
        rent: "Rent",
        repairs: "Repairs",
        other: "Other",
    };

    const METHOD_LABELS: Record<string, string> = {
        cash: "Cash",
        gcash: "GCash",
        bank_transfer: "Bank transfer",
        check: "Check",
        card: "Card",
        other: "Other",
    };

    const selectClass =
        "h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

    let user = $derived($auth);
    let canSeeShifts = $derived(can(user, "pos", "shifts", "reports"));

    let expenses = $state<Expense[]>([]);
    let summary = $state<ExpenseList["summary"]>({ total: 0, by_category: {}, by_source: {} });
    let totalCount = $state(0);
    let hasMore = $state(false);
    let loading = $state(true);
    let loadingMore = $state(false);
    let error = $state("");
    let successMessage = $state("");

    let suppliers = $state<Supplier[]>([]);
    let products = $state<Product[]>([]);
    let terminals = $state<Terminal[]>([]);
    let openShifts = $state<Shift[]>([]);

    function isoDate(d: Date) {
        const offset = d.getTimezoneOffset() * 60000;
        return new Date(d.getTime() - offset).toISOString().slice(0, 10);
    }
    const today = isoDate(new Date());
    const monthStart = today.slice(0, 8) + "01";

    const supplierFilter = page.url.searchParams.get("supplier_id") ?? "";
    // Suppliers' "Record purchase" lands here to file a delivery from that supplier,
    // then goes back to Suppliers once it's saved.
    const purchaseFor = page.url.searchParams.get("record") === "purchase"
        ? page.url.searchParams.get("for_supplier") ?? ""
        : "";
    let returnToSuppliers = $state(false);
    type Period = "month" | "last_month" | "30d" | "all" | "custom";
    const PERIODS: { value: Period; label: string }[] = [
        { value: "month", label: "This month" },
        { value: "last_month", label: "Last month" },
        { value: "30d", label: "30 days" },
        { value: "all", label: "All" },
        { value: "custom", label: "Custom" },
    ];
    // A supplier's history opens on all dates; the general list on this month.
    let period = $state<Period>(supplierFilter ? "all" : "month");
    let filters = $state({
        // A supplier's history opens on all dates; the general list on this month.
        start: supplierFilter ? "" : monthStart,
        end: today,
        category: "",
        supplier_id: supplierFilter,
        paid_from: "",
        branch_id: "",
        status: "active",
    });

    // ---- create dialog ----
    let createOpen = $state(false);
    let saving = $state(false);
    let createError = $state("");
    let form = $state(blankForm());
    let receiptFile = $state<File | null>(null);
    let receiptInput = $state<HTMLInputElement | null>(null);

    function blankItem(): DraftItem {
        return { product_id: "", description: "", quantity: "", unit_cost: "", restock: true };
    }

    function blankForm() {
        return {
            expense_date: today,
            category: "stock_purchase",
            supplier_id: "",
            reference_number: "",
            description: "",
            amount: "",
            amountTouched: false,
            paid_from: "separate" as "drawer" | "separate",
            payment_method: "cash",
            cashier_shift_id: "",
            items: [] as DraftItem[],
        };
    }

    let itemsTotal = $derived(
        form.items.reduce((sum, item) => {
            const qty = Number(item.quantity);
            const cost = Number(item.unit_cost);
            return Number.isFinite(qty) && Number.isFinite(cost) ? sum + qty * cost : sum;
        }, 0)
    );

    $effect(() => {
        if (!form.amountTouched && itemsTotal > 0) {
            form.amount = itemsTotal.toFixed(2);
        }
    });

    // ---- detail dialog ----
    let detailOpen = $state(false);
    let selected = $state<Expense | null>(null);
    let voidReason = $state("");
    let voiding = $state(false);
    let uploading = $state(false);
    let detailError = $state("");
    let detailReceiptInput = $state<HTMLInputElement | null>(null);

    onMount(() => {
        if (!localStorage.getItem("access_token")) {
            goto("/login");
            return;
        }
        ready = true;
        void loadBranches();
        void loadLookups().then(() => {
            if (purchaseFor) openPurchase(purchaseFor);
        });
    });

    function openPurchase(supplierId: string) {
        const supplier = suppliers.find((s) => String(s.id) === supplierId);
        openCreate();
        form.category = "stock_purchase";
        form.items = [blankItem()];
        if (supplier) {
            form.supplier_id = String(supplier.id);
            if (supplier.branch_id) expenseBranch = String(supplier.branch_id);
        }
        returnToSuppliers = true;
        // A reload shouldn't reopen the form.
        const url = new URL(page.url);
        url.searchParams.delete("record");
        url.searchParams.delete("for_supplier");
        history.replaceState(history.state, "", url);
    }

    function money(value: number | null | undefined) {
        return `₱${Number(value ?? 0).toLocaleString("en-PH", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        })}`;
    }

    function formatDate(value: string) {
        return new Date(`${value}T00:00:00`).toLocaleDateString([], {
            month: "short",
            day: "numeric",
            year: "numeric",
        });
    }

    function flash(message: string, isError = false) {
        if (isError) {
            error = message;
            setTimeout(() => (error = ""), 5000);
        } else {
            successMessage = message;
            setTimeout(() => (successMessage = ""), 4000);
        }
    }

    function queryString(offset: number) {
        const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
        for (const [key, value] of Object.entries(filters)) {
            if (value) params.set(key, value);
        }
        return params.toString();
    }

    let ready = $state(false);
    let loadSeq = 0;

    // Filters apply as soon as they change.
    $effect(() => {
        if (!ready) return;
        JSON.stringify(filters);
        untrack(() => void loadExpenses());
    });

    function setPeriod(value: Period) {
        period = value;
        if (value === "custom") return;
        const now = new Date();
        if (value === "month") {
            filters.start = monthStart;
            filters.end = today;
        } else if (value === "last_month") {
            const first = new Date(now.getFullYear(), now.getMonth() - 1, 1);
            const last = new Date(now.getFullYear(), now.getMonth(), 0);
            filters.start = isoDate(first);
            filters.end = isoDate(last);
        } else if (value === "30d") {
            filters.start = isoDate(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 29));
            filters.end = today;
        } else {
            filters.start = "";
            filters.end = "";
        }
    }

    let periodLabel = $derived(
        period === "month" ? "this month"
            : period === "last_month" ? "last month"
            : period === "30d" ? "in the last 30 days"
            : period === "all" ? "in total"
            : filters.start && filters.end ? `${formatDate(filters.start)} – ${formatDate(filters.end)}`
            : "in this range"
    );

    async function loadExpenses() {
        const seq = ++loadSeq;
        loading = true;
        error = "";
        try {
            const data = await apiJson<ExpenseList>(`/expenses/?${queryString(0)}`);
            if (seq !== loadSeq) return;
            expenses = data.items;
            summary = data.summary;
            totalCount = data.total_count;
            hasMore = data.has_more;
        } catch (e: any) {
            if (seq === loadSeq) error = e.message || "Could not load expenses";
        } finally {
            if (seq === loadSeq) loading = false;
        }
    }

    async function loadMore() {
        loadingMore = true;
        try {
            const data = await apiJson<ExpenseList>(`/expenses/?${queryString(expenses.length)}`);
            expenses = [...expenses, ...data.items];
            hasMore = data.has_more;
        } catch (e: any) {
            flash(e.message || "Could not load more expenses", true);
        } finally {
            loadingMore = false;
        }
    }

    async function loadLookups() {
        const [supplierRows, productRows] = await Promise.all([
            apiJson<Supplier[]>("/suppliers/").catch(() => []),
            apiJson<Product[]>("/products/").catch(() => []),
        ]);
        suppliers = supplierRows;
        products = productRows;
        await loadShifts();
    }

    async function loadShifts() {
        if (!canSeeShifts) return;
        try {
            const [terminalRows, shiftRows] = await Promise.all([
                apiJson<Terminal[]>("/terminals/?status=active"),
                apiJson<Shift[]>("/cashier-shifts/?status=open"),
            ]);
            terminals = terminalRows;
            openShifts = shiftRows.filter((shift) => shift.status === "open");
        } catch {
            openShifts = [];
        }
    }

    function shiftLabel(shift: Shift) {
        const terminal = terminals.find((t) => t.id === shift.terminal_id);
        return `${terminal?.name ?? `Terminal ${shift.terminal_id}`} · shift #${shift.id}`;
    }

    let expenseBranch = $state("");
    let multiBranch = $derived(needsBranchPick($branchState));

    function openCreate() {
        returnToSuppliers = false;
        form = blankForm();
        receiptFile = null;
        createError = "";
        if (receiptInput) receiptInput.value = "";
        createOpen = true;
        void loadShifts();
    }

    function addItem() {
        form.items = [...form.items, blankItem()];
        if (form.category !== "stock_purchase" && form.items.length === 1) {
            form.category = "stock_purchase";
        }
    }

    function removeItem(index: number) {
        form.items = form.items.filter((_, i) => i !== index);
    }

    function productFor(id: string) {
        return products.find((p) => String(p.id) === id);
    }

    function setPaidFrom(source: "drawer" | "separate") {
        form.paid_from = source;
        if (source === "drawer") {
            form.payment_method = "cash";
            if (!form.cashier_shift_id && openShifts.length === 1) {
                form.cashier_shift_id = String(openShifts[0].id);
            }
        }
    }

    async function uploadReceipt(expenseId: number, file: File) {
        const body = new FormData();
        body.append("receipt", file);
        const response = await apiFetch(`/expenses/${expenseId}/receipt`, { method: "POST", body });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Receipt upload failed");
        return data as Expense;
    }

    async function saveExpense() {
        createError = "";
        const items = form.items
            .filter((item) => item.product_id || item.description.trim())
            .map((item) => ({
                product_id: item.product_id ? Number(item.product_id) : null,
                description: item.description.trim() || undefined,
                quantity: item.quantity,
                unit_cost: item.unit_cost || null,
                restock: Boolean(item.product_id) && item.restock,
            }));
        if (items.some((item) => !(Number(item.quantity) > 0))) {
            createError = "Each delivered item needs a quantity.";
            return;
        }
        const shift = openShifts.find((s) => String(s.id) === form.cashier_shift_id);
        if (form.paid_from === "drawer" && !shift) {
            createError = "Choose which open drawer paid this.";
            return;
        }
        const payload = {
            branch_id: shift?.branch_id ?? branchPayload(expenseBranch),
            expense_date: form.expense_date,
            category: form.category,
            supplier_id: form.supplier_id ? Number(form.supplier_id) : null,
            reference_number: form.reference_number.trim() || null,
            description: form.description.trim() || null,
            amount: form.amount,
            paid_from: form.paid_from,
            payment_method: form.paid_from === "drawer" ? "cash" : form.payment_method,
            cashier_shift_id: shift?.id ?? null,
            items,
        };

        saving = true;
        try {
            const created = await apiJson<Expense>("/expenses/", {
                method: "POST",
                body: JSON.stringify(payload),
            });
            if (!shift) rememberBranch(expenseBranch);
            if (receiptFile) {
                try {
                    await uploadReceipt(created.id, receiptFile);
                } catch (e: any) {
                    flash(`Expense saved, but the receipt didn't upload: ${e.message}`, true);
                }
            }
            createOpen = false;
            const restocked = created.items.filter((item) => item.restocked).length;
            if (returnToSuppliers) {
                await goto(`/suppliers?purchase_saved=1&restocked=${restocked}`);
                return;
            }
            flash(
                restocked
                    ? `Expense saved and ${restocked} product${restocked > 1 ? "s" : ""} restocked`
                    : "Expense saved"
            );
            await loadExpenses();
            if (form.paid_from === "drawer") void loadShifts();
        } catch (e: any) {
            createError = e.message || "Could not save the expense";
        } finally {
            saving = false;
        }
    }

    function openDetail(expense: Expense) {
        selected = expense;
        voidReason = "";
        detailError = "";
        detailOpen = true;
    }

    async function viewReceipt() {
        if (!selected) return;
        const popup = window.open("", "_blank");
        try {
            const data = await apiJson<{ receipt_url: string }>(`/expenses/${selected.id}/receipt-url`);
            if (popup) popup.location.href = data.receipt_url;
            else window.location.href = data.receipt_url;
        } catch (e: any) {
            popup?.close();
            detailError = e.message || "Could not open the receipt";
        }
    }

    async function attachReceipt(event: Event) {
        const file = (event.currentTarget as HTMLInputElement).files?.[0];
        if (!file || !selected) return;
        uploading = true;
        detailError = "";
        try {
            const updated = await uploadReceipt(selected.id, file);
            selected = updated;
            expenses = expenses.map((e) => (e.id === updated.id ? updated : e));
            flash("Receipt attached");
        } catch (e: any) {
            detailError = e.message;
        } finally {
            uploading = false;
            if (detailReceiptInput) detailReceiptInput.value = "";
        }
    }

    async function voidSelected() {
        if (!selected || !voidReason.trim()) return;
        voiding = true;
        detailError = "";
        try {
            const updated = await apiJson<Expense>(`/expenses/${selected.id}/void`, {
                method: "POST",
                body: JSON.stringify({ reason: voidReason.trim() }),
            });
            detailOpen = false;
            flash(
                updated.items.some((item) => item.restocked)
                    ? "Expense voided and delivered stock removed"
                    : "Expense voided"
            );
            await loadExpenses();
        } catch (e: any) {
            detailError = e.message;
        } finally {
            voiding = false;
        }
    }

    let topCategories = $derived(
        Object.entries(summary.by_category).filter(([, total]) => total > 0).sort((a, b) => b[1] - a[1])
    );

    // Literal class names so Tailwind keeps them.
    const CATEGORY_COLORS: Record<string, { bar: string; tag: string }> = {
        stock_purchase: { bar: "bg-blue-500", tag: "border-blue-500/30 bg-blue-500/10 text-blue-700" },
        delivery_fee: { bar: "bg-cyan-500", tag: "border-cyan-500/30 bg-cyan-500/10 text-cyan-700" },
        transport: { bar: "bg-amber-500", tag: "border-amber-500/30 bg-amber-500/10 text-amber-700" },
        supplies: { bar: "bg-violet-500", tag: "border-violet-500/30 bg-violet-500/10 text-violet-700" },
        utilities: { bar: "bg-green-500", tag: "border-green-500/30 bg-green-500/10 text-green-700" },
        rent: { bar: "bg-rose-500", tag: "border-rose-500/30 bg-rose-500/10 text-rose-700" },
        repairs: { bar: "bg-orange-500", tag: "border-orange-500/30 bg-orange-500/10 text-orange-700" },
        other: { bar: "bg-slate-400", tag: "border-slate-400/40 bg-slate-400/10 text-slate-700" },
    };
    const FALLBACK_COLOR = { bar: "bg-slate-400", tag: "border-slate-400/40 bg-slate-400/10 text-slate-700" };

    function categoryColor(category: string) {
        return CATEGORY_COLORS[category] ?? FALLBACK_COLOR;
    }

    function percent(value: number) {
        return summary.total > 0 ? Math.round((value / summary.total) * 100) : 0;
    }

    function toggleCategory(category: string) {
        filters.category = filters.category === category ? "" : category;
    }
    let selectedSupplierName = $derived(
        suppliers.find((s) => String(s.id) === filters.supplier_id)?.name
    );
    /** "Drawer", or "Separate fund · GCash": where the money came from, then how it was paid. */
    function paidFromLabel(expense: { paid_from?: string; payment_method?: string }) {
        if (expense.paid_from === "drawer") return "Drawer";
        const method = METHOD_LABELS[expense.payment_method ?? ""] ?? expense.payment_method;
        return method ? `Separate fund · ${method}` : "Separate fund";
    }
</script>

<svelte:head><title>Expenses · UpScale POS</title></svelte:head>

<div class="min-h-app bg-muted/30">
    <PageHeader title="Expenses">
        {#snippet actions()}
            <Button onclick={openCreate}><Plus class="size-4" /> Record expense</Button>
        {/snippet}
    </PageHeader>

    {#if error}
        <div class="bg-destructive/10 text-destructive text-sm px-4 py-2 text-center" role="alert">{error}</div>
    {/if}
    {#if successMessage}
        <div class="bg-green-500/10 text-green-700 text-sm px-4 py-2 text-center" role="status">{successMessage}</div>
    {/if}

    <div class="max-w-5xl mx-auto p-4 space-y-4">
        <div class="flex flex-wrap items-center gap-2">
            <div class="flex max-w-full overflow-x-auto [scrollbar-width:none]">
                <div class="inline-flex rounded-lg border bg-background p-0.5" role="tablist" aria-label="Period">
                    {#each PERIODS as option (option.value)}
                        <button
                            type="button"
                            role="tab"
                            aria-selected={period === option.value}
                            class="h-8 whitespace-nowrap rounded-md px-3 text-sm transition-colors {period === option.value ? 'bg-primary font-semibold text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}"
                            onclick={() => setPeriod(option.value)}
                        >{option.label}</button>
                    {/each}
                </div>
            </div>
            {#if period === "custom"}
                <div class="flex items-center gap-1.5">
                    <Input class="h-9 w-auto" type="date" aria-label="From" bind:value={filters.start} max={filters.end || undefined} />
                    <span class="text-sm text-muted-foreground">to</span>
                    <Input class="h-9 w-auto" type="date" aria-label="To" bind:value={filters.end} min={filters.start || undefined} />
                </div>
            {/if}
        </div>

        <div class="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
            {#if multiBranch}
                <select class="{selectClass} sm:w-auto" aria-label="Branch" bind:value={filters.branch_id}>
                    <option value="">All branches</option>
                    {#each $branchState.branches as branch}
                        <option value={String(branch.id)}>{branch.name}</option>
                    {/each}
                </select>
            {/if}
            <select class="{selectClass} sm:w-auto" aria-label="Category" bind:value={filters.category}>
                <option value="">All categories</option>
                {#each Object.entries(CATEGORY_LABELS) as [value, label]}
                    <option {value}>{label}</option>
                {/each}
            </select>
            <select class="{selectClass} sm:w-auto sm:max-w-52" aria-label="Supplier" bind:value={filters.supplier_id}>
                <option value="">All suppliers</option>
                {#if filters.supplier_id && !selectedSupplierName}
                    <option value={filters.supplier_id}>Supplier #{filters.supplier_id}</option>
                {/if}
                {#each suppliers as supplier}
                    <option value={String(supplier.id)}>{supplier.name}</option>
                {/each}
            </select>
            <select class="{selectClass} sm:w-auto" aria-label="Paid from" bind:value={filters.paid_from}>
                <option value="">Any source</option>
                <option value="drawer">Cash drawer</option>
                <option value="separate">Separate fund</option>
            </select>
            <select class="{selectClass} sm:w-auto" aria-label="Status" bind:value={filters.status}>
                <option value="active">Active</option>
                <option value="voided">Voided</option>
                <option value="">Active and voided</option>
            </select>
        </div>

        <section class="rounded-xl border bg-background p-4 space-y-3" aria-label="Where the money went">
            <div class="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
                <div>
                    <p class="text-xs text-muted-foreground">Spent {periodLabel}</p>
                    <p class="text-2xl font-semibold tabular-nums">{money(summary.total)}</p>
                    <p class="text-xs text-muted-foreground">{totalCount} record{totalCount === 1 ? "" : "s"}{filters.status === "active" ? "" : " · totals leave voided ones out"}</p>
                </div>
                <dl class="flex gap-6 text-sm">
                    <div>
                        <dt class="text-xs text-muted-foreground">From the cash drawer</dt>
                        <dd class="font-semibold tabular-nums">{money(summary.by_source.drawer)}</dd>
                    </div>
                    <div>
                        <dt class="text-xs text-muted-foreground">From a separate fund</dt>
                        <dd class="font-semibold tabular-nums">{money(summary.by_source.separate)}</dd>
                    </div>
                </dl>
            </div>
            {#if topCategories.length}
                <div class="flex h-2.5 w-full overflow-hidden rounded-full bg-muted" aria-hidden="true">
                    {#each topCategories as [category, total] (category)}
                        <div
                            class="h-full {categoryColor(category).bar} {filters.category && filters.category !== category ? 'opacity-30' : ''}"
                            style="width: {(total / summary.total) * 100}%"
                        ></div>
                    {/each}
                </div>
                <ul class="flex flex-wrap gap-x-1 gap-y-0.5" aria-label="By category">
                    {#each topCategories as [category, total] (category)}
                        <li>
                            <button
                                type="button"
                                class="flex items-center gap-2 whitespace-nowrap rounded-md px-2 py-1 text-left text-sm hover:bg-muted {filters.category === category ? 'bg-muted font-medium' : ''}"
                                aria-pressed={filters.category === category}
                                onclick={() => toggleCategory(category)}
                            >
                                <span class="size-2.5 shrink-0 rounded-full {categoryColor(category).bar}"></span>
                                <span>{CATEGORY_LABELS[category] ?? category}</span>
                                <span class="tabular-nums text-muted-foreground">{money(total)} · {percent(total)}%</span>
                            </button>
                        </li>
                    {/each}
                </ul>
            {:else if !loading}
                <p class="text-sm text-muted-foreground">Nothing spent {periodLabel}.</p>
            {/if}
        </section>

        {#if loading}
            <div class="flex items-center justify-center h-40">
                <Loader2 class="size-6 animate-spin text-muted-foreground" />
            </div>
        {:else if expenses.length === 0}
            <div class="flex flex-col items-center justify-center h-40 gap-2 rounded-xl border bg-background text-muted-foreground">
                <ReceiptText class="size-8" />
                <p class="text-sm">No expenses for these filters</p>
                <Button variant="outline" size="sm" onclick={openCreate}>Record an expense</Button>
            </div>
        {:else}
            <div class="overflow-hidden rounded-xl border bg-background">
                <div class="hidden grid-cols-[6.5rem_9rem_minmax(0,1fr)_7.5rem_8rem] gap-4 border-b bg-muted/40 px-4 py-2 text-xs font-medium text-muted-foreground md:grid">
                    <span>Date</span><span>Category</span><span>Supplier / reference</span><span>Paid from</span><span class="text-right">Amount</span>
                </div>
                <ul class="divide-y" aria-label="Expenses">
                    {#each expenses as expense (expense.id)}
                        {@const voided = expense.status === "voided"}
                        <li>
                            <button
                                class="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 px-4 py-3 text-left transition-colors hover:bg-muted/50 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring
                                    md:grid-cols-[6.5rem_9rem_minmax(0,1fr)_7.5rem_8rem] {voided ? 'bg-muted/30 text-muted-foreground' : ''}"
                                onclick={() => openDetail(expense)}
                            >
                                <span class="row-start-2 text-xs text-muted-foreground md:row-start-auto md:text-sm md:text-foreground {voided ? 'md:text-muted-foreground' : ''}">
                                    {formatDate(expense.expense_date)}
                                </span>
                                <span class="row-start-1 col-start-1 md:row-start-auto md:col-start-auto">
                                    <span class="inline-flex max-w-full items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium {categoryColor(expense.category).tag} {voided ? 'opacity-60' : ''}">
                                        {#if expense.category === "stock_purchase"}<Truck class="size-3 shrink-0" />{/if}
                                        <span class="truncate">{CATEGORY_LABELS[expense.category] ?? expense.category}</span>
                                    </span>
                                </span>
                                <span class="col-span-2 row-start-3 min-w-0 md:col-span-1 md:row-start-auto">
                                    <span class="block truncate text-sm {voided ? 'line-through' : ''}">
                                        {[expense.supplier_name, expense.reference_number].filter(Boolean).join(" · ") || expense.description || "—"}
                                    </span>
                                    <span class="block truncate text-xs text-muted-foreground">
                                        {[
                                            expense.items.length ? `${expense.items.length} item${expense.items.length > 1 ? "s" : ""}` : "",
                                            expense.recorded_by ? `by ${expense.recorded_by}` : "",
                                            multiBranch ? branchName($branchState, expense.branch_id) : "",
                                        ].filter(Boolean).join(" · ")}
                                    </span>
                                </span>
                                <span class="hidden items-center gap-1.5 text-sm md:flex">
                                    {#if voided}
                                        <Badge variant="destructive" class="text-[10px]">Voided</Badge>
                                    {:else}
                                        {paidFromLabel(expense)}
                                    {/if}
                                    {#if expense.has_receipt}<ImageIcon class="size-3.5 text-muted-foreground" aria-label="Has receipt" />{/if}
                                </span>
                                <span class="col-start-2 row-span-2 row-start-1 flex flex-col items-end gap-0.5 md:col-start-auto md:row-span-1 md:row-start-auto">
                                    <span class="font-semibold text-sm tabular-nums {voided ? 'line-through' : ''}">{money(expense.amount)}</span>
                                    <span class="flex items-center gap-1 text-xs text-muted-foreground md:hidden">
                                        {#if voided}
                                            <Badge variant="destructive" class="text-[10px]">Voided</Badge>
                                        {:else}
                                            {paidFromLabel(expense)}
                                        {/if}
                                        {#if expense.has_receipt}<ImageIcon class="size-3.5" aria-label="Has receipt" />{/if}
                                    </span>
                                </span>
                            </button>
                        </li>
                    {/each}
                </ul>
            </div>
            {#if hasMore}
                <div class="flex justify-center">
                    <Button variant="outline" size="sm" onclick={loadMore} disabled={loadingMore}>
                        {#if loadingMore}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                        Load more ({expenses.length} of {totalCount})
                    </Button>
                </div>
            {/if}
        {/if}
    </div>
</div>

<Dialog.Root bind:open={createOpen}>
    <Dialog.Content class="sm:max-w-2xl max-h-[92vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>Record expense</Dialog.Title>
            <Dialog.Description>
                For a delivery, add the items received and they'll be added to stock.
            </Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4 py-2">
            {#if form.paid_from === "separate"}
                <BranchSelect id="e-branch" bind:value={expenseBranch} />
            {:else if multiBranch}
                <p class="text-xs text-muted-foreground">Recorded under the drawer's branch.</p>
            {/if}
            <div class="grid gap-3 sm:grid-cols-3">
                <div class="space-y-1">
                    <Label for="e-date">Date</Label>
                    <Input id="e-date" type="date" bind:value={form.expense_date} max={today} />
                </div>
                <div class="space-y-1">
                    <Label for="e-category">Category</Label>
                    <select id="e-category" class={selectClass} bind:value={form.category}>
                        {#each Object.entries(CATEGORY_LABELS) as [value, label]}
                            <option {value}>{label}</option>
                        {/each}
                    </select>
                </div>
                <div class="space-y-1">
                    <Label for="e-supplier">Supplier <span class="text-muted-foreground">(optional)</span></Label>
                    <select id="e-supplier" class={selectClass} bind:value={form.supplier_id}>
                        <option value="">None</option>
                        {#each suppliers as supplier}
                            <option value={String(supplier.id)}>{supplier.name}</option>
                        {/each}
                    </select>
                </div>
            </div>

            <div class="grid gap-3 sm:grid-cols-2">
                <div class="space-y-1">
                    <Label for="e-ref">Receipt / DR no. <span class="text-muted-foreground">(optional)</span></Label>
                    <Input id="e-ref" placeholder="e.g. DR-1001" bind:value={form.reference_number} />
                </div>
                <div class="space-y-1">
                    <Label for="e-desc">Note <span class="text-muted-foreground">(optional)</span></Label>
                    <Input id="e-desc" placeholder="e.g. Morning pork delivery" bind:value={form.description} />
                </div>
            </div>

            <fieldset class="space-y-2">
                <div class="flex items-center justify-between">
                    <legend class="text-sm font-medium">Items delivered</legend>
                    <Button variant="outline" size="sm" onclick={addItem}>
                        <PackagePlus class="size-4 mr-1" /> Add item
                    </Button>
                </div>
                {#if form.items.length === 0}
                    <p class="text-xs text-muted-foreground">
                        No items. Fine for fees, fuel or other costs that aren't stock.
                    </p>
                {/if}
                {#each form.items as item, index}
                    {@const product = productFor(item.product_id)}
                    <div class="rounded-lg border p-3 grid gap-2 sm:grid-cols-12 items-end">
                        <div class="space-y-1 sm:col-span-5">
                            <Label for="i-product-{index}" class="text-xs">Product</Label>
                            <select id="i-product-{index}" class={selectClass} bind:value={item.product_id}>
                                <option value="">Not a stocked product</option>
                                {#each products as option}
                                    <option value={String(option.id)}>{option.name}</option>
                                {/each}
                            </select>
                            {#if !item.product_id}
                                <Input
                                    placeholder="Describe the item (e.g. Ice blocks)"
                                    bind:value={item.description}
                                    aria-label="Item description"
                                />
                            {/if}
                        </div>
                        <div class="space-y-1 sm:col-span-2">
                            <Label for="i-qty-{index}" class="text-xs">Qty {product ? `(${product.unit})` : ""}</Label>
                            <Input id="i-qty-{index}" type="number" min="0" step="0.001" bind:value={item.quantity} />
                        </div>
                        <div class="space-y-1 sm:col-span-2">
                            <Label for="i-cost-{index}" class="text-xs">Unit cost</Label>
                            <Input id="i-cost-{index}" type="number" min="0" step="0.01" bind:value={item.unit_cost} />
                        </div>
                        <div class="sm:col-span-2 flex items-center gap-2 h-9">
                            {#if product}
                                <input id="i-restock-{index}" type="checkbox" bind:checked={item.restock} class="size-4" />
                                <Label for="i-restock-{index}" class="text-xs font-normal">Add to stock</Label>
                            {/if}
                        </div>
                        <div class="sm:col-span-1 flex justify-end">
                            <Button variant="ghost" size="icon" aria-label="Remove item" onclick={() => removeItem(index)}>
                                <Trash2 class="size-4" />
                            </Button>
                        </div>
                    </div>
                {/each}
            </fieldset>

            <div class="grid gap-3 sm:grid-cols-2">
                <div class="space-y-1">
                    <Label for="e-amount">Amount paid (₱)</Label>
                    <Input
                        id="e-amount"
                        type="number"
                        min="0"
                        step="0.01"
                        bind:value={form.amount}
                        oninput={() => (form.amountTouched = true)}
                    />
                    {#if itemsTotal > 0}
                        <p class="text-xs text-muted-foreground">
                            Items add up to {money(itemsTotal)}
                            {#if form.amountTouched && Number(form.amount) !== Number(itemsTotal.toFixed(2))}
                                · <button class="underline" type="button" onclick={() => { form.amount = itemsTotal.toFixed(2); form.amountTouched = false; }}>use this</button>
                            {/if}
                        </p>
                    {/if}
                </div>
                <div class="space-y-1">
                    <span class="text-sm font-medium">Paid from</span>
                    <div class="flex rounded-md border overflow-hidden text-sm" role="group" aria-label="Paid from">
                        <button
                            type="button"
                            class="flex-1 px-3 py-2 {form.paid_from === 'drawer' ? 'bg-primary text-primary-foreground' : 'bg-background hover:bg-muted'}"
                            aria-pressed={form.paid_from === "drawer"}
                            disabled={openShifts.length === 0}
                            title={openShifts.length === 0 ? "No open cashier shift" : undefined}
                            onclick={() => setPaidFrom("drawer")}
                        >Cash drawer</button>
                        <button
                            type="button"
                            class="flex-1 px-3 py-2 {form.paid_from === 'separate' ? 'bg-primary text-primary-foreground' : 'bg-background hover:bg-muted'}"
                            aria-pressed={form.paid_from === "separate"}
                            onclick={() => setPaidFrom("separate")}
                        >Separate fund</button>
                    </div>
                    {#if form.paid_from === "drawer"}
                        <select class={selectClass} bind:value={form.cashier_shift_id} aria-label="Which drawer">
                            <option value="">Choose the open drawer…</option>
                            {#each openShifts as shift}
                                <option value={String(shift.id)}>{shiftLabel(shift)}</option>
                            {/each}
                        </select>
                        <p class="text-xs text-muted-foreground">
                            Comes off this shift's expected cash at close. Sales are not affected.
                        </p>
                    {:else}
                        <select class={selectClass} bind:value={form.payment_method} aria-label="Payment method">
                            {#each Object.entries(METHOD_LABELS) as [value, label]}
                                <option {value}>{label}</option>
                            {/each}
                        </select>
                    {/if}
                </div>
            </div>

            <div class="space-y-1">
                <Label for="e-receipt">Receipt photo <span class="text-muted-foreground">(optional)</span></Label>
                <input
                    id="e-receipt"
                    bind:this={receiptInput}
                    type="file"
                    accept="image/png,image/jpeg,image/webp,image/heic"
                    capture="environment"
                    class="block w-full text-sm file:mr-3 file:rounded-md file:border-0 file:bg-muted file:px-3 file:py-1.5 file:text-sm"
                    onchange={(e) => (receiptFile = (e.currentTarget as HTMLInputElement).files?.[0] ?? null)}
                />
            </div>

            {#if createError}
                <p class="text-sm text-destructive" role="alert">{createError}</p>
            {/if}
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={() => (createOpen = false)}>Cancel</Button>
            <Button
                onclick={saveExpense}
                disabled={saving || !(Number(form.amount) > 0) || (multiBranch && form.paid_from === "separate" && !expenseBranch)}
            >
                {#if saving}<Loader2 class="size-4 mr-1 animate-spin" />{/if}
                Save expense
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={detailOpen}>
    <Dialog.Content class="sm:max-w-lg max-h-[92vh] overflow-y-auto">
        {#if selected}
            <Dialog.Header>
                <Dialog.Title>
                    {CATEGORY_LABELS[selected.category] ?? selected.category} · {money(selected.amount)}
                </Dialog.Title>
                <Dialog.Description>
                    {formatDate(selected.expense_date)}
                    {#if selected.recorded_by}· recorded by {selected.recorded_by}{/if}
                </Dialog.Description>
            </Dialog.Header>

            <dl class="grid grid-cols-3 gap-x-3 gap-y-2 text-sm py-2">
                <dt class="text-muted-foreground">Supplier</dt>
                <dd class="col-span-2">{selected.supplier_name ?? "—"}</dd>
                <dt class="text-muted-foreground">Reference</dt>
                <dd class="col-span-2">{selected.reference_number ?? "—"}</dd>
                <dt class="text-muted-foreground">Paid from</dt>
                <dd class="col-span-2">
                    {selected.paid_from === "drawer"
                        ? `Cash drawer (shift #${selected.cashier_shift_id})`
                        : `Separate fund · ${METHOD_LABELS[selected.payment_method] ?? selected.payment_method}`}
                </dd>
                {#if selected.description}
                    <dt class="text-muted-foreground">Note</dt>
                    <dd class="col-span-2">{selected.description}</dd>
                {/if}
                {#if selected.status === "voided"}
                    <dt class="text-muted-foreground">Voided</dt>
                    <dd class="col-span-2 text-destructive">
                        by {selected.voided_by ?? "—"}: {selected.void_reason}
                    </dd>
                {/if}
            </dl>

            {#if selected.items.length}
                <div class="rounded-lg border divide-y text-sm">
                    {#each selected.items as item}
                        <div class="flex items-center gap-2 px-3 py-2">
                            <span class="flex-1">{item.description}</span>
                            <span class="tabular-nums text-muted-foreground">
                                {item.quantity} {item.unit ?? ""}
                                {#if item.unit_cost !== null}× {money(item.unit_cost)}{/if}
                            </span>
                            {#if item.restocked}
                                <Badge variant="secondary" class="text-[10px]">Restocked</Badge>
                            {/if}
                        </div>
                    {/each}
                </div>
            {/if}

            <div class="flex flex-wrap gap-2 pt-3">
                {#if selected.has_receipt}
                    <Button variant="outline" size="sm" onclick={viewReceipt}>
                        <ImageIcon class="size-4 mr-1" /> View receipt
                    </Button>
                {/if}
                {#if selected.status === "active"}
                    <input
                        bind:this={detailReceiptInput}
                        type="file"
                        accept="image/png,image/jpeg,image/webp,image/heic"
                        capture="environment"
                        class="hidden"
                        onchange={attachReceipt}
                    />
                    <Button variant="outline" size="sm" disabled={uploading} onclick={() => detailReceiptInput?.click()}>
                        {#if uploading}<Loader2 class="size-4 mr-1 animate-spin" />{:else}<Camera class="size-4 mr-1" />{/if}
                        {selected.has_receipt ? "Replace receipt" : "Attach receipt"}
                    </Button>
                {/if}
            </div>

            {#if selected.status === "active"}
                <div class="border-t mt-3 pt-3 space-y-2">
                    <Label for="void-reason" class="text-sm">Void this expense</Label>
                    <p class="text-xs text-muted-foreground">
                        Restocked items are taken back out of stock.
                        Drawer payouts can only be voided while their shift is open.
                    </p>
                    <div class="flex gap-2">
                        <Input id="void-reason" placeholder="Reason (required)" bind:value={voidReason} />
                        <Button
                            variant="destructive"
                            size="sm"
                            class="h-9"
                            disabled={voiding || !voidReason.trim()}
                            onclick={voidSelected}
                        >
                            {#if voiding}<Loader2 class="size-4 mr-1 animate-spin" />{:else}<Ban class="size-4 mr-1" />{/if}
                            Void
                        </Button>
                    </div>
                </div>
            {/if}

            {#if detailError}
                <p class="text-sm text-destructive pt-2" role="alert">{detailError}</p>
            {/if}
        {/if}
    </Dialog.Content>
</Dialog.Root>
