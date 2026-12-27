import {
    drainOfflineQueue,
    enqueueInvoiceRequest,
    type QueuedRequest,
} from "$lib/offline-queue";
import { sessionContextFromToken, type SessionContext } from "$lib/session-context";
import { clearSnapshots } from "$lib/device-snapshot";

export class OfflineInvoiceQueuedError extends Error {
    queuedRequest: QueuedRequest;

    constructor(queuedRequest: QueuedRequest) {
        super("Sale saved locally and pending sync. No invoice number has been assigned.");
        this.name = "OfflineInvoiceQueuedError";
        this.queuedRequest = queuedRequest;
    }
}

const rawApiBase = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:5000/api";
export const API_BASE = rawApiBase.replace(/\/$/, "").endsWith("/api")
    ? rawApiBase.replace(/\/$/, "")
    : `${rawApiBase.replace(/\/$/, "")}/api`;

function normalizedMethod(options: RequestInit) {
    return String(options.method ?? "GET").toUpperCase();
}

function shouldQueueInvoiceRequest(path: string, options: RequestInit) {
    const normalizedPath = path.replace(/\/$/, "");
    return normalizedMethod(options) === "POST" && normalizedPath === "/invoices";
}

function shouldSkipRefresh(path: string) {
    return path.startsWith("/auth/login") ||
        path.startsWith("/auth/register") ||
        path.startsWith("/auth/password-reset") ||
        path.startsWith("/auth/refresh");
}

function queuedInvoiceMetadata(body: BodyInit | null | undefined, token: string | null) {
    if (typeof body !== "string") return {};
    try {
        const payload = JSON.parse(body);
        const sessionContext = sessionContextFromToken(token);
        const capturedAt = typeof payload.client_captured_at === "string"
            ? payload.client_captured_at
            : null;
        const capturedTimestamp = capturedAt ? Date.parse(capturedAt) : NaN;
        return {
            timestamp: Number.isFinite(capturedTimestamp) ? capturedTimestamp : Date.now(),
            clientTransactionId: typeof payload.client_transaction_id === "string"
                ? payload.client_transaction_id
                : null,
            clientCapturedAt: capturedAt,
            cashierShiftId: Number.isInteger(payload.cashier_shift_id)
                ? payload.cashier_shift_id
                : null,
            organizationId: sessionContext?.organizationId ?? null,
            membershipId: sessionContext?.membershipId ?? null,
        };
    } catch {
        return {};
    }
}

function clearTokensAndRedirect() {
    forgetSharedReads();
    notifySignedOut();
    localStorage.removeItem("access_token");
    localStorage.removeItem("refresh_token");
    void clearSnapshots().finally(() => {
        if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
            window.location.href = "/login";
        }
    });
}

/** The organization and membership of the token this device holds now. */
export function currentSessionContext(): SessionContext | null {
    return sessionContextFromToken(localStorage.getItem("access_token"));
}

async function refreshAccessToken(): Promise<string | null> {
    const refreshToken = localStorage.getItem("refresh_token");
    if (!refreshToken) return null;

    try {
        const response = await fetch(`${API_BASE}/auth/refresh`, {
            method: "POST",
            headers: {
                Authorization: `Bearer ${refreshToken}`,
            },
        });
        if (!response.ok) return null;
        const data = await response.json();
        if (!data.access_token) return null;
        localStorage.setItem("access_token", data.access_token);
        return data.access_token;
    } catch {
        return null;
    }
}

async function fetchWithAuth(path: string, options: RequestInit, token: string | null) {
    const isFormData = options.body instanceof FormData;
    return fetch(`${API_BASE}${path}`, {
        ...options,
        headers: {
            ...(!isFormData ? { "Content-Type": "application/json" } : {}),
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
            ...options.headers,
        },
    });
}

export async function apiFetch(
    path: string,
    options: RequestInit = {}
): Promise<Response> {
    const token = localStorage.getItem("access_token");
    // Anything that changes data may change what a shared read returned.
    if (normalizedMethod(options) !== "GET") forgetSharedReads();

    try {
        let response = await fetchWithAuth(path, options, token);
        if (response.status === 401 && !shouldSkipRefresh(path)) {
            const refreshedToken = await refreshAccessToken();
            if (refreshedToken) {
                response = await fetchWithAuth(path, options, refreshedToken);
            } else {
                clearTokensAndRedirect();
            }
        }
        if (typeof navigator !== "undefined" && navigator.onLine) {
            void drainOfflineQueue(API_BASE, localStorage.getItem("access_token"));
        }
        return response;
    } catch (error) {
        if (shouldQueueInvoiceRequest(path, options)) {
            const metadata = queuedInvoiceMetadata(options.body, token);
            if (!metadata.organizationId || !metadata.membershipId) {
                throw new Error(
                    "Sale could not be queued because its account context is unavailable. Keep the cart and sign in again before retrying."
                );
            }
            const queuedRequest = await enqueueInvoiceRequest({
                url: path,
                method: "POST",
                body: typeof options.body === "string" ? options.body : null,
                timestamp: metadata.timestamp ?? Date.now(),
                retries: 0,
                clientTransactionId: metadata.clientTransactionId ?? null,
                clientCapturedAt: metadata.clientCapturedAt ?? null,
                cashierShiftId: metadata.cashierShiftId ?? null,
                organizationId: metadata.organizationId,
                membershipId: metadata.membershipId,
            });
            throw new OfflineInvoiceQueuedError(queuedRequest);
        }
        throw error;
    }
}

export async function apiJson<T>(
    path: string,
    options: RequestInit = {}
): Promise<T> {
    const res = await apiFetch(path, options);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Something went wrong");
    return data as T;
}

const SHARED_READ_MAX_AGE_MS = 5000;
const sharedReads = new Map<string, { at: number; promise: Promise<unknown> }>();

/**
 * GET a path once for everything on screen that asks for it within a few
 * seconds. The layout, the page and the notice bell each ask for the
 * signed-in user, the late sales and the records check on load; with this
 * they share one request instead of sending one each. Any request that
 * changes data, and signing out, clears what was shared.
 */
export function apiJsonShared<T>(path: string): Promise<T> {
    const key = `${localStorage.getItem("access_token") ?? ""} ${path}`;
    const hit = sharedReads.get(key);
    if (hit && Date.now() - hit.at < SHARED_READ_MAX_AGE_MS) return hit.promise as Promise<T>;
    const promise = apiJson<T>(path);
    sharedReads.set(key, { at: Date.now(), promise });
    promise.catch(() => {
        if (sharedReads.get(key)?.promise === promise) sharedReads.delete(key);
    });
    return promise;
}

const forgetListeners = new Set<() => void>();

export function forgetSharedReads() {
    sharedReads.clear();
    for (const listener of forgetListeners) listener();
}

const signOutListeners = new Set<() => void>();

/** Run ``listener`` when this device signs out, to drop what it saved. */
export function onSignedOut(listener: () => void) {
    signOutListeners.add(listener);
}

export function notifySignedOut() {
    for (const listener of signOutListeners) listener();
}

/** Run ``listener`` whenever shared reads are cleared (data changed, sign-out). */
export function onSharedReadsForgotten(listener: () => void) {
    forgetListeners.add(listener);
}

export async function revokeCurrentSession() {
    const accessToken = localStorage.getItem("access_token");
    const refreshToken = localStorage.getItem("refresh_token");
    if (!accessToken) return;

    try {
        await fetch(`${API_BASE}/auth/logout`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                Authorization: `Bearer ${accessToken}`,
            },
            body: JSON.stringify({ refresh_token: refreshToken }),
        });
    } catch {
        // Local logout should still continue when the network is unavailable.
    }
}
