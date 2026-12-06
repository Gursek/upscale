import { belongsToSessionContext, sessionContextFromToken } from "$lib/session-context";
import {
	awaitingHandOver,
	classifySyncResponse,
	salesWaitingForShift,
	shouldHandOver,
} from "$lib/offline-sync-policy";

export type QueueStatus =
	| "pending_sync"
	| "transient_retry"
	| "needs_manager_review";

export type QueuedRequest = {
	id?: number;
	url: string;
	method: string;
	body: string | null;
	timestamp: number;
	retries: number;
	status?: QueueStatus | "sync_failed";
	lastError?: string | null;
	lastErrorCode?: string | null;
	lastAttemptAt?: number | null;
	clientTransactionId?: string | null;
	clientCapturedAt?: string | null;
	cashierShiftId?: number | null;
	organizationId?: number | null;
	membershipId?: number | null;
};

export type QueueSyncOutcome = {
	type:
		| "confirmed"
		| "idempotent_recovered"
		| "needs_manager_review"
		| "transient_retry"
		| "handed_to_manager";
	queuedRequestId: number;
	clientTransactionId: string | null;
	message: string;
	errorCode?: string | null;
	invoice?: Record<string, any> | null;
	organizationId: number;
	membershipId: number;
};

const DB_NAME = "upscale-offline";
const DB_VERSION = 1;
const STORE_NAME = "requests";
const OUTCOME_STORAGE_KEY = "upscale-offline-sync-outcomes";
const listeners = new Set<(count: number) => void>();
const requestListeners = new Set<(requests: QueuedRequest[]) => void>();
const outcomeListeners = new Set<(outcome: QueueSyncOutcome) => void>();

let dbPromise: Promise<IDBDatabase> | null = null;
let draining = false;

function isBrowser() {
	return typeof indexedDB !== "undefined";
}

function openDb(): Promise<IDBDatabase> {
	if (!isBrowser()) return Promise.reject(new Error("IndexedDB is unavailable"));
	if (dbPromise) return dbPromise;

	dbPromise = new Promise((resolve, reject) => {
		const request = indexedDB.open(DB_NAME, DB_VERSION);
		request.onupgradeneeded = () => {
			const db = request.result;
			if (!db.objectStoreNames.contains(STORE_NAME)) {
				db.createObjectStore(STORE_NAME, { keyPath: "id", autoIncrement: true });
			}
		};
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});

	return dbPromise;
}

async function withStore<T>(
	mode: IDBTransactionMode,
	callback: (store: IDBObjectStore) => IDBRequest<T> | void
): Promise<T | undefined> {
	const db = await openDb();
	return new Promise((resolve, reject) => {
		const tx = db.transaction(STORE_NAME, mode);
		const store = tx.objectStore(STORE_NAME);
		const request = callback(store);
		let result: T | undefined;

		if (request) {
			request.onsuccess = () => {
				result = request.result;
			};
			request.onerror = () => reject(request.error);
		}
		tx.oncomplete = () => resolve(result);
		tx.onerror = () => reject(tx.error);
	});
}

function normalizeQueuedRequest(request: QueuedRequest): QueuedRequest {
	const legacyStatus = request.status === "sync_failed"
		? "transient_retry"
		: request.status;
	return {
		...request,
		retries: request.retries ?? 0,
		status: legacyStatus ?? ((request.retries ?? 0) > 0 ? "transient_retry" : "pending_sync"),
		lastError: request.lastError ?? null,
		lastErrorCode: request.lastErrorCode ?? null,
		lastAttemptAt: request.lastAttemptAt ?? null,
		clientTransactionId: request.clientTransactionId ?? null,
		clientCapturedAt: request.clientCapturedAt ?? null,
		cashierShiftId: request.cashierShiftId ?? null,
		organizationId: request.organizationId ?? null,
		membershipId: request.membershipId ?? null,
	};
}

async function getAllQueuedRequests(): Promise<QueuedRequest[]> {
	const requests = await withStore<QueuedRequest[]>("readonly", (store) => store.getAll());
	return (requests ?? [])
		.map(normalizeQueuedRequest)
		.sort((a, b) => (a.timestamp || 0) - (b.timestamp || 0));
}

async function notifyQueueState() {
	const requests = await getQueuedRequests();
	for (const listener of listeners) listener(requests.length);
	for (const listener of requestListeners) listener(requests);
}

export async function enqueueInvoiceRequest(request: QueuedRequest): Promise<QueuedRequest> {
	const queued = normalizeQueuedRequest({
		...request,
		status: "pending_sync",
		lastError: null,
		lastErrorCode: null,
		lastAttemptAt: null,
	});
	const id = await withStore<IDBValidKey>("readwrite", (store) => store.add(queued));
	const saved = { ...queued, id: Number(id) };
	await notifyQueueState();
	return saved;
}

export async function getQueuedRequests(): Promise<QueuedRequest[]> {
	const requests = await getAllQueuedRequests();
	const context = sessionContextFromToken(
		typeof localStorage !== "undefined" ? localStorage.getItem("access_token") : null
	);
	if (!context) {
		return requests.filter(
			(request) => !request.organizationId || !request.membershipId
		);
	}
	return requests.filter(
		(request) => belongsToSessionContext(request, context) ||
			!request.organizationId || !request.membershipId
	);
}

export async function getQueuedRequestCount(): Promise<number> {
	return (await getQueuedRequests()).length;
}

async function updateQueuedRequest(request: QueuedRequest) {
	await withStore("readwrite", (store) => store.put(request));
	await notifyQueueState();
}

async function removeQueuedRequest(id: number) {
	await withStore("readwrite", (store) => store.delete(id));
	await notifyQueueState();
}

export function subscribeQueueCount(listener: (count: number) => void) {
	listeners.add(listener);
	getQueuedRequestCount().then(listener).catch(() => listener(0));
	return () => listeners.delete(listener);
}

export function subscribeQueuedRequests(listener: (requests: QueuedRequest[]) => void) {
	requestListeners.add(listener);
	getQueuedRequests().then(listener).catch(() => listener([]));
	return () => requestListeners.delete(listener);
}

export function subscribeQueueSyncOutcomes(
	listener: (outcome: QueueSyncOutcome) => void
) {
	outcomeListeners.add(listener);
	if (typeof localStorage !== "undefined") {
		try {
			const stored = JSON.parse(localStorage.getItem(OUTCOME_STORAGE_KEY) || "[]");
			if (Array.isArray(stored)) {
				const context = sessionContextFromToken(localStorage.getItem("access_token"));
				const matching = context
					? stored.filter((outcome) =>
						outcome.organizationId === context.organizationId &&
						outcome.membershipId === context.membershipId
					)
					: [];
				const remaining = stored.filter((outcome) => !matching.includes(outcome));
				localStorage.setItem(OUTCOME_STORAGE_KEY, JSON.stringify(remaining));
				queueMicrotask(() => {
					if (!outcomeListeners.has(listener)) return;
					for (const outcome of matching) listener(outcome);
				});
			}
		} catch {
			localStorage.removeItem(OUTCOME_STORAGE_KEY);
		}
	}
	return () => outcomeListeners.delete(listener);
}

function notifySyncOutcome(outcome: QueueSyncOutcome) {
	if (
		outcomeListeners.size === 0 &&
		(outcome.type === "confirmed" || outcome.type === "idempotent_recovered") &&
		typeof localStorage !== "undefined"
	) {
		try {
			const stored = JSON.parse(localStorage.getItem(OUTCOME_STORAGE_KEY) || "[]");
			const outcomes = Array.isArray(stored) ? stored : [];
			localStorage.setItem(
				OUTCOME_STORAGE_KEY,
				JSON.stringify([...outcomes, outcome].slice(-20))
			);
		} catch {
			// Persistent queue state remains authoritative if outcome storage is full.
		}
	}
	for (const listener of outcomeListeners) listener(outcome);
}

async function responsePayload(response: Response): Promise<Record<string, any>> {
	try {
		return await response.clone().json();
	} catch {
		return {};
	}
}

function responseError(response: Response, data: Record<string, any>) {
	return {
		message: data.error || data.message || `Sync failed (${response.status})`,
		code: data.code || `HTTP_${response.status}`,
	};
}

/** Sales on this device (any signed-in member) that would sync into the shift. */
export async function getSalesWaitingForShift(shiftId: number): Promise<QueuedRequest[]> {
	if (!isBrowser()) return [];
	return salesWaitingForShift(await getAllQueuedRequests(), shiftId);
}

/**
 * Give a sale the server refused for good (shift or day closed) to the server's
 * late-sales list, where a manager records or discards it. Returns false if it
 * should stay queued and be tried again later.
 */
async function handOverLateSale(
	apiBase: string,
	token: string | null,
	queued: QueuedRequest,
	context: { organizationId: number; membershipId: number },
	refusal: { message: string; code: string },
): Promise<boolean> {
	let response: Response;
	try {
		response = await fetch(`${apiBase}/late-sales/`, {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				...(token ? { Authorization: `Bearer ${token}` } : {}),
			},
			body: queued.body,
		});
	} catch {
		await updateQueuedRequest({
			...queued,
			status: "needs_manager_review",
			lastError: `${refusal.message} It will be handed to a manager when the connection is back.`,
			lastErrorCode: refusal.code,
			lastAttemptAt: Date.now(),
		});
		return false;
	}
	const data = await responsePayload(response);
	if (response.ok) {
		await removeQueuedRequest(queued.id!);
		const recorded = data.status === "already_recorded" ? data.invoice : null;
		notifySyncOutcome({
			type: recorded ? "idempotent_recovered" : "handed_to_manager",
			queuedRequestId: queued.id!,
			clientTransactionId: queued.clientTransactionId ?? null,
			organizationId: context.organizationId,
			membershipId: context.membershipId,
			message: recorded
				? `This sale was already recorded as invoice ${recorded.display_invoice_number ?? recorded.invoice_number}.`
				: refusal.code === "TERMINAL_DAY_CLOSED"
					? "A sale rung up offline arrived after this terminal's Z-Reading. It was sent to managers to record late."
					: refusal.code === "CASHIER_SHIFT_CLOSED"
						? "A sale rung up offline arrived after its shift closed. It was sent to managers to record late."
						: `The server couldn't accept a sale rung up offline (${refusal.message}). It was sent to managers to review.`,
			errorCode: refusal.code,
			invoice: recorded,
		});
		return true;
	}
	if (data.code === "SALE_CAN_SYNC") {
		// The shift or day was reopened in the meantime: sync it normally.
		await updateQueuedRequest({ ...queued, status: "pending_sync", lastError: null, lastErrorCode: null });
		return false;
	}
	const failure = responseError(response, data);
	await updateQueuedRequest({
		...queued,
		status: "needs_manager_review",
		// Keep the refusal code while the hand-over itself may succeed later.
		lastError: `${refusal.message} Handing it to managers failed: ${failure.message}`,
		lastErrorCode: response.status >= 500 || response.status === 429 ? refusal.code : failure.code,
		lastAttemptAt: Date.now(),
	});
	return false;
}

export async function drainOfflineQueue(apiBase: string, token: string | null) {
	const context = sessionContextFromToken(token);
	if (!isBrowser() || draining || !navigator.onLine || !context) return;
	draining = true;
	try {
		const requests = await getAllQueuedRequests();
		for (const queued of requests) {
			if (!queued.id) continue;
			if (!queued.organizationId || !queued.membershipId) {
				if (queued.lastErrorCode !== "LEGACY_QUEUE_CONTEXT_UNBOUND") {
					await updateQueuedRequest({
						...queued,
						status: "needs_manager_review",
						lastError: "This legacy queued sale is not bound to an organization and membership, so it cannot be synchronized safely.",
						lastErrorCode: "LEGACY_QUEUE_CONTEXT_UNBOUND",
						lastAttemptAt: Date.now(),
					});
				}
				continue;
			}
			if (!belongsToSessionContext(queued, context)) continue;
			if (awaitingHandOver(queued)) {
				await handOverLateSale(apiBase, token, queued, context, {
					message: queued.lastError ?? "The sale's shift or day has closed.",
					code: queued.lastErrorCode!,
				});
				continue;
			}
			if (queued.status === "needs_manager_review") continue;
			try {
				const response = await fetch(`${apiBase}${queued.url}`, {
					method: queued.method,
					headers: {
						"Content-Type": "application/json",
						...(token ? { Authorization: `Bearer ${token}` } : {}),
					},
					body: queued.body,
				});
				const data = await responsePayload(response);
				const responseClass = classifySyncResponse(response.status, data);

				if (response.ok) {
					if (responseClass === "transient_retry") {
						const message = "The server response did not contain a confirmed invoice. Sync will retry.";
						await updateQueuedRequest({
							...queued,
							retries: queued.retries + 1,
							status: "transient_retry",
							lastError: message,
							lastErrorCode: "INVALID_CONFIRMATION_RESPONSE",
							lastAttemptAt: Date.now(),
						});
						notifySyncOutcome({
							type: "transient_retry",
							queuedRequestId: queued.id,
							clientTransactionId: queued.clientTransactionId ?? null,
							organizationId: context.organizationId,
							membershipId: context.membershipId,
							message,
							errorCode: "INVALID_CONFIRMATION_RESPONSE",
						});
						break;
					}
					const idempotent = responseClass === "idempotent_recovered";
					await removeQueuedRequest(queued.id);
					notifySyncOutcome({
						type: idempotent ? "idempotent_recovered" : "confirmed",
						queuedRequestId: queued.id,
						clientTransactionId: queued.clientTransactionId ?? null,
						organizationId: context.organizationId,
						membershipId: context.membershipId,
						message: idempotent
							? `Previously confirmed sale recovered as invoice ${data.display_invoice_number ?? data.invoice_number}; no duplicate was created.`
							: `Sale confirmed as invoice ${data.display_invoice_number ?? data.invoice_number}.`,
						invoice: data,
					});
					continue;
				}

				const failure = responseError(response, data);
				if (shouldHandOver(response.status, data)) {
					await handOverLateSale(apiBase, token, queued, context, failure);
					continue;
				}
				const transient = responseClass === "transient_retry";
				await updateQueuedRequest({
					...queued,
					retries: queued.retries + 1,
					status: transient ? "transient_retry" : "needs_manager_review",
					lastError: failure.message,
					lastErrorCode: failure.code,
					lastAttemptAt: Date.now(),
				});
				notifySyncOutcome({
					type: transient ? "transient_retry" : "needs_manager_review",
					queuedRequestId: queued.id,
					clientTransactionId: queued.clientTransactionId ?? null,
					organizationId: context.organizationId,
					membershipId: context.membershipId,
					message: transient
						? `${failure.message} The sale remains unconfirmed and will retry.`
						: `${failure.message} The sale remains unconfirmed and requires manager review.`,
					errorCode: failure.code,
				});
				if (transient) break;
			} catch (error) {
				const message = error instanceof Error ? error.message : "Network request failed";
				await updateQueuedRequest({
					...queued,
					retries: queued.retries + 1,
					status: "transient_retry",
					lastError: message,
					lastErrorCode: "NETWORK_ERROR",
					lastAttemptAt: Date.now(),
				});
				notifySyncOutcome({
					type: "transient_retry",
					queuedRequestId: queued.id,
					clientTransactionId: queued.clientTransactionId ?? null,
					organizationId: context.organizationId,
					membershipId: context.membershipId,
					message: `${message} The sale remains unconfirmed and will retry.`,
					errorCode: "NETWORK_ERROR",
				});
				break;
			}
		}
	} finally {
		draining = false;
		await notifyQueueState();
	}
}
