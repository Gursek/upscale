// What this device last saw from the server, so the POS can still open and
// sell when the network is down. Each record is tied to the organization and
// membership of the token that fetched it, is only read back for that same
// sign-in, and everything is wiped at logout. Saving for one person drops any
// other person's records, so a shared till holds one cashier's copy at a time.

export type SnapshotContext = { organizationId: number; membershipId: number };

export type SnapshotRecord<T = unknown> = {
	key: string;
	organizationId: number;
	membershipId: number;
	savedAt: number;
	data: T;
};

export type Snapshot<T> = { data: T; savedAt: number };

// Long enough to cover a weekend without internet; prices and stock are
// still checked by the server when the queued sale syncs.
export const SNAPSHOT_MAX_AGE_MS = 3 * 24 * 60 * 60 * 1000;

const DB_NAME = "upscale-device-snapshot";
const STORE_NAME = "snapshots";

export function snapshotKey(context: SnapshotContext, kind: string) {
	return `${context.organizationId}:${context.membershipId}:${kind}`;
}

export function usableSnapshot<T>(
	record: SnapshotRecord<T> | undefined | null,
	context: SnapshotContext,
	now: number,
	maxAgeMs = SNAPSHOT_MAX_AGE_MS
): Snapshot<T> | null {
	if (!record) return null;
	if (record.organizationId !== context.organizationId) return null;
	if (record.membershipId !== context.membershipId) return null;
	if (!Number.isFinite(record.savedAt) || now - record.savedAt > maxAgeMs) return null;
	if (record.savedAt > now + 60_000) return null; // clock moved back: don't trust it
	return { data: record.data, savedAt: record.savedAt };
}

// fetch() rejects with a TypeError when the server can't be reached at all;
// an HTTP error (401, 500...) comes back as a response instead.
export function isNetworkFailure(error: unknown) {
	return error instanceof TypeError;
}

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
	if (typeof indexedDB === "undefined") {
		return Promise.reject(new Error("IndexedDB is unavailable"));
	}
	if (dbPromise) return dbPromise;
	dbPromise = new Promise((resolve, reject) => {
		const request = indexedDB.open(DB_NAME, 1);
		request.onupgradeneeded = () => {
			if (!request.result.objectStoreNames.contains(STORE_NAME)) {
				request.result.createObjectStore(STORE_NAME, { keyPath: "key" });
			}
		};
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => {
			dbPromise = null;
			reject(request.error);
		};
	});
	return dbPromise;
}

function finished(transaction: IDBTransaction) {
	return new Promise<void>((resolve, reject) => {
		transaction.oncomplete = () => resolve();
		transaction.onerror = () => reject(transaction.error);
		transaction.onabort = () => reject(transaction.error);
	});
}

export async function saveSnapshot(context: SnapshotContext, kind: string, data: unknown) {
	try {
		const db = await openDb();
		const transaction = db.transaction(STORE_NAME, "readwrite");
		const store = transaction.objectStore(STORE_NAME);
		const cursorRequest = store.openCursor();
		cursorRequest.onsuccess = () => {
			const cursor = cursorRequest.result;
			if (!cursor) return;
			const record = cursor.value as SnapshotRecord;
			if (
				record.organizationId !== context.organizationId ||
				record.membershipId !== context.membershipId
			) {
				cursor.delete();
			}
			cursor.continue();
		};
		const record: SnapshotRecord = {
			key: snapshotKey(context, kind),
			organizationId: context.organizationId,
			membershipId: context.membershipId,
			savedAt: Date.now(),
			data,
		};
		store.put(record);
		await finished(transaction);
	} catch {
		// A missing offline copy only matters when the network is down too.
	}
}

export async function readSnapshot<T>(
	context: SnapshotContext,
	kind: string
): Promise<Snapshot<T> | null> {
	try {
		const db = await openDb();
		const transaction = db.transaction(STORE_NAME, "readonly");
		const request = transaction.objectStore(STORE_NAME).get(snapshotKey(context, kind));
		const record = await new Promise<SnapshotRecord<T> | undefined>((resolve, reject) => {
			request.onsuccess = () => resolve(request.result);
			request.onerror = () => reject(request.error);
		});
		return usableSnapshot(record, context, Date.now());
	} catch {
		return null;
	}
}

export async function clearSnapshots() {
	try {
		const db = await openDb();
		const transaction = db.transaction(STORE_NAME, "readwrite");
		transaction.objectStore(STORE_NAME).clear();
		await finished(transaction);
	} catch {
		// Nothing stored, or storage unavailable.
	}
}

// Ask the browser not to clear this site's storage under disk pressure, so
// queued sales and this copy survive. Browsers may still say no; Chrome
// grants it to installed apps and sites people use often.
export async function requestPersistentStorage(): Promise<boolean | null> {
	try {
		if (typeof navigator === "undefined" || !navigator.storage?.persist) return null;
		if (await navigator.storage.persisted()) return true;
		return await navigator.storage.persist();
	} catch {
		return null;
	}
}
