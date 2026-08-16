export type QueuedRequest = {
	id?: number;
	url: string;
	method: string;
	body: string | null;
	timestamp: number;
	retries: number;
	status?: "pending_sync" | "sync_failed";
	lastError?: string | null;
};

const DB_NAME = "upscale-offline";
const DB_VERSION = 1;
const STORE_NAME = "requests";
const listeners = new Set<(count: number) => void>();
const requestListeners = new Set<(requests: QueuedRequest[]) => void>();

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
	return {
		...request,
		retries: request.retries ?? 0,
		status: request.status ?? ((request.retries ?? 0) > 0 ? "sync_failed" : "pending_sync"),
		lastError: request.lastError ?? null,
	};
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
	});
	const id = await withStore<IDBValidKey>("readwrite", (store) => store.add(queued));
	const saved = { ...queued, id: Number(id) };
	await notifyQueueState();
	return saved;
}

export async function getQueuedRequests(): Promise<QueuedRequest[]> {
	const requests = await withStore<QueuedRequest[]>("readonly", (store) => store.getAll());
	return (requests ?? [])
		.map(normalizeQueuedRequest)
		.sort((a, b) => (a.timestamp || 0) - (b.timestamp || 0));
}

export async function getQueuedRequestCount(): Promise<number> {
	const count = await withStore<number>("readonly", (store) => store.count());
	return count ?? 0;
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

async function responseErrorMessage(response: Response) {
	try {
		const data = await response.clone().json();
		return data.error || data.message || `Sync failed (${response.status})`;
	} catch {
		return `Sync failed (${response.status})`;
	}
}

export async function drainOfflineQueue(apiBase: string, token: string | null) {
	if (!isBrowser() || draining || !navigator.onLine) return;
	draining = true;
	try {
		const requests = await getQueuedRequests();
		for (const queued of requests) {
			if (!queued.id) continue;
			try {
				const response = await fetch(`${apiBase}${queued.url}`, {
					method: queued.method,
					headers: {
						"Content-Type": "application/json",
						...(token ? { Authorization: `Bearer ${token}` } : {}),
					},
					body: queued.body,
				});

				if (response.ok) {
					await removeQueuedRequest(queued.id);
					continue;
				}

				await updateQueuedRequest({
					...queued,
					retries: queued.retries + 1,
					status: "sync_failed",
					lastError: await responseErrorMessage(response),
				});
				break;
			} catch (error) {
				await updateQueuedRequest({
					...queued,
					retries: queued.retries + 1,
					status: "sync_failed",
					lastError: error instanceof Error ? error.message : "Network request failed",
				});
				break;
			}
		}
	} finally {
		draining = false;
		await notifyQueueState();
	}
}
