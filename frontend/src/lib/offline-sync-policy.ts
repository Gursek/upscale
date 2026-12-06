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
 * Refusals that mean the sale can never sync normally. The device hands such
 * a sale to the server's managers' inbox (POST /late-sales/), where a manager
 * records or discards it, instead of keeping it stuck in local storage. The
 * server re-checks every hand-over itself; it never takes the device's word.
 */
const CLOSURE_CODES = ["CASHIER_SHIFT_CLOSED", "TERMINAL_DAY_CLOSED"];
/** The server refused the sale itself: stock ran out, product removed, bad TIN... */
const REFUSED_CODES = ["SALE_REFUSED", "BUYER_TIN_INVALID", "DISCOUNT_BENEFICIARY_TIN_INVALID"];
export const HANDOVER_CODES = [...CLOSURE_CODES, ...REFUSED_CODES] as const;
/** How such refusals were recorded on devices before they carried a code. */
const UNCODED_REFUSALS = ["HTTP_400", "HTTP_404"];

export function shouldHandOver(status: number, data: Record<string, any>): boolean {
    const code = data?.code;
    if (CLOSURE_CODES.includes(code)) return status === 409;
    return (status === 400 || status === 404) && REFUSED_CODES.includes(code);
}

/** A sale stuck before hand-over existed, or whose hand-over failed: try again. */
export function awaitingHandOver(queued: { status?: string; lastErrorCode?: string | null }) {
    const code = queued.lastErrorCode ?? "";
    return queued.status === "needs_manager_review" &&
        ((HANDOVER_CODES as readonly string[]).includes(code) || UNCODED_REFUSALS.includes(code));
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
