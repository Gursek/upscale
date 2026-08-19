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
