export type SyncResponseClass =
    | "confirmed"
    | "idempotent_recovered"
    | "needs_manager_review"
    | "transient_retry";

export function classifySyncResponse(
    status: number,
    data: Record<string, any>
): SyncResponseClass {
    if (status >= 200 && status < 300) {
        if (!data.id || !data.invoice_number) return "transient_retry";
        return status === 200 || data.idempotent_replay === true
            ? "idempotent_recovered"
            : "confirmed";
    }
    if (status === 401 || status === 408 || status === 425 || status === 429 || status >= 500) {
        return "transient_retry";
    }
    return "needs_manager_review";
}

/**
 * Refusals that mean the sale can never sync normally: its shift has closed,
 * or its terminal's day was closed by a Z-Reading. The device hands such a
 * sale to the server (POST /late-sales/) for a manager to record or discard,
 * instead of keeping it stuck in local storage.
 */
export const HANDOVER_CODES = ["CASHIER_SHIFT_CLOSED", "TERMINAL_DAY_CLOSED"] as const;

export function shouldHandOver(status: number, data: Record<string, any>): boolean {
    return status === 409 && HANDOVER_CODES.includes(data?.code);
}

/** A sale stuck before hand-over existed, or whose hand-over failed: try again. */
export function awaitingHandOver(queued: { status?: string; lastErrorCode?: string | null }) {
    return queued.status === "needs_manager_review" &&
        HANDOVER_CODES.includes(queued.lastErrorCode as any);
}

type ShiftQueued = { cashierShiftId?: number | null; status?: string };

/**
 * Sales on this device that will still sync into the shift. Closing the shift
 * first would strand them, so it is blocked until they have synced.
 * Sales already in manager review failed for another reason and don't block.
 */
export function salesWaitingForShift<T extends ShiftQueued>(requests: T[], shiftId: number): T[] {
    return requests.filter((queued) =>
        queued.cashierShiftId === shiftId &&
        queued.status !== "needs_manager_review"
    );
}
