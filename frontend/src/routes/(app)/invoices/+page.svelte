<script lang="ts">
    import { dateOnly, dateTime, invoiceNumber, peso } from "$lib/format";
    import { onMount } from "svelte";
    import { apiFetch, apiJson } from "$lib/api";
    import { goto } from "$app/navigation";
    import { Button } from "$lib/components/ui/button";
    import { Badge } from "$lib/components/ui/badge";
    import { Input } from "$lib/components/ui/input";
    import { Separator } from "$lib/components/ui/separator";
    import * as Dialog from "$lib/components/ui/dialog";
    import * as Sheet from "$lib/components/ui/sheet";
    import * as AlertDialog from "$lib/components/ui/alert-dialog";
    import PageHeader from "$lib/components/PageHeader.svelte";
    import TerminalSelect from "$lib/components/TerminalSelect.svelte";
    import ReturnDialog from "./ReturnDialog.svelte";
    import { openPrintable } from "$lib/documents";
    import {
        needsTerminalPick, rememberTerminal, terminalLabel, terminalPayload, terminalState,
    } from "$lib/terminals";
    import { auth } from "$lib/stores/auth";
    import { can } from "$lib/permissions";
    import { Search, Ban, Loader2, Download, FileText, LockKeyhole, Printer, Undo2, X } from "lucide-svelte";

    // --- State ---
    const PAGE_SIZE = 50;
    let invoices = $state<any[]>([]);
    let summary = $state({ invoice_count: 0, active_count: 0, voided_count: 0, active_total: 0 });
    let totalCount = $state(0);
    let hasMore = $state(false);
    let loadingMore = $state(false);
    let searchTimer: ReturnType<typeof setTimeout> | undefined;
    let loading = $state(true);
    let error = $state("");
    let successMessage = $state("");
    let searchQuery = $state("");
    const today = () => new Date().toLocaleDateString("en-CA");
    let period = $state<"today" | "7d" | "30d" | "all" | "date">("today");
    let selectedDate = $state(today());
    let statusFilter = $state<"" | "active" | "voided">("");
    // The day the export buttons act on: today, or the day picked.
    let exportDate = $derived(period === "today" ? today() : period === "date" ? selectedDate : "");

    // The selected sale opens beside the list on wide screens, in a sheet otherwise.
    let panelOpen = $state(false);
    let wide = $state(true);
    let phone = $state(false);
    // With the panel beside it the list is narrow, so rows use the two-line layout.
    let fullRows = $derived(!(wide && panelOpen));

    // --- Dialog state ---
    let voidDialogOpen = $state(false);
    let selectedInvoice = $state<any>(null);
    let voidReason = $state("");
    let voidLoading = $state(false);
    let returnDialogOpen = $state(false);
    let canReturnMore = $derived(
        selectedInvoice?.status === "active" &&
        (selectedInvoice?.items ?? []).some(
            (item: any) => Number(item.quantity) - Number(item.returned_quantity ?? 0) > 0
        )
    );
    let zReadings = $state<any[]>([]);
    let zDialogOpen = $state(false);
    let zPassword = $state("");
    let zLoading = $state(false);
    // X/Z readings are per terminal; pick one when the business has several.
    let readingTerminal = $state("");
    let multiTerminal = $derived(needsTerminalPick($terminalState.terminals));
    let needsTerminal = $derived(multiTerminal && !readingTerminal);

    // --- Derived ---
    // Totals come from the server and cover the whole selected period,
    // not only the invoices loaded on this page.
    let totalSales = $derived(summary.active_total);
    let totalTransactions = $derived(summary.active_count);
    let voidCount = $derived(summary.voided_count);

    // --- Load ---
    onMount(() => {
        const token = localStorage.getItem("access_token");
        if (!token) { goto("/login"); return; }
        const wideQuery = window.matchMedia("(min-width: 64rem)");
        const phoneQuery = window.matchMedia("(max-width: 47.98rem)");
        const sync = () => { wide = wideQuery.matches; phone = phoneQuery.matches; };
        sync();
        wideQuery.addEventListener("change", sync);
        phoneQuery.addEventListener("change", sync);
        // The Dashboard's voids card links here filtered to voided sales.
        const linkedStatus = new URLSearchParams(location.search).get("status");
        if (linkedStatus === "voided" || linkedStatus === "active") statusFilter = linkedStatus;
        void loadInvoices();
        return () => {
            wideQuery.removeEventListener("change", sync);
            phoneQuery.removeEventListener("change", sync);
        };
    });

    function invoiceListPath(offset: number) {
        const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
        if (period === "today") {
            params.set("date", today());
        } else if (period === "date") {
            params.set("date", selectedDate);
        } else if (period !== "all") {
            const days = period === "7d" ? 7 : 30;
            params.set("start", new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString());
        }
        if (statusFilter) params.set("status", statusFilter);
        const search = searchQuery.trim();
        if (search) params.set("q", search);
        return `/invoices/?${params.toString()}`;
    }

    type InvoicePage = {
        items: any[];
        total_count: number;
        has_more: boolean;
        summary: typeof summary;
    };

    function applyPage(page: InvoicePage, append: boolean) {
        invoices = append ? [...invoices, ...page.items] : page.items;
        totalCount = page.total_count;
        hasMore = page.has_more;
        summary = page.summary;
    }

    async function loadInvoices() {
        loading = true;
        try {
            const [page, readings] = await Promise.all([
                apiJson<InvoicePage>(invoiceListPath(0)),
                apiJson<any[]>("/readings/z"),
            ]);
            applyPage(page, false);
            zReadings = readings;
        } catch {
            error = "Failed to load invoices";
        } finally {
            loading = false;
        }
    }

    async function loadMoreInvoices() {
        loadingMore = true;
        try {
            applyPage(await apiJson<InvoicePage>(invoiceListPath(invoices.length)), true);
        } catch {
            flash("Failed to load more invoices", true);
        } finally {
            loadingMore = false;
        }
    }

    function onSearchInput() {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(loadInvoices, 300);
    }

    function flash(msg: string, isError = false) {
        if (isError) { error = msg; setTimeout(() => error = "", 4000); }
        else { successMessage = msg; setTimeout(() => successMessage = "", 3000); }
    }

    async function openViewDialog(invoice: any) {
        selectedInvoice = invoice;
        panelOpen = true;
        try {
            // The detail adds the void slip, return slips and returned quantities.
            const detail = await apiJson<any>(`/invoices/${invoice.id}`);
            if (selectedInvoice?.id === invoice.id) selectedInvoice = detail;
        } catch (e: any) {
            flash(e.message, true);
        }
    }

    async function printDocument(path: string) {
        try {
            await openPrintable(path);
        } catch (e: any) {
            flash(e.message, true);
        }
    }

    async function onReturned(returned: any) {
        flash(`Return slip ${returned.display_return_number} recorded — refund ${peso(Number(returned.refund_amount))}`);
        await loadInvoices();
        await openViewDialog(selectedInvoice);
    }

    function openVoidDialog(invoice: any) {
        selectedInvoice = invoice;
        voidReason = "";
        voidDialogOpen = true;
    }

    async function voidInvoice() {
        voidLoading = true;
        try {
            const result = await apiJson<any>(`/invoices/${selectedInvoice.id}/void`, {
                method: "POST",
                body: JSON.stringify({ reason: voidReason }),
            });
            const slip = result.void_document;
            flash(slip
                ? `Invoice ${invoiceNumber(selectedInvoice)} voided — void slip ${slip.display_void_number}`
                : `Invoice ${invoiceNumber(selectedInvoice)} voided`);

            voidDialogOpen = false;
            await loadInvoices();
            // Reopen the sale so the void slip can be printed with one click.
            await openViewDialog(selectedInvoice);
        } catch (e: any) {
            flash(e.message, true);
        } finally {
            voidLoading = false;
        }
    }

    async function selectPeriod(value: typeof period) {
        period = value;
        await loadInvoices();
    }

    async function selectStatus(value: typeof statusFilter) {
        statusFilter = value;
        await loadInvoices();
    }

    function closePanel() {
        panelOpen = false;
    }

    const PAYMENT_LABELS: Record<string, string> = {
        cash: "Cash", gcash: "GCash", maya: "Maya", card: "Card", bank_transfer: "Bank transfer",
    };
    function paymentLabel(mode: string | null | undefined) {
        return mode ? (PAYMENT_LABELS[mode] ?? mode.replaceAll("_", " ")) : "—";
    }

    const TAX_LABELS: Record<string, string> = {
        vatable: "VATable", vat_exempt: "VAT-exempt", zero_rated: "Zero-rated", sspt: "SSPT",
    };
    function taxLabel(value: string) {
        return TAX_LABELS[value] ?? value.replaceAll("_", " ");
    }

    function timeOnly(iso: string) {
        return new Date(iso).toLocaleTimeString("en-PH", { timeZone: "Asia/Manila", hour: "numeric", minute: "2-digit" });
    }

    async function generateZReading() {
        if (!zPassword) return;
        zLoading = true;
        try {
            await apiJson("/auth/verify-password", {
                method: "POST",
                body: JSON.stringify({ password: zPassword }),
            });
            const reading = await apiJson<any>("/readings/z", {
                method: "POST",
                body: JSON.stringify({ password: zPassword, ...terminalPayload(readingTerminal) }),
            });
            rememberTerminal(readingTerminal);
            flash(`Z-Reading #${reading.z_counter} generated for ${terminalLabel(reading)}`);
            zDialogOpen = false;
            zPassword = "";
            await loadInvoices();
        } catch (e: any) {
            flash(e.message, true);
        } finally {
            zLoading = false;
        }
    }

    async function downloadFile(path: string, fallbackName: string) {
        try {
            const response = await apiFetch(path);
            if (!response.ok) {
                const data = await response.json();
                throw new Error(data.error || "Export failed");
            }
            const blob = await response.blob();
            const disposition = response.headers.get("Content-Disposition") ?? "";
            const match = disposition.match(/filename="?([^"]+)"?/);
            const url = URL.createObjectURL(blob);
            const anchor = document.createElement("a");
            anchor.href = url;
            anchor.download = match?.[1] ?? fallbackName;
            anchor.click();
            URL.revokeObjectURL(url);
        } catch (e: any) {
            flash(e.message, true);
        }
    }

    async function openInvoiceDocument(invoice: any, reprint = false) {
        const popup = window.open("", "_blank");
        try {
            const response = await apiFetch(
                `/invoices/${invoice.id}/${reprint ? "reprint" : "print"}`,
                { method: reprint ? "POST" : "GET" }
            );
            if (!response.ok) {
                const data = await response.json();
                throw new Error(data.error || "Unable to open invoice");
            }
            const html = await response.text();
            if (!popup) throw new Error("Allow popups to print invoices");
            popup.document.open();
            popup.document.write(html);
            popup.document.close();
            if (reprint) {
                flash(`Invoice ${invoiceNumber(invoice)} reprint recorded`);
                await loadInvoices();
            }
        } catch (e: any) {
            popup?.close();
            flash(e.message, true);
        }
    }

    function formatDate(iso: string) {
        return dateTime(iso);
    }
</script>

<svelte:head><title>Sales history · UpScale POS</title></svelte:head>

{#snippet saleDetail(sale: any)}
    <div class="flex items-start gap-3 border-b p-4">
        <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
                <h2 class="font-mono text-base font-semibold">{invoiceNumber(sale)}</h2>
                {#if sale.status === "voided"}
                    <Badge variant="destructive" class="text-xs">Voided</Badge>
                {:else if sale.returns?.length}
                    <Badge variant="outline" class="border-amber-500/40 text-xs text-amber-800">Returned</Badge>
                {/if}
            </div>
            <p class="text-xs text-muted-foreground">
                {formatDate(sale.date_time)} · {paymentLabel(sale.payment_mode)}{sale.cashier_name ? ` · ${sale.cashier_name}` : ""}{sale.terminal_code ? ` · ${sale.terminal_code}` : ""}
            </p>
        </div>
        {#if wide}
            <Button variant="ghost" size="icon" class="-mr-2 size-9" aria-label="Close sale details" onclick={closePanel}>
                <X class="size-4" />
            </Button>
        {/if}
    </div>

    <div class="flex-1 space-y-4 overflow-y-auto p-4">
        {#if sale.buyer_name || sale.discount_beneficiary_name}
            <p class="text-sm">
                <span class="text-muted-foreground">Customer:</span>
                {sale.buyer_name ?? sale.discount_beneficiary_name}{sale.discount_id_no ? ` · ID ${sale.discount_id_no}` : ""}
            </p>
        {/if}

        <ul class="space-y-2" aria-label="Items">
            {#each sale.items as item (item.id ?? item.description)}
                <li class="flex justify-between gap-3 text-sm">
                    <div class="min-w-0">
                        <p class="font-medium">{item.description}</p>
                        <p class="text-xs text-muted-foreground">
                            {item.quantity} × {peso(Number(item.unit_cost))}
                            · {taxLabel(item.tax_line_classification)}
                            {#if sale.discount_amount > 0 && item.statutory_discount_eligible === false} · no statutory discount{/if}
                        </p>
                        {#if Number(item.returned_quantity) > 0}
                            <p class="text-xs text-amber-700">{item.returned_quantity} returned</p>
                        {/if}
                    </div>
                    <span class="shrink-0 font-medium tabular-nums">{peso(Number(item.line_total))}</span>
                </li>
            {/each}
        </ul>

        <Separator />

        <dl class="space-y-1 text-sm">
            {#if sale.vat_exempt_sales > 0}
                <div class="flex justify-between text-muted-foreground"><dt>VAT-exempt sales</dt><dd class="tabular-nums">{peso(Number(sale.vat_exempt_sales))}</dd></div>
            {/if}
            {#if sale.vatable_sales > 0}
                <div class="flex justify-between text-muted-foreground"><dt>VATable sales</dt><dd class="tabular-nums">{peso(Number(sale.vatable_sales))}</dd></div>
                <div class="flex justify-between text-muted-foreground"><dt>VAT (12%)</dt><dd class="tabular-nums">{peso(Number(sale.vat_amount))}</dd></div>
            {/if}
            {#if sale.sspt_sales > 0}
                <div class="flex justify-between text-muted-foreground"><dt>SSPT sales (3%)</dt><dd class="tabular-nums">{peso(Number(sale.sspt_sales))}</dd></div>
            {/if}
            {#if sale.discount_amount > 0}
                {#if sale.discount_base != null}
                    <div class="flex justify-between text-muted-foreground"><dt>Discount-eligible sales</dt><dd class="tabular-nums">{peso(Number(sale.discount_base))}</dd></div>
                {/if}
                <div class="flex justify-between text-muted-foreground"><dt>Discount ({sale.discount_label ?? sale.discount_type?.toUpperCase()})</dt><dd class="tabular-nums">−{peso(Number(sale.discount_amount))}</dd></div>
                {#if Number(sale.vat_deduction) > 0}
                    <div class="flex justify-between text-muted-foreground"><dt>VAT deduction</dt><dd class="tabular-nums">−{peso(Number(sale.vat_deduction))}</dd></div>
                {/if}
            {/if}
            <div class="flex justify-between pt-1 text-base font-semibold"><dt>Total</dt><dd class="tabular-nums">{peso(Number(sale.total_amount))}</dd></div>
            {#if sale.payment_mode === "cash" && sale.cash_tendered != null}
                <div class="flex justify-between text-muted-foreground"><dt>Cash received</dt><dd class="tabular-nums">{peso(Number(sale.cash_tendered))}</dd></div>
                <div class="flex justify-between text-muted-foreground"><dt>Change</dt><dd class="tabular-nums">{peso(Number(sale.change_amount ?? 0))}</dd></div>
            {/if}
        </dl>

        {#if sale.status === "voided"}
            <div class="flex items-center gap-2 rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
                <span class="flex-1">
                    Voided {sale.voided_at ? formatDate(sale.voided_at) : ""}{#if sale.voided_reason}{" — "}{sale.voided_reason}{/if}
                    {#if sale.void_document}<span class="block font-medium">Void slip {sale.void_document.display_void_number}</span>{/if}
                </span>
                {#if sale.void_document}
                    <Button variant="outline" size="sm" onclick={() => printDocument(`/invoices/${sale.id}/void-slip`)}>
                        <Printer class="size-4" /> Void slip
                    </Button>
                {/if}
            </div>
        {/if}

        {#if sale.returns?.length}
            <div class="space-y-2">
                <p class="text-xs font-medium uppercase tracking-wide text-muted-foreground">Returns · {peso(Number(sale.refunded_total))} refunded</p>
                {#each sale.returns as returned (returned.id)}
                    <div class="flex items-center gap-2 rounded-lg border px-3 py-2 text-sm">
                        <div class="min-w-0 flex-1">
                            <p class="font-medium">Return slip {returned.terminal_code ? `${returned.terminal_code} ` : ""}{returned.display_return_number}</p>
                            <p class="truncate text-xs text-muted-foreground">{formatDate(returned.created_at)} · {returned.reason}</p>
                        </div>
                        <span class="tabular-nums">{peso(Number(returned.refund_amount))}</span>
                        <Button variant="ghost" size="icon" aria-label="Print return slip {returned.display_return_number}"
                            onclick={() => printDocument(`/returns/${returned.id}/print`)}>
                            <Printer class="size-4" />
                        </Button>
                    </div>
                {/each}
            </div>
        {/if}
    </div>

    <div class="flex flex-wrap gap-2 border-t p-4">
        <Button variant="outline" class="h-9" onclick={() => openInvoiceDocument(sale)}><Printer class="size-4" /> Print</Button>
        <Button variant="outline" class="h-9" onclick={() => openInvoiceDocument(sale, true)}><Printer class="size-4" /> Reprint</Button>
        {#if canReturnMore && can($auth, "sales.return")}
            <Button variant="outline" class="h-9" onclick={() => (returnDialogOpen = true)}><Undo2 class="size-4" /> Return items</Button>
        {/if}
        {#if sale.status === "active" && can($auth, "sales.void") && !sale.returns?.length}
            <Button variant="outline" class="h-9 text-destructive hover:bg-destructive/10 hover:text-destructive" onclick={() => openVoidDialog(sale)}>
                <Ban class="size-4" /> Void
            </Button>
        {/if}
    </div>
{/snippet}

<div class="min-h-app bg-muted/30">
    <PageHeader title="Sales history" subtitle="Every sale, return and void" />

    {#if error}
        <div class="bg-destructive/10 px-4 py-2 text-center text-sm text-destructive" role="alert">{error}</div>
    {/if}
    {#if successMessage}
        <div class="bg-green-500/10 px-4 py-2 text-center text-sm text-green-700" role="status">{successMessage}</div>
    {/if}

    <div class="mx-auto flex max-w-7xl gap-6 p-4 md:p-6">
        <div class="min-w-0 flex-1 space-y-4">
            <!-- Toolbar: period, search, status -->
            <div class="flex flex-wrap items-center gap-2">
                <div class="flex overflow-x-auto rounded-lg border bg-background p-0.5" role="group" aria-label="Period">
                    {#each [["today", "Today"], ["7d", "7 days"], ["30d", "30 days"], ["all", "All"], ["date", "Pick a day"]] as [value, label]}
                        <button
                            class="h-8 shrink-0 rounded-md px-3 text-sm whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring
                                {period === value ? 'bg-primary font-semibold text-primary-foreground' : 'text-foreground/80 hover:bg-muted'}"
                            aria-pressed={period === value}
                            onclick={() => selectPeriod(value as typeof period)}
                        >{label}</button>
                    {/each}
                </div>
                {#if period === "date"}
                    <Input type="date" class="h-9 w-auto" bind:value={selectedDate} onchange={loadInvoices} aria-label="Business date" />
                {/if}
                <div class="relative min-w-48 flex-1">
                    <Search class="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                    <Input placeholder="Invoice number or customer" bind:value={searchQuery} oninput={onSearchInput} class="h-9 pl-9" aria-label="Search sales" />
                </div>
                <div class="flex rounded-lg border bg-background p-0.5" role="group" aria-label="Status">
                    {#each [["", "All"], ["active", "Completed"], ["voided", "Voided"]] as [value, label]}
                        <button
                            class="h-8 rounded-md px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring
                                {statusFilter === value ? 'bg-muted font-semibold' : 'text-foreground/80 hover:bg-muted/60'}"
                            aria-pressed={statusFilter === value}
                            onclick={() => selectStatus(value as typeof statusFilter)}
                        >{label}</button>
                    {/each}
                </div>
            </div>

            <!-- Totals for the whole period -->
            <dl class="grid grid-cols-3 gap-3">
                <div class="rounded-xl border bg-background p-3"><dt class="text-xs text-muted-foreground">Sales</dt><dd class="mt-0.5 text-lg font-semibold tabular-nums md:text-xl">{peso(totalSales)}</dd></div>
                <div class="rounded-xl border bg-background p-3"><dt class="text-xs text-muted-foreground">Transactions</dt><dd class="mt-0.5 text-lg font-semibold tabular-nums md:text-xl">{totalTransactions}</dd></div>
                <div class="rounded-xl border bg-background p-3"><dt class="text-xs text-muted-foreground">Voids</dt><dd class="mt-0.5 text-lg font-semibold tabular-nums md:text-xl">{voidCount}</dd></div>
            </dl>

            {#if exportDate}
                <div class="flex flex-wrap items-center gap-2 text-sm">
                    <span class="text-xs text-muted-foreground">Download for {dateOnly(exportDate)}:</span>
                    <Button variant="outline" size="sm" onclick={() => downloadFile(`/invoices/export?date=${exportDate}`, `invoices-${exportDate}.xlsx`)}><Download class="size-4" /> Invoices and voids</Button>
                    {#if can($auth, "reports")}
                        <Button variant="outline" size="sm" onclick={() => downloadFile(`/readings/ejournal/export?date=${exportDate}`, `ejournal-${exportDate}.txt`)}><Download class="size-4" /> E-journal</Button>
                        <Button variant="outline" size="sm" onclick={() => downloadFile(`/readings/statutory-discounts/export?date=${exportDate}`, `statutory-discount-books-${exportDate}.xlsx`)}><Download class="size-4" /> Discount books</Button>
                    {/if}
                    {#if can($auth, "compliance")}
                        <Button variant="outline" size="sm" onclick={() => downloadFile(`/compliance/audit-log/export?date=${exportDate}`, `activity-log-${exportDate}.xlsx`)}><Download class="size-4" /> Activity log</Button>
                    {/if}
                </div>
            {/if}

            <!-- Sales list -->
            <section class="overflow-hidden rounded-xl border bg-background" aria-label="Sales">
                {#if loading}
                    <div class="flex h-40 items-center justify-center"><Loader2 class="size-6 animate-spin text-muted-foreground" /></div>
                {:else if invoices.length === 0}
                    <div class="flex h-40 flex-col items-center justify-center gap-2 text-muted-foreground">
                        <FileText class="size-8" />
                        <p class="text-sm">{searchQuery.trim() ? "No sales match your search" : "No sales in this period"}</p>
                    </div>
                {:else}
                    <div class="hidden grid-cols-[5.5rem_minmax(0,1fr)_7rem_minmax(0,1fr)_7rem] gap-3 border-b px-4 py-2 text-xs text-muted-foreground {fullRows ? 'md:grid' : ''}">
                        <span>Time</span><span>Invoice</span><span>Payment</span><span>Cashier</span><span class="text-right">Total</span>
                    </div>
                    <ul class="divide-y">
                        {#each invoices as invoice (invoice.id)}
                            {@const selected = panelOpen && selectedInvoice?.id === invoice.id}
                            <li>
                                <button
                                    class="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 px-4 py-3 text-left text-sm transition-colors
                                        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring
                                        {fullRows ? 'md:grid-cols-[5.5rem_minmax(0,1fr)_7rem_minmax(0,1fr)_7rem]' : ''}
                                        {selected ? 'bg-primary/10' : 'hover:bg-muted/50'}"
                                    aria-current={selected ? "true" : undefined}
                                    onclick={() => openViewDialog(invoice)}
                                >
                                    <span class="hidden text-muted-foreground {fullRows ? 'md:block' : ''}">{timeOnly(invoice.date_time)}</span>
                                    <span class="min-w-0">
                                        <span class="flex items-center gap-2">
                                            <span class="whitespace-nowrap font-mono font-semibold {invoice.status === 'voided' ? 'text-muted-foreground line-through' : ''}">{invoiceNumber(invoice)}</span>
                                            {#if invoice.status === "voided"}<Badge variant="destructive" class="text-[11px]">Voided</Badge>{/if}
                                        </span>
                                        <span class="block truncate text-xs text-muted-foreground {fullRows ? 'md:hidden' : ''}">
                                            {timeOnly(invoice.date_time)} · {paymentLabel(invoice.payment_mode)}{invoice.cashier_name ? ` · ${invoice.cashier_name}` : ""}
                                        </span>
                                        <span class="hidden text-xs text-muted-foreground {fullRows ? 'md:block' : ''}">{invoice.items.length} item{invoice.items.length !== 1 ? "s" : ""}{period !== "today" ? ` · ${dateTime(invoice.date_time).split(",")[0]}` : ""}</span>
                                    </span>
                                    <span class="hidden {fullRows ? 'md:block' : ''}">{paymentLabel(invoice.payment_mode)}</span>
                                    <span class="hidden truncate {fullRows ? 'md:block' : ''}">{invoice.cashier_name ?? "—"}</span>
                                    <span class="text-right font-semibold tabular-nums {invoice.status === 'voided' ? 'text-muted-foreground line-through' : ''}">{peso(Number(invoice.total_amount))}</span>
                                </button>
                            </li>
                        {/each}
                    </ul>
                    <div class="flex flex-col items-center gap-2 border-t p-3 text-xs text-muted-foreground">
                        <p role="status">Showing {invoices.length} of {totalCount}</p>
                        {#if hasMore}
                            <Button variant="outline" size="sm" onclick={loadMoreInvoices} disabled={loadingMore}>
                                {#if loadingMore}<Loader2 class="size-4 animate-spin" />{/if}
                                Load more
                            </Button>
                        {/if}
                    </div>
                {/if}
            </section>

            <!-- End of shift / end of day readings -->
            <section class="space-y-3 rounded-xl border bg-background p-4" aria-labelledby="readings-heading">
                <div>
                    <h2 id="readings-heading" class="text-sm font-semibold">End of shift and end of day</h2>
                    <p class="text-xs text-muted-foreground">X-Reading closes a shift's numbers; Z-Reading closes the business day (BIR RMO 24-2023).</p>
                </div>
                <div class="max-w-xs"><TerminalSelect id="reading-terminal" bind:value={readingTerminal} /></div>
                <div class="flex flex-wrap gap-2">
                    {#if can($auth, "pos")}
                        <Button variant="outline" size="sm" disabled={needsTerminal} onclick={async () => {
                            try {
                                const r = await apiJson<any>("/readings/x", { method: "POST", body: JSON.stringify(terminalPayload(readingTerminal)) });
                                rememberTerminal(readingTerminal);
                                flash(`X-Reading for ${terminalLabel(r)} — ${peso(Number(r.total_sales))} total sales, ${r.transaction_count} transactions`);
                            } catch (e: any) { flash(e.message, true); }
                        }}>X-Reading (end of shift)</Button>
                    {/if}
                    {#if can($auth, "readings.z")}
                        <Button variant="outline" size="sm" disabled={needsTerminal} onclick={() => { zPassword = ""; zDialogOpen = true; }}>
                            <LockKeyhole class="size-4" /> Z-Reading (end of day)
                        </Button>
                    {/if}
                </div>
                {#if zReadings.length > 0}
                    <ul class="divide-y rounded-lg border" aria-label="Z-Readings">
                        {#each zReadings as reading}
                            <li class="flex items-center gap-3 p-3">
                                <div class="flex-1">
                                    <p class="text-sm font-medium">
                                        Z-Reading #{reading.z_counter}
                                        {#if multiTerminal}<span class="text-xs font-normal text-muted-foreground">· {terminalLabel(reading)}</span>{/if}
                                    </p>
                                    <p class="text-xs text-muted-foreground">{dateOnly(reading.business_date)} · {peso(reading.total_sales)}</p>
                                </div>
                                <Button variant="outline" size="sm"
                                    onclick={() => downloadFile(`/readings/z/${reading.id}/export`, `z-reading-${reading.business_date}${reading.terminal_code ? `-${reading.terminal_code}` : ""}.xlsx`)}>
                                    <Download class="size-4" /> Excel
                                </Button>
                            </li>
                        {/each}
                    </ul>
                {/if}
            </section>
        </div>

        {#if wide && panelOpen && selectedInvoice}
            <aside class="sticky top-[5.5rem] flex max-h-[calc(100dvh-7rem)] w-[400px] shrink-0 flex-col self-start rounded-xl border bg-background shadow-sm" aria-label="Sale details">
                {@render saleDetail(selectedInvoice)}
            </aside>
        {/if}
    </div>
</div>

<Sheet.Root open={!wide && panelOpen} onOpenChange={(next) => { if (!next) closePanel(); }}>
    <Sheet.Content side={phone ? "bottom" : "right"}
        class="gap-0 p-0 {phone ? 'max-h-[88dvh] rounded-t-2xl' : 'w-full sm:max-w-md'}">
        <Sheet.Title class="sr-only">Sale details</Sheet.Title>
        {#if selectedInvoice}
            <div class="flex min-h-0 flex-1 flex-col">{@render saleDetail(selectedInvoice)}</div>
        {/if}
    </Sheet.Content>
</Sheet.Root>

<ReturnDialog bind:open={returnDialogOpen} invoice={selectedInvoice} onDone={onReturned} />

<!-- Void Confirmation -->
<AlertDialog.Root bind:open={voidDialogOpen}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>Void invoice {selectedInvoice ? invoiceNumber(selectedInvoice) : ""}?</AlertDialog.Title>
            <AlertDialog.Description>
                This will void the invoice and restore stock for all items.
                Per BIR requirements, voided invoices are retained in records.
            </AlertDialog.Description>
        </AlertDialog.Header>
        <div class="px-6 pb-2">
            <Input
                placeholder="Reason for voiding"
                bind:value={voidReason}
                aria-label="Void reason"
            />
        </div>
        <AlertDialog.Footer>
            <AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
            <AlertDialog.Action
                class="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                onclick={voidInvoice}
                disabled={voidLoading || !voidReason.trim()}
                aria-busy={voidLoading}>
                {#if voidLoading}
                    <Loader2 class="size-4 animate-spin mr-1" />
                {/if}
                Void Invoice
            </AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>

<Dialog.Root bind:open={zDialogOpen}>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>Confirm Z-Reading</Dialog.Title>
            <Dialog.Description>
                Enter your password to close today's business date. New invoices will be blocked after generation.
            </Dialog.Description>
        </Dialog.Header>
        <Input
            type="password"
            bind:value={zPassword}
            placeholder="Current password"
            autocomplete="current-password"
            aria-label="Password confirmation"
            onkeydown={(event) => { if (event.key === "Enter") generateZReading(); }}
        />
        <Dialog.Footer>
            <Button variant="outline" onclick={() => zDialogOpen = false}>Cancel</Button>
            <Button onclick={generateZReading} disabled={!zPassword || zLoading} aria-busy={zLoading}>
                {#if zLoading}<Loader2 class="size-4 animate-spin mr-1" />{/if}
                Generate Z-Reading
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
