// Things that need someone's attention, for the bell in the navigation bar.
// On screen only: nothing is emailed or pushed. Sources:
//  - the server's managers' inbox (offline sales that couldn't sync),
//  - the latest record-integrity check, when it found problems,
//  - this device's own queued sales still stuck in manager review.
import { derived, get, writable } from "svelte/store";
import { apiJson, apiJsonShared } from "$lib/api";
import { subscribeQueuedRequests, type QueuedRequest } from "$lib/offline-queue";
import { can } from "$lib/permissions";
import { auth } from "$lib/stores/auth";

export type Notice = {
	id: string;
	tone: "warning" | "danger";
	title: string;
	detail?: string;
	href: string;
	at?: string | null;
};

type InboxSale = {
	id: number;
	refusal_code: string;
	refusal_detail: string | null;
	terminal_code: string | null;
	cashier_shift_id: number;
	rung_up_at: string;
	estimated_total: number;
};

const REFRESH_EVERY_MS = 2 * 60 * 1000;
const MIN_GAP_MS = 20 * 1000;

const serverNotices = writable<Notice[]>([]);
const deviceNotices = writable<Notice[]>([]);

export const notifications = derived([serverNotices, deviceNotices], ([server, device]) =>
	[...server, ...device].sort((a, b) => (b.at ?? "").localeCompare(a.at ?? ""))
);

function inboxReason(sale: InboxSale) {
	if (sale.refusal_code === "SALE_REFUSED") return sale.refusal_detail ?? "The server refused it.";
	if (sale.refusal_code === "TERMINAL_DAY_CLOSED") return "It arrived after the terminal's Z-Reading.";
	return `It arrived after shift #${sale.cashier_shift_id} closed.`;
}

let lastRefresh = 0;
let inFlight: Promise<void> | null = null;

/** Re-read the server's notices; call after resolving something they list. */
export function refreshNotifications(force = true): Promise<void> {
	if (!force && Date.now() - lastRefresh < MIN_GAP_MS) return inFlight ?? Promise.resolve();
	if (inFlight) return inFlight;
	inFlight = load().finally(() => {
		lastRefresh = Date.now();
		inFlight = null;
	});
	return inFlight;
}

async function load() {
	const user = get(auth);
	if (!user) {
		serverNotices.set([]);
		return;
	}
	const notices: Notice[] = [];
	const tasks: Promise<void>[] = [];
	if (can(user, "sales.late")) {
		tasks.push(
			apiJsonShared<InboxSale[]>("/late-sales/").then((sales) => {
				for (const sale of sales) {
					notices.push({
						id: `inbox-${sale.id}`,
						tone: "warning",
						title: `${sale.terminal_code ?? "A terminal"} sale of ₱${Number(sale.estimated_total).toFixed(2)} needs a manager`,
						detail: inboxReason(sale),
						href: "/shifts",
						at: sale.rung_up_at,
					});
				}
			})
		);
	}
	if (can(user, "compliance", "reports")) {
		tasks.push(
			apiJsonShared<{ last_run: { valid: boolean; ran_at: string; problems: unknown[] } | null }>(
				"/compliance/integrity-status"
			).then(({ last_run }) => {
				if (last_run && !last_run.valid) {
					const count = last_run.problems.length;
					notices.push({
						id: "integrity",
						tone: "danger",
						title: `Records may have been changed: ${count} ${count === 1 ? "problem" : "problems"}`,
						detail: "The record integrity check found entries that don't match. See the dashboard.",
						href: "/dashboard",
						at: last_run.ran_at,
					});
				}
			})
		);
	}
	// Keep what loaded even if one source fails (offline, say).
	await Promise.allSettled(tasks);
	serverNotices.set(notices);
}

function fromDevice(requests: QueuedRequest[]): Notice[] {
	return requests
		.filter((queued) => queued.status === "needs_manager_review")
		.map((queued) => ({
			id: `device-${queued.id}`,
			tone: "warning" as const,
			title: "A sale on this device couldn't sync",
			detail: `${queued.lastError ?? "It needs a manager."} It is saved only on this device until it is handed over.`,
			href: "/offline",
			at: new Date(queued.timestamp).toISOString(),
		}));
}

let users = 0;
let stop: (() => void) | null = null;

/** Start listening while at least one bell is on screen; returns a stopper. */
export function watchNotifications(): () => void {
	users += 1;
	if (users === 1) {
		const unsubscribeQueue = subscribeQueuedRequests((requests) => deviceNotices.set(fromDevice(requests)));
		const unsubscribeAuth = auth.subscribe((user) => {
			if (!user) serverNotices.set([]);
			else void refreshNotifications(false);
		});
		const onFocus = () => void refreshNotifications(false);
		const timer = setInterval(() => void refreshNotifications(), REFRESH_EVERY_MS);
		window.addEventListener("focus", onFocus);
		stop = () => {
			unsubscribeQueue();
			unsubscribeAuth();
			clearInterval(timer);
			window.removeEventListener("focus", onFocus);
		};
	}
	return () => {
		users -= 1;
		if (users === 0) {
			stop?.();
			stop = null;
		}
	};
}
