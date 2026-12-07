<script lang="ts">
    import { onMount } from "svelte";
    import { tick } from "svelte";
    import { auth } from "$lib/stores/auth";
    import { canOpen } from "$lib/permissions";
    import PinSwitchDialog from "$lib/components/PinSwitchDialog.svelte";
    import { cart, cartSummary } from "$lib/stores/cart";
    import { apiJson, apiFetch, API_BASE, OfflineInvoiceQueuedError, currentSessionContext, revokeCurrentSession } from "$lib/api";
    import { isNetworkFailure, readSnapshot, saveSnapshot } from "$lib/device-snapshot";
    import { tinError } from "$lib/tax-ids";
    import NotificationBell from "$lib/components/NotificationBell.svelte";
    import { goto } from "$app/navigation";
    import { Button } from "$lib/components/ui/button";
    import { Badge } from "$lib/components/ui/badge";
    import { Separator } from "$lib/components/ui/separator";
    import { Input } from "$lib/components/ui/input";
    import { Label } from "$lib/components/ui/label";
    import {
        subscribeQueuedRequests,
        subscribeQueueSyncOutcomes,
        type QueuedRequest,
    } from "$lib/offline-queue";
    import { createCheckoutIdentity } from "$lib/checkout-identity";
    import { resolveProductImageUrls } from "$lib/product-images";
    import * as Select from "$lib/components/ui/select";
    import * as Sheet from "$lib/components/ui/sheet";
    import * as Dialog from "$lib/components/ui/dialog";
    import {
        ShoppingBasket, ShoppingCart, Trash2, Loader2, Search,
        Scale, FileBarChart, LayoutDashboard, LayoutGrid, Package, ReceiptText,
        Users, LogOut, Settings, Plus, Minus, UserRoundCog,
        ScanLine, X, Ban, CloudOff, Clock3, Monitor
    } from "lucide-svelte";

    type Terminal = {
        id: number;
        branch_id: number;
        code: string;
        name: string;
        status: string;
    };

    type CashierShift = {
        id: number;
        branch_id: number;
        terminal_id: number;
        cashier_membership_id: number;
        status: "open" | "closed";
        business_date: string;
        opened_at: string | null;
        opening_cash: number;
    };

    // --- State ---
    let pinSwitchOpen = $state(false);
    let products = $state<any[]>([]);
    let activeCategory = $state("all");
    let searchTerm = $state("");
    let selectedProduct = $state<any>(null);
    let weightInput = $state("");
    let loadingProducts = $state(true);
    let checkoutLoading = $state(false);
    let scaleLoading = $state(false);
    let error = $state("");
    let successMessage = $state("");
    let recoveryMessage = $state("");
    let cartOpen = $state(false);
    let checkoutDialogOpen = $state(false);
    let receiptDialogOpen = $state(false);
    let voidDialogOpen = $state(false);
    let voidLoading = $state(false);
    let voidReason = $state("");
    let showBuyerFields = $state(false);
    let discountDialogOpen = $state(false);
    let discountError = $state("");
    let discountDraftType = $state("");
    let discountDraftIdNo = $state("");
    let discountDraftName = $state("");
    let discountDraftTin = $state("");
    let lastInvoice = $state<any>(null);
    let lastCompletedInvoice = $state<any>(null);
    let receiptHtml = $state("");
    let receiptLoading = $state(false);
    let receiptFrame = $state<HTMLIFrameElement | null>(null);
    let cashTendered = $state("");
    let buyerName = $state("");
    let buyerTin = $state("");
    let buyerAddress = $state("");
    let buyerBusinessStyle = $state("");
    let discountType = $state("");
    let discountIdNo = $state("");
    let discountName = $state("");
    let discountTin = $state("");
    let weightInputElement = $state<HTMLInputElement | null>(null);
    let weightInputActive = $state(false);
    let queuedSales = $state<QueuedRequest[]>([]);
    let pendingSaleNotice = $state<{ id?: number; timestamp: number; total: number; lineCount: number } | null>(null);
    let terminals = $state<Terminal[]>([]);
    let shifts = $state<CashierShift[]>([]);
    let selectedTerminalId = $state("");
    let shiftLoading = $state(true);
    let shiftError = $state("");

    // --- Derived ---
    let user = $derived($auth);
    let ownOpenShifts = $derived(
        shifts.filter((shift) =>
            shift.status === "open" &&
            shift.cashier_membership_id === user?.context.membership_id
        )
    );
    let selectedTerminal = $derived(
        terminals.find((terminal) => String(terminal.id) === selectedTerminalId) ?? null
    );
    let selectedShift = $derived(
        ownOpenShifts.find((shift) => shift.terminal_id === selectedTerminal?.id) ?? null
    );
    let checkoutReady = $derived(Boolean(selectedTerminal && selectedShift));
    let checkoutTerminalOptions = $derived(
        ownOpenShifts.filter((shift) => {
            const terminal = terminals.find((candidate) => candidate.id === shift.terminal_id);
            return terminal && (!selectedTerminal || terminal.branch_id === selectedTerminal.branch_id);
        })
    );

    let categories = $derived(() => {
        const cats: string[] = ["all"];
        if (user?.sells_meat) cats.push("beef", "pork", "chicken");
        if (user?.sells_fish) cats.push("fish");
        if (user?.sells_retail) cats.push("retail");
        if (user?.sells_veggies) cats.push("veggies");
        return cats;
    });

    let filteredProducts = $derived.by(() => {
        const query = searchTerm.trim().toLowerCase();
        return products.filter((product) => {
            const categoryMatches = activeCategory === "all" || product.category === activeCategory;
            const searchMatches = !query ||
                product.name?.toLowerCase().includes(query) ||
                product.cut_type?.toLowerCase().includes(query) ||
                product.sku?.toLowerCase().includes(query);
            return categoryMatches && searchMatches;
        });
    });

    let cartItems = $derived($cartSummary.items);
    let total = $derived($cartSummary.total);
    let itemCount = $derived($cartSummary.count);
    const discountLabels: Record<string, string> = {
        senior_citizen: "Senior Citizen · 20%",
        pwd: "PWD · 20%",
        naac: "National Athlete · 20%",
        solo_parent: "Solo Parent · 10%",
    };
    // Statutory discounts apply only to products marked eligible (the server
    // recomputes and has the final word). Older cached products lack the
    // flag; treat them as eligible, as the server's default does.
    function isDiscountEligible(productId: number) {
        const product = products.find((candidate) => candidate.id === productId);
        return product?.statutory_discount_eligible !== false;
    }
    let eligibleItems = $derived(cartItems.filter((item) => isDiscountEligible(item.product_id)));
    let eligibleTotal = $derived(eligibleItems.reduce((sum, item) => sum + item.line_total, 0));
    let ineligibleCount = $derived(cartItems.length - eligibleItems.length);
    let eligibleVatAmount = $derived.by(() => {
        if (user?.vat_status !== "vat") return 0;
        return eligibleItems.reduce((sum, item) => {
            const product = products.find((candidate) => candidate.id === item.product_id);
            if (product?.tax_classification !== "standard") return sum;
            return sum + (item.line_total - item.line_total / 1.12);
        }, 0);
    });
    function estimateDeduction(type: string) {
        if (type === "senior_citizen" || type === "pwd") {
            return Math.max(0, eligibleTotal - eligibleVatAmount) * 0.20 + eligibleVatAmount;
        }
        if (type === "naac") return eligibleTotal * 0.20;
        if (type === "solo_parent") return eligibleTotal * 0.10;
        return 0;
    }
    let estimatedTotalDeduction = $derived(
        discountType ? Number(estimateDeduction(discountType).toFixed(2)) : 0
    );
    let payableTotal = $derived(Math.max(0, total - estimatedTotalDeduction));
    let changeAmount = $derived(Math.max(0, (Number(cashTendered) || 0) - payableTotal));
    let quickCashAmounts = $derived.by(() => {
        const due = Math.ceil(payableTotal);
        const candidates = [due, 50, 100, 200, 500, 1000].filter((amount) => amount >= due);
        return [...new Set(candidates)].slice(0, 4);
    });
    let savedCopyAt = $state<Record<string, number | null>>({});
    let oldestSavedCopy = $derived(
        Object.values(savedCopyAt).reduce<number | null>(
            (oldest, at) => at !== null && (oldest === null || at < oldest) ? at : oldest,
            null
        )
    );
    let queuedSaleCount = $derived(queuedSales.length);
    let managerReviewSaleCount = $derived(
        queuedSales.filter((queued) => queued.status === "needs_manager_review").length
    );
    let transientRetrySaleCount = $derived(
        queuedSales.filter((queued) => queued.status === "transient_retry").length
    );
    let firstManagerReviewSale = $derived(
        queuedSales.find((queued) => queued.status === "needs_manager_review") ?? null
    );
    let firstTransientRetrySale = $derived(
        queuedSales.find((queued) => queued.status === "transient_retry") ?? null
    );
    let pendingNoticeRequest = $derived(
        pendingSaleNotice?.id
            ? queuedSales.find((queued) => queued.id === pendingSaleNotice?.id) ?? null
            : null
    );
    let queueStatusLabel = $derived.by(() => {
        if (managerReviewSaleCount > 0) {
            return `${managerReviewSaleCount} sale${managerReviewSaleCount === 1 ? "" : "s"} need manager review`;
        }
        if (transientRetrySaleCount > 0) {
            return `${transientRetrySaleCount} sale${transientRetrySaleCount === 1 ? "" : "s"} waiting to retry`;
        }
        return `${queuedSaleCount} sale${queuedSaleCount === 1 ? "" : "s"} pending sync`;
    });

    let computedPrice = $derived(() => {
        if (!selectedProduct || !weightInput) return 0;
        const w = parseFloat(weightInput);
        if (isNaN(w) || w <= 0) return 0;
        return Number((selectedProduct.price * w).toFixed(2));
    });

    $effect(() => {
        if (cartItems.length === 0 && discountType) {
            removeDiscount();
        }
    });

    // --- Load ---
    onMount(() => {
        const token = localStorage.getItem("access_token");
        if (!token) { goto("/login"); return; }
        const refresh = () => loadPosContext(false);
        const unsubscribeQueue = subscribeQueuedRequests((requests) => {
            const previousNotice = pendingSaleNotice;
            queuedSales = requests;
            if (previousNotice?.id && !requests.some((request) => request.id === previousNotice.id)) {
                pendingSaleNotice = null;
            }
        });
        const unsubscribeOutcomes = subscribeQueueSyncOutcomes((outcome) => {
            if (outcome.invoice) {
                lastCompletedInvoice = outcome.invoice;
                void loadProducts(false);
                void loadShiftContext(false);
            }
            if (outcome.type === "confirmed") {
                successMessage = outcome.message;
                setTimeout(() => successMessage = "", 6000);
            } else if (outcome.type === "idempotent_recovered" || outcome.type === "handed_to_manager") {
                recoveryMessage = outcome.message;
                setTimeout(() => recoveryMessage = "", 10000);
            }
        });
        const reconnect = () => void loadPosContext(false);
        window.addEventListener("focus", refresh);
        window.addEventListener("online", reconnect);
        void loadPosContext();
        return () => {
            unsubscribeQueue();
            unsubscribeOutcomes();
            window.removeEventListener("focus", refresh);
            window.removeEventListener("online", reconnect);
        };
    });

    // --- Actions ---
    function terminalStorageKey() {
        return user?.context.membership_id
            ? `upscale-active-terminal:${user.context.membership_id}`
            : "upscale-active-terminal";
    }

    // Fetch from the server and keep a copy on this device; when the server
    // can't be reached, use that copy and remember how old it is.
    async function withSavedCopy<T>(kind: string, fetchFresh: () => Promise<T>): Promise<T> {
        const context = currentSessionContext();
        try {
            const fresh = await fetchFresh();
            if (context) void saveSnapshot(context, kind, fresh);
            savedCopyAt = { ...savedCopyAt, [kind]: null };
            return fresh;
        } catch (e) {
            if (!isNetworkFailure(e) || !context) throw e;
            const saved = await readSnapshot<T>(context, kind);
            if (!saved) throw new Error("You're offline and this device has no saved copy yet. Connect once to load it.");
            savedCopyAt = { ...savedCopyAt, [kind]: saved.savedAt };
            return saved.data;
        }
    }

    async function loadPosContext(showLoading = true) {
        await loadShiftContext(showLoading);
        await loadProducts(showLoading);
    }

    async function loadShiftContext(showLoading = true) {
        if (showLoading) shiftLoading = true;
        shiftError = "";
        try {
            const { terminalRows, shiftRows } = await withSavedCopy("pos-context", async () => {
                const [terminalRows, shiftRows] = await Promise.all([
                    apiJson<Terminal[]>("/terminals/?status=active"),
                    apiJson<CashierShift[]>("/cashier-shifts/?status=open"),
                ]);
                return { terminalRows, shiftRows };
            });
            terminals = terminalRows;
            shifts = shiftRows;
            const membershipId = user?.context.membership_id;
            const actingShifts = shiftRows.filter((shift) =>
                shift.status === "open" && shift.cashier_membership_id === membershipId
            );
            const savedTerminalId = sessionStorage.getItem(terminalStorageKey());
            const validSelection = actingShifts.some((shift) =>
                String(shift.terminal_id) === selectedTerminalId
            )
                ? selectedTerminalId
                : actingShifts.some((shift) => String(shift.terminal_id) === savedTerminalId)
                    ? savedTerminalId ?? ""
                    : actingShifts[0]
                        ? String(actingShifts[0].terminal_id)
                        : "";
            selectedTerminalId = validSelection;
            if (validSelection) sessionStorage.setItem(terminalStorageKey(), validSelection);
        } catch (e: any) {
            terminals = [];
            shifts = [];
            selectedTerminalId = "";
            shiftError = e.message || "Could not load terminal and shift status";
        } finally {
            shiftLoading = false;
        }
    }

    async function loadProducts(showLoading = true) {
        if (showLoading) loadingProducts = true;
        try {
            const branchId = selectedTerminal?.branch_id ?? user?.context.branch_id;
            if (!branchId) {
                products = [];
                cart.syncStock(products);
                return;
            }
            const productRows = await withSavedCopy(`products:${branchId}`, () =>
                apiJson<any[]>(`/products/?branch_id=${branchId}`)
            );
            products = await resolveProductImageUrls(productRows);
            cart.syncStock(products);
        } catch (e: any) {
            error = e.message || "Failed to load products";
        } finally {
            loadingProducts = false;
        }
    }

    async function selectTerminal(value: string) {
        if (!value || value === selectedTerminalId) return;
        const nextTerminal = terminals.find((terminal) => String(terminal.id) === value);
        if (!nextTerminal) return;
        if (cartItems.length > 0 && selectedTerminal?.branch_id !== nextTerminal.branch_id) {
            error = "Clear the cart before switching to a terminal in another branch";
            setTimeout(() => error = "", 4000);
            return;
        }
        const branchChanged = selectedTerminal?.branch_id !== nextTerminal.branch_id;
        selectedTerminalId = value;
        sessionStorage.setItem(terminalStorageKey(), value);
        if (branchChanged) await loadProducts();
    }

    function cartQuantity(productId: number) {
        return cartItems.find((item) => item.product_id === productId)?.quantity ?? 0;
    }

    function availableStock(product: any) {
        return Math.max(0, Number(product.stock_quantity) - cartQuantity(product.id));
    }

    async function selectProduct(product: any) {
        if (product.pricing_type === "fixed") {
            const result = cart.addItem(product, 1);
            if (!result.added) {
                error = `Only ${result.available} ${product.unit} of ${product.name} available`;
                setTimeout(() => error = "", 3000);
                return;
            }
        } else {
            if (Number(product.stock_quantity) <= 0) {
                error = `${product.name} is out of stock`;
                return;
            }
            selectedProduct = product;
            weightInput = String(cartQuantity(product.id) || "");
            await tick();
            weightInputElement?.focus();
        }
    }

    function adjustWeight(delta: number) {
        const current = parseFloat(weightInput) || 0;
        const available = Number(selectedProduct?.stock_quantity ?? 0);
        weightInput = String(Math.min(available, Math.max(0, current + delta)));
        weightInputElement?.focus();
    }

    function clearSelected() {
        weightInputActive = false;
        selectedProduct = null;
        weightInput = "";
    }

    async function readScale() {
        scaleLoading = true;
        try {
            const res = await apiFetch("/scale/read");
            const data = await res.json();
            if (!res.ok) {
                error = data.error || "Could not read scale";
                setTimeout(() => error = "", 3000);
            } else if (data.weight_kg !== undefined && Number(data.weight_kg) >= 0) {
                const weight = Math.min(Number(data.weight_kg), Number(selectedProduct?.stock_quantity ?? 0));
                weightInput = weight.toFixed(3);
            } else {
                error = "Could not read scale";
                setTimeout(() => error = "", 3000);
            }
        } catch {
            error = "Scale not connected";
            setTimeout(() => error = "", 3000);
        } finally {
            scaleLoading = false;
        }
    }

    function addToCart() {
        if (!selectedProduct) return;
        const qty = parseFloat(weightInput);
        if (!qty || qty <= 0) return;
        const result = cart.addItem(selectedProduct, qty);
        if (!result.added) {
            error = `Only ${result.available} ${selectedProduct.unit} of ${selectedProduct.name} available`;
            return;
        }
        clearSelected();
        successMessage = "Added to cart";
        setTimeout(() => successMessage = "", 2000);
    }

    function beginCheckout() {
        if (cartItems.length === 0) return;
        if (!checkoutReady) {
            error = "Open a cashier shift and select its terminal before charging a sale";
            setTimeout(() => error = "", 5000);
            return;
        }
        cashTendered = payableTotal.toFixed(2);
        showBuyerFields = false;
        checkoutDialogOpen = true;
    }

    function setRetailQuantity(item: any, value: string) {
        const quantity = Math.floor(Number(value));
        if (!Number.isFinite(quantity) || quantity < 1) {
            error = "Quantity must be at least 1";
            setTimeout(() => error = "", 3000);
            return false;
        }
        if (quantity > Number(item.stock_quantity)) {
            error = `Only ${item.stock_quantity} ${item.unit} of ${item.name} available`;
            setTimeout(() => error = "", 3000);
            return false;
        }
        cart.setQuantity(item.product_id, quantity);
        return true;
    }

    function openDiscountDialog() {
        discountDraftType = discountType;
        discountDraftIdNo = discountIdNo;
        discountDraftName = discountName;
        discountDraftTin = discountTin;
        discountError = "";
        discountDialogOpen = true;
    }

    function applyDiscount() {
        if (!discountDraftType) {
            discountError = "Select a discount type";
            return;
        }
        if (!discountDraftIdNo.trim()) {
            discountError = "ID number is required";
            return;
        }
        if (!discountDraftName.trim()) {
            discountError = "Name of the cardholder is required";
            return;
        }
        const beneficiaryTinError = tinError(discountDraftTin, "Cardholder TIN", true);
        if (beneficiaryTinError) {
            discountError = beneficiaryTinError;
            return;
        }
        discountType = discountDraftType;
        discountIdNo = discountDraftIdNo.trim();
        discountName = discountDraftName.trim();
        discountTin = discountDraftTin.trim();
        discountDialogOpen = false;
    }

    function removeDiscount() {
        discountType = "";
        discountIdNo = "";
        discountName = "";
        discountTin = "";
        discountDraftType = "";
        discountDraftIdNo = "";
        discountDraftName = "";
        discountDraftTin = "";
        discountError = "";
    }

    function resetOptionalCheckoutFields() {
        buyerName = "";
        buyerTin = "";
        buyerAddress = "";
        buyerBusinessStyle = "";
        removeDiscount();
        showBuyerFields = false;
    }

    async function checkout() {
        if (cartItems.length === 0) return;
        const checkoutTerminal = selectedTerminal;
        const checkoutShift = selectedShift;
        if (!checkoutTerminal || !checkoutShift) {
            checkoutDialogOpen = false;
            error = "This terminal no longer has an open shift. Reopen a shift before charging.";
            await loadShiftContext(false);
            return;
        }
        const tendered = Number(cashTendered);
        if (!Number.isFinite(tendered) || tendered < payableTotal) {
            error = "Cash received must cover the total amount due";
            return;
        }
        const buyerTinError = tinError(buyerTin, "Buyer TIN", true);
        if (buyerTinError) {
            error = buyerTinError;
            return;
        }
        checkoutLoading = true;
        error = "";
        const queuedSaleTotal = payableTotal;
        const queuedSaleLineCount = cartItems.length;
        try {
            const identity = createCheckoutIdentity();
            const invoice = await apiJson<any>("/invoices/", {
                method: "POST",
                body: JSON.stringify({
                    branch_id: checkoutTerminal.branch_id,
                    terminal_id: checkoutTerminal.id,
                    cashier_shift_id: checkoutShift.id,
                    ...identity,
                    items: cartItems.map((i) => ({
                        product_id: i.product_id,
                        quantity: i.quantity,
                    })),
                    invoice_type: "cash",
                    payment_mode: "cash",
                    cash_tendered: tendered,
                    buyer_name: buyerName.trim() || null,
                    buyer_tin: buyerTin.trim() || null,
                    buyer_address: buyerAddress.trim() || null,
                    buyer_business_style: buyerBusinessStyle.trim() || null,
                    discount_type: discountType || null,
                    discount_id_no: discountIdNo.trim() || null,
                    discount_beneficiary_name: discountName.trim() || null,
                    discount_beneficiary_tin: discountTin.trim() || null,
                }),
            });
            lastInvoice = invoice;
            lastCompletedInvoice = invoice;
            cart.clear();
            cartOpen = false;
            checkoutDialogOpen = false;
            receiptDialogOpen = true;
            resetOptionalCheckoutFields();
            await loadReceiptPreview(invoice.id);
            await loadProducts(false);
            if (invoice.idempotent_replay || invoice.submission_status === "already_confirmed") {
                recoveryMessage = `Previously confirmed sale recovered as invoice ${invoice.display_invoice_number ?? invoice.invoice_number}; no duplicate was created.`;
                setTimeout(() => recoveryMessage = "", 8000);
            } else {
                successMessage = `Invoice #${invoice.invoice_number} — ₱${Number(invoice.total_amount).toFixed(2)}`;
                setTimeout(() => successMessage = "", 5000);
            }
        } catch (e: any) {
            if (e instanceof OfflineInvoiceQueuedError) {
                pendingSaleNotice = {
                    id: e.queuedRequest.id,
                    timestamp: e.queuedRequest.timestamp,
                    total: queuedSaleTotal,
                    lineCount: queuedSaleLineCount,
                };
                lastInvoice = null;
                receiptHtml = "";
                receiptDialogOpen = false;
                cart.clear();
                cartOpen = false;
                checkoutDialogOpen = false;
                resetOptionalCheckoutFields();
                error = "";
            } else {
                error = e.message;
                if (String(e.message || "").toLowerCase().includes("shift")) {
                    checkoutDialogOpen = false;
                    await loadShiftContext(false);
                }
            }
        } finally {
            checkoutLoading = false;
        }
    }

    async function printLastReceipt() {
        if (!lastInvoice) return;
        try {
            if (!receiptHtml) await loadReceiptPreview(lastInvoice.id);
            const previewWindow = receiptFrame?.contentWindow;
            if (!previewWindow) throw new Error("Receipt preview is not ready");
            previewWindow.focus();
            previewWindow.print();
        } catch (e: any) {
            error = e.message || "Could not print receipt";
        }
    }

    async function loadReceiptPreview(invoiceId: number) {
        receiptLoading = true;
        try {
            const response = await apiFetch(`/invoices/${invoiceId}/print`);
            const html = await response.text();
            if (!response.ok) throw new Error("Could not load receipt preview");
            receiptHtml = html.replace(
                /<button onclick="window\.print\(\)">Print<\/button>/,
                ""
            );
        } catch (e: any) {
            receiptHtml = "";
            error = e.message || "Could not load receipt preview";
            setTimeout(() => error = "", 4000);
        } finally {
            receiptLoading = false;
        }
    }

    function nextTransaction() {
        receiptDialogOpen = false;
        lastInvoice = null;
        receiptHtml = "";
        weightInputActive = false;
        selectedProduct = null;
        weightInput = "";
    }

    function selectVoidReason(reason: string) {
        voidReason = reason;
    }

    function openVoidLastTransaction() {
        if (!lastCompletedInvoice) {
            error = "No completed transaction to void yet";
            setTimeout(() => error = "", 3000);
            return;
        }
        if (lastCompletedInvoice.status === "voided") {
            error = "Last transaction is already voided";
            setTimeout(() => error = "", 3000);
            return;
        }
        voidReason = "";
        voidDialogOpen = true;
    }

    async function voidLastTransaction() {
        if (!lastCompletedInvoice || !voidReason.trim()) return;
        voidLoading = true;
        error = "";
        try {
            const response = await apiJson<any>(`/invoices/${lastCompletedInvoice.id}/void`, {
                method: "POST",
                body: JSON.stringify({ reason: voidReason.trim() }),
            });
            lastCompletedInvoice = response.invoice;
            if (lastInvoice?.id === response.invoice.id) {
                lastInvoice = response.invoice;
            }
            voidDialogOpen = false;
            await loadProducts(false);
            successMessage = `Voided invoice #${response.invoice.display_invoice_number ?? response.invoice.invoice_number}`;
            setTimeout(() => successMessage = "", 5000);
        } catch (e: any) {
            error = e.message || "Could not void last transaction";
        } finally {
            voidLoading = false;
        }
    }

    async function logout() {
        await revokeCurrentSession();
        auth.logout();
        goto("/login");
    }

    const categoryLabels: Record<string, string> = {
        all: "All", beef: "Beef", pork: "Pork",
        chicken: "Chicken", fish: "Fish", retail: "Retail", veggies: "Veggies"
    };

    const quickVoidReasons = ["Wrong item", "Wrong quantity", "Customer cancelled"];

    const categoryEmoji: Record<string, string> = {
        beef: "🥩", pork: "🥓", chicken: "🍗", fish: "🐟", retail: "📦", veggies: "🥕"
    };

    function getProductImage(product: any): string | null {
        if (!product.image_url) return null;
        if (product.image_url.startsWith("http")) return product.image_url;
        if (product.image_url.startsWith("/")) {
            return `${API_BASE.replace("/api", "")}${product.image_url}`;
        }
        return null;
    }
</script>

<div class="flex flex-col h-screen bg-[hsl(var(--background))]">

    <!-- Header -->
    <header class="bg-card border-b border-border px-2 sm:px-4 min-h-14 flex items-center justify-between gap-2 shrink-0 shadow-sm">
        <div class="flex min-w-0 items-center gap-2">
            <ShoppingBasket class="size-4 text-primary" />
            <span class="max-w-28 truncate text-sm font-semibold tracking-tight sm:max-w-48">
                {user?.business_name ?? "UpScale POS"}
            </span>
        </div>
        <nav class="flex min-w-0 items-center overflow-x-auto scrollbar-none" aria-label="Main navigation">
            {#if oldestSavedCopy !== null}
                <div
                    class="mr-2 flex shrink-0 items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-xs text-amber-700"
                    role="status"
                    title="Products, prices and your shift come from this device's saved copy. The server checks each sale when it syncs."
                >
                    <CloudOff class="size-3.5" />
                    <span>Offline · saved {new Date(oldestSavedCopy).toLocaleString("en-PH", { timeZone: "Asia/Manila", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</span>
                </div>
            {/if}
            {#if queuedSaleCount > 0}
                <div
                    class="mr-2 flex items-center gap-1 rounded-full border px-2 py-1 text-xs {managerReviewSaleCount > 0 ? 'border-red-500/30 bg-red-500/10 text-red-700' : 'border-amber-500/30 bg-amber-500/10 text-amber-700'}"
                    role="status"
                    aria-label={queueStatusLabel}
                >
                    <CloudOff class="size-3.5" />
                    <span>{queueStatusLabel}</span>
                </div>
            {/if}
            <NotificationBell />
            {#if canOpen($auth, "/shifts")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Cashier shifts" onclick={() => goto("/shifts")}>
                <Clock3 class="size-4" />
            </Button>
            {/if}
            {#if canOpen($auth, "/dashboard")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Dashboard" onclick={() => goto("/dashboard")}>
                <LayoutDashboard class="size-4" />
            </Button>
            {/if}
            {#if canOpen($auth, "/inventory")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Inventory" onclick={() => goto("/inventory")}>
                <Package class="size-4" />
            </Button>
            {/if}
            {#if canOpen($auth, "/invoices")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Sales history" onclick={() => goto("/invoices")}>
                <ReceiptText class="size-4" />
            </Button>
            {/if}
            {#if canOpen($auth, "/reports")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="BIR reports" onclick={() => goto("/reports")}>
                <FileBarChart class="size-4" />
            </Button>
            {/if}
            {#if canOpen($auth, "/suppliers")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Suppliers" onclick={() => goto("/suppliers")}>
                <Users class="size-4" />
            </Button>
            {/if}
            {#if canOpen($auth, "/settings")}
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Settings" onclick={() => goto("/settings")}>
                <Settings class="size-4" />
            </Button>
            {/if}
            <div class="w-px h-4 bg-border mx-1"></div>
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Switch cashier" title="Switch cashier" onclick={() => (pinSwitchOpen = true)}>
                <UserRoundCog class="size-4" />
            </Button>
            <Button variant="ghost" size="icon" class="size-11 hover:bg-primary! hover:text-primary-foreground!" aria-label="Log out" onclick={logout}>
                <LogOut class="size-4" />
            </Button>
        </nav>
    </header>

    <!-- Alerts -->
    {#if error}
        <div class="bg-destructive/10 text-destructive text-xs px-4 py-1.5 text-center shrink-0" role="alert">
            {error}
        </div>
    {/if}
    {#if successMessage}
        <div class="bg-green-600/10 text-green-700 text-xs px-4 py-1.5 text-center shrink-0" role="status">
            {successMessage}
        </div>
    {/if}
    {#if recoveryMessage}
        <div class="bg-blue-600/10 text-blue-800 text-xs px-4 py-1.5 text-center shrink-0" role="status">
            {recoveryMessage}
        </div>
    {/if}
    {#if managerReviewSaleCount > 0}
        <div class="bg-red-600/10 text-red-800 text-xs px-4 py-2 text-center shrink-0" role="alert">
            <span class="font-semibold">Manager review required.</span>
            {managerReviewSaleCount} queued sale{managerReviewSaleCount === 1 ? " remains" : "s remain"} unconfirmed.
            {firstManagerReviewSale?.lastError ?? "Automatic synchronization was rejected."}
            No invoice should be issued or assumed for {managerReviewSaleCount === 1 ? "this sale" : "these sales"}.
        </div>
    {:else if transientRetrySaleCount > 0}
        <div class="bg-amber-500/10 text-amber-800 text-xs px-4 py-2 text-center shrink-0" role="status">
            <span class="font-semibold">Sync retry pending.</span>
            {firstTransientRetrySale?.lastError ?? "The server is temporarily unavailable."}
            The sale remains unconfirmed and will retry; it has no invoice number yet.
        </div>
    {/if}
    {#if pendingSaleNotice && pendingNoticeRequest?.status === "pending_sync"}
        <div class="bg-amber-500/10 text-amber-800 text-xs px-4 py-2 text-center shrink-0" role="status">
            <span class="font-semibold">Sale pending sync.</span>
            ₱{pendingSaleNotice.total.toFixed(2)} across {pendingSaleNotice.lineCount}
            item line{pendingSaleNotice.lineCount === 1 ? "" : "s"} was saved locally at
            {new Date(pendingSaleNotice.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.
            No invoice number or receipt exists until the server confirms it.
        </div>
    {/if}
    <div class="flex shrink-0 flex-col gap-2 border-b bg-card px-3 py-2 sm:flex-row sm:items-center" aria-live="polite">
        <div class="flex min-w-0 flex-1 items-center gap-2">
            <Monitor class="size-4 shrink-0 {checkoutReady ? 'text-green-700' : 'text-amber-700'}" />
            {#if shiftLoading}
                <span class="text-xs text-muted-foreground">Checking terminal and shift…</span>
            {:else if checkoutReady}
                <span class="truncate text-xs">
                    <span class="font-semibold text-green-700">Shift open</span>
                    · {selectedTerminal?.name} ({selectedTerminal?.code}) · Business date {selectedShift?.business_date}
                </span>
            {:else}
                <span class="text-xs font-medium text-amber-800">No open shift. Sales are locked until a shift is opened.</span>
            {/if}
        </div>
        {#if ownOpenShifts.length > 0}
            <div class="flex items-center gap-2">
                <span class="text-xs text-muted-foreground">Terminal</span>
                <Select.Root type="single" value={selectedTerminalId} onValueChange={selectTerminal}>
                    <Select.Trigger class="h-9 min-w-44" aria-label="Active checkout terminal">
                        <span data-slot="select-value">{selectedTerminal?.name ?? "Select terminal"}</span>
                    </Select.Trigger>
                    <Select.Content>
                        {#each ownOpenShifts as shift}
                            {@const terminal = terminals.find((candidate) => candidate.id === shift.terminal_id)}
                            {#if terminal}
                                <Select.Item value={String(terminal.id)}>{terminal.name} ({terminal.code}) · Branch {terminal.branch_id}</Select.Item>
                            {/if}
                        {/each}
                    </Select.Content>
                </Select.Root>
            </div>
        {/if}
        <Button variant="outline" size="sm" class="h-9" onclick={() => goto("/shifts")}>
            {checkoutReady ? "Manage shift" : "Open shift"}
        </Button>
    </div>
    {#if shiftError}
        <div class="shrink-0 bg-destructive/10 px-4 py-1.5 text-center text-xs text-destructive" role="alert">{shiftError}</div>
    {/if}

    <!-- Main -->
    <div class="flex flex-1 overflow-hidden">

        <!-- LEFT: Product area -->
        <div class="flex flex-col flex-1 overflow-hidden">

            <!-- Category tabs -->
            <div class="bg-card border-b border-border px-2 sm:px-3 shrink-0">
                <div class="flex gap-2 overflow-x-auto py-2 scrollbar-none snap-x" role="tablist" aria-label="Product categories">
                    {#each categories() as cat}
                        <button
                            role="tab"
                            aria-selected={activeCategory === cat}
                            onclick={() => activeCategory = cat}
                            class="min-h-11 snap-start px-4 py-2 rounded-lg text-sm font-medium whitespace-nowrap transition-colors
                                focus:outline-none focus-visible:ring-2 focus-visible:ring-ring shrink-0 touch-manipulation
                                {activeCategory === cat
                                    ? 'bg-primary text-primary-foreground'
                                    : 'text-muted-foreground hover:text-foreground hover:bg-accent'}"
                        >
                            {categoryLabels[cat] ?? cat}
                        </button>
                    {/each}
                </div>
            </div>

            <div class="bg-card border-b border-border px-2 py-2 sm:px-3 shrink-0">
                <div class="relative w-full sm:max-w-md">
                    <Search class="absolute left-3 top-1/2 -translate-y-1/2 size-4 text-muted-foreground" />
                    <Input
                        class="h-11 pl-9"
                        placeholder="Search products, cuts, or SKU"
                        bind:value={searchTerm}
                        aria-label="Search products"
                    />
                </div>
            </div>

            <!-- Product grid -->
            <div class="flex-1 overflow-y-auto p-2 sm:p-3 {selectedProduct ? 'pb-52 lg:pb-24' : 'pb-28 lg:pb-3'}">
                {#if loadingProducts}
                    <div class="flex items-center justify-center h-full">
                        <Loader2 class="size-5 animate-spin text-muted-foreground" />
                    </div>
                {:else if filteredProducts.length === 0}
                    <div class="flex flex-col items-center justify-center h-full gap-2 text-muted-foreground">
                        <LayoutGrid class="size-7" />
                        <p class="text-sm">No products</p>
                        <Button variant="outline" size="sm" onclick={() => goto("/inventory")}>
                            Add products
                        </Button>
                    </div>
                {:else}
                    <ul class="grid grid-cols-2 gap-2 sm:grid-cols-3 sm:gap-3 md:grid-cols-4 xl:grid-cols-5"
                        aria-label="Products">
                        {#each filteredProducts as product (product.id)}
                            <li>
                                <button
                                    onclick={() => selectProduct(product)}
                                    aria-label="{product.name}, ₱{product.price} per {product.unit}"
                                    aria-pressed={selectedProduct?.id === product.id}
                                    disabled={availableStock(product) <= 0}
                                    class="w-full min-h-40 rounded-xl border-2 overflow-hidden text-left transition-all
                                        focus:outline-none focus-visible:ring-2 focus-visible:ring-ring relative
                                        disabled:opacity-50 disabled:cursor-not-allowed
                                        touch-manipulation active:scale-[0.98]
                                        {selectedProduct?.id === product.id
                                            ? 'border-primary shadow-md'
                                            : 'border-border bg-card hover:border-primary/50 hover:shadow-sm'}"
                                >
                                    <!-- Image or emoji background -->
                                    {#if getProductImage(product)}
                                        <img
                                            src={getProductImage(product)}
                                            alt={product.name}
                                            class="absolute inset-0 w-full h-full object-cover opacity-35"
                                        />
                                    {/if}

                                    <div class="relative flex flex-col h-full p-2.5 justify-between">
                                        <div class="text-2xl leading-none">
                                            {product.image_url && !product.image_url.startsWith("/") && !product.image_url.startsWith("http")
                                                ? product.image_url
                                                : categoryEmoji[product.category] ?? "📦"}
                                        </div>

                                        <div>
                                            <p class="font-semibold text-xs leading-tight line-clamp-2">
                                                {product.name}
                                            </p>
                                            {#if product.cut_type}
                                                <p class="text-muted-foreground text-[10px] leading-tight">{product.cut_type}</p>
                                            {/if}
                                            <p class="text-primary font-bold text-sm mt-0.5">
                                                ₱{Number(product.price).toFixed(2)}
                                                <span class="text-muted-foreground font-normal text-[10px]">/{product.unit}</span>
                                            </p>
                                            <p class="text-muted-foreground text-[10px] mt-0.5">
                                                Available: {availableStock(product).toFixed(product.unit === "kg" ? 3 : 0)} {product.unit}
                                            </p>
                                        </div>

                                        {#if cartQuantity(product.id) > 0}
                                            <span class="absolute top-1.5 left-1.5 bg-primary text-primary-foreground text-[10px] font-bold px-1.5 py-0.5 rounded-full">
                                                {cartQuantity(product.id)} in cart
                                            </span>
                                        {/if}
                                        {#if availableStock(product) <= 0}
                                            <div class="absolute top-1.5 right-1.5">
                                                <span class="rounded bg-destructive px-1.5 py-0.5 text-[9px] font-bold text-destructive-foreground">
                                                    OUT OF STOCK
                                                </span>
                                            </div>
                                        {:else if availableStock(product) <= Number(product.low_stock_threshold) && Number(product.low_stock_threshold) > 0}
                                            <div class="absolute top-1.5 right-1.5">
                                                <span class="bg-destructive text-destructive-foreground text-[9px] font-bold px-1 py-0.5 rounded">
                                                    LOW
                                                </span>
                                            </div>
                                        {/if}
                                    </div>
                                </button>
                            </li>
                        {/each}
                    </ul>
                {/if}
            </div>

            <!-- Weight input panel (shows when per-kg product selected) -->
            {#if selectedProduct}
                {#if weightInputActive}
                    <button
                        type="button"
                        class="fixed inset-0 z-40 cursor-default bg-black/10 backdrop-blur-[1px]"
                        aria-label="Return weight input to bottom"
                        onclick={() => {
                            weightInputActive = false;
                            weightInputElement?.blur();
                        }}
                    ></button>
                {/if}
                <div
                    class="fixed left-0 right-0 z-[60] border-t border-border bg-card p-3
                        transition-[bottom,box-shadow,border-radius] duration-300 ease-out
                        lg:right-80
                        {weightInputActive
                            ? 'bottom-[max(6rem,calc(50dvh-7rem))] rounded-t-2xl shadow-2xl'
                            : 'bottom-[5.25rem] shadow-[0_-2px_8px_rgba(0,0,0,0.06)] lg:bottom-0'}"
                    aria-live="polite">
                    <div class="mx-auto flex max-w-2xl flex-wrap items-center gap-2 sm:gap-3">

                        <!-- Product info -->
			<div class="w-28 min-w-0 shrink-0 sm:w-36">
				<p class="w-full truncate text-sm leading-tight font-semibold">
					{selectedProduct.name}
				</p>
				<p class="text-muted-foreground text-xs">₱{selectedProduct.price}/kg</p>
			</div>

			<!-- Weight input -->
			<div
				class="flex w-full min-w-0 items-center gap-2 sm:w-auto sm:min-w-72 sm:flex-1"
			>
				<div class="relative min-w-32 flex-1">
                                <input
                                    bind:this={weightInputElement}
                                    type="number"
                                    min="0"
                                    max={selectedProduct.stock_quantity}
                                    step="0.001"
                                    placeholder="0.000 kg"
                                    bind:value={weightInput}
                                    onfocus={() => weightInputActive = true}
                                    onblur={() => weightInputActive = false}
                                    aria-label="Weight in kilograms"
                                    class="h-11 w-full rounded-lg border border-input bg-background px-3 py-2 text-base
                                        font-mono focus:outline-none focus:ring-2 focus:ring-ring pr-16"
                                />
                                <span class="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground text-xs">
                                    kg
                                </span>
                            </div>

                            <Button
                                variant="outline"
                                size="icon"
                                class="size-11"
                                onclick={() => adjustWeight(-1)}
                                disabled={!weightInput || parseFloat(weightInput) <= 0}
                                aria-label="Decrease quantity by one kilogram"
                            >
                                <Minus class="size-4" />
                            </Button>
                            <Button
                                variant="outline"
                                size="icon"
                                class="size-11"
                                onclick={() => adjustWeight(1)}
                                disabled={(parseFloat(weightInput) || 0) >= Number(selectedProduct.stock_quantity)}
                                aria-label="Increase quantity by one kilogram"
                            >
                                <Plus class="size-4" />
                            </Button>

                            <!-- Read scale button -->
                            <Button
                                variant="outline"
                                size="sm"
                                onclick={readScale}
                                disabled={scaleLoading}
                                aria-label="Read weight from scale"
                                class="h-11 shrink-0 gap-1.5 px-3"
                            >
                                {#if scaleLoading}
                                    <Loader2 class="size-3.5 animate-spin" />
                                {:else}
                                    <ScanLine class="size-3.5" />
                                {/if}
                                <span class="hidden sm:inline">Read Scale</span>
                            </Button>
                        </div>

                        <div class="ml-auto flex shrink-0 items-center gap-2 sm:gap-3">
                            <!-- Price preview -->
                            <div class="min-w-20 shrink-0 text-right">
                                <p class="text-xs text-muted-foreground">Total</p>
                                <p class="text-base font-bold text-primary">
                                    ₱{computedPrice().toFixed(2)}
                                </p>
                            </div>

                            <!-- Add to cart -->
                            <Button
                                onpointerdown={(event) => event.preventDefault()}
                                onclick={addToCart}
                                disabled={!weightInput || parseFloat(weightInput) <= 0 || parseFloat(weightInput) > Number(selectedProduct.stock_quantity)}
                                class="h-11 shrink-0 px-4"
                                aria-label="Add {selectedProduct.name} to cart"
                            >
                                <Plus class="mr-1 size-4" />
                                Add
                            </Button>

                            <!-- Dismiss -->
                            <button
                                onclick={clearSelected}
                                aria-label="Cancel selection"
                                class="flex size-11 items-center justify-center rounded text-muted-foreground transition-colors
                                    hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                            >
                                <X class="size-4" />
                            </button>
                        </div>
                    </div>
                </div>
            {/if}
        </div>

        <!-- RIGHT: Cart (desktop) -->
        <aside class="hidden lg:flex flex-col w-80 bg-card border-l border-border" aria-label="Shopping cart">
            <div class="px-4 py-3 border-b border-border flex items-center justify-between">
                <h2 class="font-semibold text-sm flex items-center gap-1.5">
                    <ShoppingCart class="size-4" />
                    <Button
                        variant="ghost"
                        size="icon"
                        class="size-9 hover:bg-destructive! hover:text-destructive-foreground!"
                        aria-label="Void last transaction"
                        title="Void last transaction"
                        onclick={openVoidLastTransaction}
                        disabled={!lastCompletedInvoice || lastCompletedInvoice.status === "voided"}
                    >
                        <Ban class="size-4" />
                    </Button>
                    Cart
                    {#if cartItems.length > 0}
                        <span class="bg-primary text-primary-foreground text-[10px] font-bold
                            rounded-full size-4 flex items-center justify-center">
                            {itemCount}
                        </span>
                    {/if}
                </h2>
                {#if cartItems.length > 0}
                    <button
                        onclick={() => cart.clear()}
                        aria-label="Clear cart"
                        class="min-h-11 rounded px-2 text-xs text-muted-foreground hover:text-destructive transition-colors
                            focus:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                        Clear
                    </button>
                {/if}
            </div>

            <!-- Cart items -->
            <div class="flex-1 overflow-y-auto">
                {#if cartItems.length === 0}
                    <div class="flex flex-col items-center justify-center h-full gap-2 text-muted-foreground py-8">
                        <ShoppingCart class="size-8 opacity-30" />
                        <p class="text-xs">Cart is empty</p>
                    </div>
                {:else}
                    <ul class="divide-y divide-border" aria-label="Cart items">
                        {#each cartItems as item (item.product_id)}
                            <li class="flex flex-wrap items-start gap-3 px-4 py-3">
                                <div class="text-base shrink-0">
                                    {categoryEmoji[item.category] ?? "📦"}
                                </div>
                                <div class="flex-1 min-w-0">
                                    <p class="font-medium text-xs leading-tight truncate">{item.name}</p>
                                    <p class="text-muted-foreground text-[11px] mt-0.5">
                                        {item.quantity}{item.unit} × ₱{item.unit_cost.toFixed(2)}
                                    </p>
                                    {#if discountType && !isDiscountEligible(item.product_id)}
                                        <p class="text-[11px] text-amber-700 mt-0.5">No statutory discount</p>
                                    {/if}
                                </div>
                                <div class="ml-auto flex shrink-0 items-center gap-1.5">
                                    {#if item.pricing_type === "fixed"}
                                        <Button
                                            variant="outline"
                                            size="icon"
                                            class="size-9"
                                            onclick={() => cart.setQuantity(item.product_id, item.quantity - 1)}
                                            aria-label="Decrease {item.name} quantity"
                                        ><Minus class="size-3" /></Button>
                                        <Input
                                            type="number"
                                            min="1"
                                            max={item.stock_quantity}
                                            step="1"
                                            value={item.quantity}
                                            class="h-9 w-14 px-1 text-center text-xs"
                                            aria-label="Quantity for {item.name}"
                                            onchange={(event) => {
                                                if (!setRetailQuantity(item, event.currentTarget.value)) {
                                                    event.currentTarget.value = String(item.quantity);
                                                }
                                            }}
                                            onkeydown={(event) => {
                                                if (event.key === "Enter") event.currentTarget.blur();
                                            }}
                                        />
                                        <Button
                                            variant="outline"
                                            size="icon"
                                            class="size-9"
                                            onclick={() => cart.setQuantity(item.product_id, item.quantity + 1)}
                                            disabled={item.quantity >= item.stock_quantity}
                                            aria-label="Increase {item.name} quantity"
                                        ><Plus class="size-3" /></Button>
                                    {/if}
                                    <span class="font-semibold text-xs text-primary">
                                        ₱{item.line_total.toFixed(2)}
                                    </span>
                                    <button
                                        onclick={() => cart.removeItem(item.product_id)}
                                        aria-label="Remove {item.name} from cart"
                                        class="flex size-9 items-center justify-center text-muted-foreground hover:text-destructive transition-colors
                                            focus:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded">
                                        <X class="size-4" />
                                    </button>
                                </div>
                            </li>
                        {/each}
                    </ul>
                {/if}
            </div>

            <!-- Total + Checkout -->
            <div class="p-4 border-t border-border space-y-3">
                <div class="flex justify-between items-center">
                    <span class="text-sm text-muted-foreground">Subtotal</span>
                    <span class="font-bold text-lg text-primary">₱{total.toFixed(2)}</span>
                </div>
                {#if discountType}
                    <div class="rounded-lg border border-primary/20 bg-primary/5 p-2.5 text-xs">
                        <div class="flex items-start justify-between gap-2">
                            <div>
                                <p class="font-medium text-primary">{discountLabels[discountType]}</p>
                                <p class="text-muted-foreground">{discountName} · ID: {discountIdNo}</p>
                            </div>
                            <button
                                type="button"
                                onclick={removeDiscount}
                                aria-label="Remove applied discount"
                                class="flex size-11 items-center justify-center rounded text-muted-foreground hover:bg-primary hover:text-primary-foreground"
                            >
                                <X class="size-3.5" />
                            </button>
                        </div>
                        <div class="mt-2 flex justify-between font-medium">
                            <span>Estimated deduction</span>
                            <span>-₱{estimatedTotalDeduction.toFixed(2)}</span>
                        </div>
                    </div>
                {:else}
                    <Button
                        type="button"
                        variant="outline"
                        class="h-11 w-full border-primary/40 bg-primary/5 font-semibold text-primary hover:bg-primary! hover:text-primary-foreground!"
                        onclick={openDiscountDialog}
                        disabled={cartItems.length === 0}
                    >
                        Apply Discount
                    </Button>
                {/if}
                {#if discountType}
                    <div class="flex justify-between text-sm font-semibold">
                        <span>Amount due</span>
                        <span class="text-primary">₱{payableTotal.toFixed(2)}</span>
                    </div>
                {/if}
                <Button
                    class="w-full h-11 text-sm font-semibold"
                    onclick={beginCheckout}
                    disabled={cartItems.length === 0 || checkoutLoading || !checkoutReady}
                    aria-busy={checkoutLoading}
                >
                    {#if checkoutLoading}
                        <Loader2 class="size-4 animate-spin mr-2" />
                        Processing...
                    {:else}
                        Charge ₱{payableTotal.toFixed(2)}
                    {/if}
                </Button>
            </div>
        </aside>
    </div>

    <!-- Mobile: bottom cart action bar -->
    <div class="lg:hidden fixed bottom-0 left-0 right-0 z-50 border-t bg-background/95 px-3 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] shadow-lg backdrop-blur">
        <Sheet.Root bind:open={cartOpen}>
            <div class="grid grid-cols-[1fr_auto_auto] items-center gap-2">
                <Sheet.Trigger>
                    <Button variant="outline" class="h-14 w-full justify-start gap-3 px-3" aria-label="Open cart, {itemCount} items, total ₱{payableTotal.toFixed(2)}">
                        <span class="relative">
                            <ShoppingCart class="size-5" />
                            {#if itemCount > 0}
                                <span class="absolute -right-2 -top-2 flex size-4 items-center justify-center rounded-full bg-primary text-[9px] font-bold text-primary-foreground">
                                    {itemCount}
                                </span>
                            {/if}
                        </span>
                        <span class="min-w-0 text-left">
                            <span class="block text-[10px] text-muted-foreground">View cart</span>
                            <span class="block truncate text-base font-bold text-primary">₱{payableTotal.toFixed(2)}</span>
                        </span>
                    </Button>
                </Sheet.Trigger>
                <Button
                    variant="outline"
                    size="icon"
                    class="size-14 border-destructive/30 text-destructive hover:bg-destructive! hover:text-destructive-foreground!"
                    aria-label="Void last transaction"
                    title="Void last transaction"
                    onclick={openVoidLastTransaction}
                    disabled={!lastCompletedInvoice || lastCompletedInvoice.status === "voided"}
                >
                    <Ban class="size-5" />
                </Button>
                <Button class="h-14 px-5" onclick={beginCheckout} disabled={cartItems.length === 0 || checkoutLoading || !checkoutReady}>
                    Charge
                </Button>
            </div>
            <Sheet.Content side="bottom" showCloseButton={false} class="h-[82dvh] max-h-[52rem] rounded-t-2xl px-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
                <Sheet.Header>
                    <Sheet.Title class="flex items-center gap-2 text-sm">
                        <ShoppingCart class="size-4" />
                        Cart ({itemCount})
                        <span class="ml-auto flex items-center gap-1">
                            {#if cartItems.length > 0}
                                <button onclick={() => cart.clear()}
                                    class="min-h-11 rounded px-2 text-xs text-muted-foreground hover:bg-muted hover:text-destructive">
                                    Clear
                                </button>
                            {/if}
                            <Sheet.Close
                                class="flex size-11 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
                                aria-label="Close cart"
                            >
                                <X class="size-5" />
                            </Sheet.Close>
                        </span>
                    </Sheet.Title>
                </Sheet.Header>
                <div class="flex-1 overflow-y-auto py-3">
                    {#if cartItems.length === 0}
                        <div class="flex flex-col items-center justify-center h-32 gap-2 text-muted-foreground">
                            <ShoppingCart class="size-6 opacity-30" />
                            <p class="text-xs">Cart is empty</p>
                        </div>
                    {:else}
                        <ul class="divide-y divide-border">
                            {#each cartItems as item (item.product_id)}
                                <li class="flex flex-wrap items-start gap-3 py-3">
                                    <div class="flex-1 min-w-0">
                                        <p class="font-medium text-sm">{item.name}</p>
                                        <p class="text-muted-foreground text-xs mt-0.5">
                                            {item.quantity}{item.unit} × ₱{item.unit_cost.toFixed(2)}
                                        </p>
                                        {#if discountType && !isDiscountEligible(item.product_id)}
                                            <p class="text-xs text-amber-700 mt-0.5">No statutory discount</p>
                                        {/if}
                                    </div>
                                    <div class="ml-auto flex shrink-0 items-center gap-2">
                                        {#if item.pricing_type === "fixed"}
                                            <Button variant="outline" size="icon" class="size-11" onclick={() => cart.setQuantity(item.product_id, item.quantity - 1)} aria-label="Decrease {item.name}">
                                                <Minus class="size-4" />
                                            </Button>
                                            <Input
                                                type="number"
                                                min="1"
                                                max={item.stock_quantity}
                                                step="1"
                                                value={item.quantity}
                                                class="h-11 w-16 px-1 text-center text-sm"
                                                aria-label="Quantity for {item.name}"
                                                onchange={(event) => {
                                                    if (!setRetailQuantity(item, event.currentTarget.value)) {
                                                        event.currentTarget.value = String(item.quantity);
                                                    }
                                                }}
                                                onkeydown={(event) => {
                                                    if (event.key === "Enter") event.currentTarget.blur();
                                                }}
                                            />
                                            <Button variant="outline" size="icon" class="size-11" onclick={() => cart.setQuantity(item.product_id, item.quantity + 1)} disabled={item.quantity >= item.stock_quantity} aria-label="Increase {item.name}">
                                                <Plus class="size-4" />
                                            </Button>
                                        {/if}
                                        <span class="font-semibold text-sm text-primary">
                                            ₱{item.line_total.toFixed(2)}
                                        </span>
                                        <button
                                            onclick={() => cart.removeItem(item.product_id)}
                                            aria-label="Remove {item.name}"
                                            class="flex size-11 items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-destructive"
                                        >
                                            <X class="size-4" />
                                        </button>
                                    </div>
                                </li>
                            {/each}
                        </ul>
                    {/if}
                </div>
                <div class="pt-3 border-t space-y-3">
                    <div class="flex justify-between font-bold">
                        <span>Subtotal</span>
                        <span class="text-primary">₱{total.toFixed(2)}</span>
                    </div>
                    {#if discountType}
                        <div class="rounded-lg border border-primary/20 bg-primary/5 p-3 text-xs">
                            <div class="flex items-start justify-between gap-2">
                                <div>
                                    <p class="font-medium text-primary">{discountLabels[discountType]}</p>
                                    <p class="text-muted-foreground">{discountName} · ID: {discountIdNo}</p>
                                </div>
                                <button
                                    type="button"
                                    onclick={removeDiscount}
                                    aria-label="Remove applied discount"
                                    class="flex size-11 items-center justify-center rounded text-muted-foreground hover:bg-primary hover:text-primary-foreground"
                                >
                                    <X class="size-3.5" />
                                </button>
                            </div>
                            <div class="mt-2 flex justify-between font-medium">
                                <span>Estimated deduction</span>
                                <span>-₱{estimatedTotalDeduction.toFixed(2)}</span>
                            </div>
                        </div>
                        <div class="flex justify-between font-bold">
                            <span>Amount due</span>
                            <span class="text-primary">₱{payableTotal.toFixed(2)}</span>
                        </div>
                    {:else}
                        <Button
                            type="button"
                            variant="outline"
                            class="h-11 w-full border-primary/40 bg-primary/5 font-semibold text-primary hover:bg-primary! hover:text-primary-foreground!"
                            onclick={openDiscountDialog}
                            disabled={cartItems.length === 0}
                        >
                            Apply Discount
                        </Button>
                    {/if}
                    <Button class="w-full h-11" onclick={beginCheckout}
                        disabled={cartItems.length === 0 || checkoutLoading || !checkoutReady}>
                        {#if checkoutLoading}
                            <Loader2 class="size-4 animate-spin mr-2" />
                        {/if}
                        Charge ₱{payableTotal.toFixed(2)}
                    </Button>
                </div>
            </Sheet.Content>
        </Sheet.Root>
    </div>
</div>

<Dialog.Root bind:open={discountDialogOpen}>
    <Dialog.Content class="max-w-sm">
        <Dialog.Header>
            <Dialog.Title>Apply Discount</Dialog.Title>
            <Dialog.Description>
                Select the verified statutory discount and enter the customer ID before charging.
            </Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4">
            {#if discountError}
                <div class="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">
                    {discountError}
                </div>
            {/if}

            <div class="space-y-2">
                <Label for="discount-type">Discount type</Label>
                <Select.Root type="single" bind:value={discountDraftType}>
                    <Select.Trigger id="discount-type" class="h-11 w-full" aria-label="Discount type">
                        <span data-slot="select-value">
                            {discountDraftType ? discountLabels[discountDraftType] : "Select discount type"}
                        </span>
                    </Select.Trigger>
                    <Select.Content>
                        <Select.Item value="senior_citizen">Senior Citizen (SC)</Select.Item>
                        <Select.Item value="pwd">Person with Disability (PWD)</Select.Item>
                        <Select.Item value="naac">National Athlete (NAAC)</Select.Item>
                        <Select.Item value="solo_parent">Solo Parent</Select.Item>
                    </Select.Content>
                </Select.Root>
            </div>

            <div class="space-y-2">
                <Label for="precharge-discount-id">ID number</Label>
                <Input
                    id="precharge-discount-id"
                    class="h-11"
                    placeholder="Enter the card or ID number"
                    bind:value={discountDraftIdNo}
                    autocomplete="off"
                />
            </div>

            <div class="grid gap-3 sm:grid-cols-2">
                <div class="space-y-2">
                    <Label for="precharge-discount-name">Cardholder name</Label>
                    <Input id="precharge-discount-name" class="h-11" bind:value={discountDraftName} autocomplete="off" />
                </div>
                <div class="space-y-2">
                    <Label for="precharge-discount-tin">Cardholder TIN <span class="font-normal text-muted-foreground">(if any)</span></Label>
                    <Input id="precharge-discount-tin" class="h-11" placeholder="000-000-000" bind:value={discountDraftTin} autocomplete="off" />
                </div>
            </div>

            {#if discountDraftType}
                <div class="rounded-lg bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
                    Estimated deduction: <span class="font-semibold text-foreground">₱{estimateDeduction(discountDraftType).toFixed(2)}</span>
                    {#if ineligibleCount > 0}
                        <span class="mt-1 block">
                            {eligibleItems.length === 0
                                ? "None of the items in this cart qualify for the discount."
                                : `Applies to ₱${eligibleTotal.toFixed(2)} of the cart; ${ineligibleCount} ${ineligibleCount === 1 ? "item doesn't" : "items don't"} qualify.`}
                        </span>
                    {/if}
                    <span class="mt-1 block">The server verifies the final amount when the sale is completed.</span>
                </div>
            {/if}
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={() => discountDialogOpen = false}>Cancel</Button>
            <Button onclick={applyDiscount} disabled={!discountDraftType || !discountDraftIdNo.trim() || !discountDraftName.trim()}>
                Apply Discount
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={checkoutDialogOpen}>
    <Dialog.Content class="max-w-lg max-h-[90vh] overflow-y-auto">
        <Dialog.Header>
            <Dialog.Title>Cash Payment</Dialog.Title>
            <Dialog.Description>Confirm cash received and complete the sale. Discounts must be applied from the cart before charging.</Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4">
            <div class="space-y-2">
                <Label for="checkout-terminal">Checkout terminal</Label>
                <Select.Root type="single" value={selectedTerminalId} onValueChange={selectTerminal}>
                    <Select.Trigger id="checkout-terminal" class="h-11 w-full" aria-label="Checkout terminal">
                        <span data-slot="select-value">
                            {selectedTerminal ? `${selectedTerminal.name} (${selectedTerminal.code})` : "Select an open terminal"}
                        </span>
                    </Select.Trigger>
                    <Select.Content>
                        {#each checkoutTerminalOptions as shift}
                            {@const terminal = terminals.find((candidate) => candidate.id === shift.terminal_id)}
                            {#if terminal}
                                <Select.Item value={String(terminal.id)}>{terminal.name} ({terminal.code})</Select.Item>
                            {/if}
                        {/each}
                    </Select.Content>
                </Select.Root>
                <p class="text-xs text-muted-foreground">Invoice association: shift #{selectedShift?.id ?? "—"}, branch {selectedTerminal?.branch_id ?? "—"}.</p>
            </div>

            <div class="grid grid-cols-2 gap-3">
                <div class="rounded-xl bg-muted/50 border p-4">
                    <p class="text-xs text-muted-foreground">Amount due</p>
                    <p class="text-2xl font-bold text-primary">PHP {payableTotal.toFixed(2)}</p>
                </div>
                <div class="rounded-xl bg-muted/50 border p-4">
                    <p class="text-xs text-muted-foreground">Change</p>
                    <p class="text-2xl font-bold">PHP {changeAmount.toFixed(2)}</p>
                </div>
            </div>

            <div class="space-y-2">
                <Label for="cash-tendered">Cash received</Label>
                <Input id="cash-tendered" type="number" min={payableTotal} step="0.01" bind:value={cashTendered} class="h-12 text-lg font-semibold" />
            </div>

            <div class="grid grid-cols-4 gap-2" aria-label="Quick cash amounts">
                {#each quickCashAmounts as amount}
                    <Button type="button" variant="outline" onclick={() => cashTendered = amount.toFixed(2)}>
                        {amount === Math.ceil(payableTotal) ? "Exact" : `₱${amount}`}
                    </Button>
                {/each}
            </div>

            <div>
                <Button type="button" variant={showBuyerFields ? "default" : "outline"} onclick={() => showBuyerFields = !showBuyerFields}>
                    Buyer Info
                </Button>
            </div>

            {#if showBuyerFields}
                <Separator />
                <div class="space-y-3">
                    <div>
                        <p class="text-sm font-medium">Buyer information</p>
                        <p class="text-xs text-muted-foreground">Use only when the buyer requests named tax documentation.</p>
                    </div>
                    <div class="grid sm:grid-cols-2 gap-3">
                        <div class="space-y-2">
                            <Label for="buyer-name">Registered name</Label>
                            <Input id="buyer-name" bind:value={buyerName} />
                        </div>
                        <div class="space-y-2">
                            <Label for="buyer-tin">TIN</Label>
                            <Input id="buyer-tin" placeholder="000-000-000-00000" bind:value={buyerTin} />
                        </div>
                    </div>
                    <div class="space-y-2">
                        <Label for="buyer-address">Address</Label>
                        <Input id="buyer-address" bind:value={buyerAddress} />
                    </div>
                    <div class="space-y-2">
                        <Label for="buyer-style">Business style</Label>
                        <Input id="buyer-style" bind:value={buyerBusinessStyle} />
                    </div>
                </div>
            {/if}

        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={() => checkoutDialogOpen = false}>Cancel</Button>
            <Button
                onclick={checkout}
                disabled={checkoutLoading || !checkoutReady || (Number(cashTendered) || 0) < payableTotal ||
                    (!!discountType && !discountIdNo.trim())}
                aria-busy={checkoutLoading}
            >
                {#if checkoutLoading}<Loader2 class="size-4 animate-spin mr-2" />{/if}
                Complete Sale
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={voidDialogOpen}>
    <Dialog.Content class="max-w-md">
        <Dialog.Header>
            <Dialog.Title>Void Last Transaction</Dialog.Title>
            <Dialog.Description>
                This voids the most recent completed sale and restores its stock. A reason is required.
            </Dialog.Description>
        </Dialog.Header>

        {#if lastCompletedInvoice}
            <div class="rounded-xl border bg-muted/40 p-3 text-sm">
                <div class="flex items-center justify-between gap-3">
                    <span class="font-medium">Invoice #{lastCompletedInvoice.display_invoice_number ?? lastCompletedInvoice.invoice_number}</span>
                    <Badge variant={lastCompletedInvoice.status === "voided" ? "destructive" : "outline"}>
                        {lastCompletedInvoice.status}
                    </Badge>
                </div>
                <p class="text-xs text-muted-foreground mt-1">
                    Total: ₱{Number(lastCompletedInvoice.total_amount).toFixed(2)}
                </p>
            </div>
        {/if}

        <div class="space-y-3">
            <div class="space-y-2">
                <Label>Common reasons</Label>
                <div class="flex flex-wrap gap-2">
                    {#each quickVoidReasons as reason}
                        <Button
                            type="button"
                            variant={voidReason === reason ? "default" : "outline"}
                            size="sm"
                            onclick={() => selectVoidReason(reason)}
                            aria-pressed={voidReason === reason}
                        >
                            {reason}
                        </Button>
                    {/each}
                </div>
            </div>
            <div class="space-y-2">
                <Label for="void-reason">Reason</Label>
                <textarea
                    id="void-reason"
                    placeholder="Add or edit the void reason..."
                    bind:value={voidReason}
                    rows="3"
                    class="w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring resize-none"
                    aria-label="Void reason"
                    required
                ></textarea>
            </div>
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={() => voidDialogOpen = false}>Cancel</Button>
            <Button
                variant="destructive"
                onclick={voidLastTransaction}
                disabled={!voidReason.trim() || voidLoading}
                aria-busy={voidLoading}
            >
                {#if voidLoading}<Loader2 class="size-4 animate-spin mr-2" />{/if}
                Void Sale
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={receiptDialogOpen}>
    <Dialog.Content class="flex max-h-[92dvh] max-w-2xl grid-rows-[auto_1fr_auto] flex-col overflow-hidden">
        <Dialog.Header>
            <Dialog.Title>Receipt Preview</Dialog.Title>
            <Dialog.Description>This is the same receipt layout that will be sent to the printer.</Dialog.Description>
        </Dialog.Header>

        <div class="min-h-0 flex-1 overflow-hidden rounded-xl border bg-muted/30 p-2">
            {#if receiptLoading}
                <div class="flex h-[55dvh] items-center justify-center gap-2 text-muted-foreground">
                    <Loader2 class="size-5 animate-spin" />
                    <span>Preparing receipt preview...</span>
                </div>
            {:else if receiptHtml}
                <iframe
                    bind:this={receiptFrame}
                    title="Receipt print preview"
                    srcdoc={receiptHtml}
                    class="h-[55dvh] w-full rounded-lg bg-white"
                ></iframe>
            {:else}
                <div class="flex h-[55dvh] flex-col items-center justify-center gap-3 text-center text-muted-foreground">
                    <ReceiptText class="size-8 opacity-40" />
                    <p>Receipt preview could not be loaded.</p>
                    {#if lastInvoice}
                        <Button variant="outline" onclick={() => loadReceiptPreview(lastInvoice.id)}>Try Again</Button>
                    {/if}
                </div>
            {/if}
        </div>

        <Dialog.Footer>
            <Button variant="outline" onclick={nextTransaction}>Next Transaction</Button>
            <Button onclick={printLastReceipt} disabled={receiptLoading || !receiptHtml}>Print Receipt</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<PinSwitchDialog bind:open={pinSwitchOpen} />
