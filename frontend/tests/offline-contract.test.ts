import assert from "node:assert/strict";
import test from "node:test";

import { createCheckoutIdentity } from "../src/lib/checkout-identity.ts";
import {
    awaitingHandOver,
    classifySyncResponse,
    salesWaitingForShift,
    shouldHandOver,
} from "../src/lib/offline-sync-policy.ts";
import {
    SNAPSHOT_MAX_AGE_MS,
    isNetworkFailure,
    snapshotKey,
    usableSnapshot,
} from "../src/lib/device-snapshot.ts";
import {
    belongsToSessionContext,
    sessionContextFromToken,
} from "../src/lib/session-context.ts";


function unsignedToken(payload: Record<string, unknown>) {
    const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
    return `${encode({ alg: "none" })}.${encode(payload)}.`;
}


test("checkout identity is a UUID with a timezone-aware capture timestamp", () => {
    const identity = createCheckoutIdentity();
    assert.match(
        identity.client_transaction_id,
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
    );
    assert.ok(identity.client_captured_at.endsWith("Z"));
    assert.ok(Number.isFinite(Date.parse(identity.client_captured_at)));
});


test("queue context is read from scoped JWT claims", () => {
    const token = unsignedToken({ organization_id: 41, membership_id: 72 });
    assert.deepEqual(sessionContextFromToken(token), {
        organizationId: 41,
        membershipId: 72,
    });
    assert.equal(sessionContextFromToken(unsignedToken({ organization_id: 41 })), null);
    assert.equal(sessionContextFromToken("not-a-jwt"), null);
    assert.equal(
        belongsToSessionContext(
            { organizationId: 41, membershipId: 72 },
            { organizationId: 41, membershipId: 72 }
        ),
        true
    );
    assert.equal(
        belongsToSessionContext(
            { organizationId: 41, membershipId: 73 },
            { organizationId: 41, membershipId: 72 }
        ),
        false
    );
    assert.equal(
        belongsToSessionContext(
            { organizationId: 99, membershipId: 72 },
            { organizationId: 41, membershipId: 72 }
        ),
        false
    );
});


test("sync responses have distinct confirmed, recovered, review, and retry states", () => {
    const invoice = { id: 9, invoice_number: "000009" };
    assert.equal(classifySyncResponse(201, invoice), "confirmed");
    assert.equal(
        classifySyncResponse(200, { ...invoice, idempotent_replay: true }),
        "idempotent_recovered"
    );
    assert.equal(classifySyncResponse(409, { code: "CASHIER_SHIFT_CLOSED" }), "needs_manager_review");
    assert.equal(classifySyncResponse(409, { code: "IDENTITY_CONFLICT" }), "needs_manager_review");
    assert.equal(classifySyncResponse(400, { code: "CASHIER_SHIFT_ID_REQUIRED" }), "needs_manager_review");
    assert.equal(classifySyncResponse(404, {}), "needs_manager_review");
    assert.equal(classifySyncResponse(429, {}), "transient_retry");
    assert.equal(classifySyncResponse(503, {}), "transient_retry");
    assert.equal(classifySyncResponse(201, {}), "transient_retry");
});


test("closed-shift, closed-day and refused sales are handed to managers", () => {
    assert.equal(shouldHandOver(409, { code: "CASHIER_SHIFT_CLOSED" }), true);
    assert.equal(shouldHandOver(409, { code: "TERMINAL_DAY_CLOSED" }), true);
    assert.equal(shouldHandOver(409, { code: "IDENTITY_CONFLICT" }), false);
    assert.equal(shouldHandOver(400, { code: "CASHIER_SHIFT_CLOSED" }), false);
    assert.equal(shouldHandOver(400, { code: "SALE_REFUSED" }), true);
    assert.equal(shouldHandOver(404, { code: "SALE_REFUSED" }), true);
    assert.equal(shouldHandOver(400, { code: "BUYER_TIN_INVALID" }), true);
    assert.equal(shouldHandOver(403, { code: "SALE_REFUSED" }), false);
    assert.equal(shouldHandOver(400, { code: "CASHIER_SHIFT_ID_REQUIRED" }), false);
    assert.equal(
        awaitingHandOver({ status: "needs_manager_review", lastErrorCode: "CASHIER_SHIFT_CLOSED" }),
        true
    );
    // Refused before refusals carried a code: offered once more; the server decides.
    assert.equal(
        awaitingHandOver({ status: "needs_manager_review", lastErrorCode: "HTTP_400" }),
        true
    );
    assert.equal(
        awaitingHandOver({ status: "needs_manager_review", lastErrorCode: "CASHIER_SHIFT_NOT_FOUND" }),
        false
    );
    assert.equal(
        awaitingHandOver({ status: "transient_retry", lastErrorCode: "CASHIER_SHIFT_CLOSED" }),
        false
    );
});


test("a shift can't close while its sales still wait to sync on this device", () => {
    const queue = [
        { id: 1, cashierShiftId: 7, status: "pending_sync" },
        { id: 2, cashierShiftId: 7, status: "transient_retry" },
        { id: 3, cashierShiftId: 7, status: "needs_manager_review" },
        { id: 4, cashierShiftId: 8, status: "pending_sync" },
    ];
    assert.deepEqual(salesWaitingForShift(queue, 7).map((q) => q.id), [1, 2]);
    assert.deepEqual(salesWaitingForShift(queue, 9), []);
});


test("a saved copy is only used by the sign-in that saved it, while it is fresh", () => {
    const me = { organizationId: 41, membershipId: 72 };
    const now = Date.UTC(2026, 11, 6, 9, 0);
    const record = {
        key: snapshotKey(me, "user"),
        organizationId: 41,
        membershipId: 72,
        savedAt: now - 60_000,
        data: { display_name: "Ana" },
    };
    assert.deepEqual(usableSnapshot(record, me, now), { data: { display_name: "Ana" }, savedAt: now - 60_000 });
    assert.equal(usableSnapshot(record, { organizationId: 41, membershipId: 73 }, now), null);
    assert.equal(usableSnapshot(record, { organizationId: 42, membershipId: 72 }, now), null);
    assert.equal(usableSnapshot({ ...record, savedAt: now - SNAPSHOT_MAX_AGE_MS - 1 }, me, now), null);
    assert.equal(usableSnapshot({ ...record, savedAt: now + 3_600_000 }, me, now), null);
    assert.equal(usableSnapshot(undefined, me, now), null);
});


test("only an unreachable server counts as offline", () => {
    assert.equal(isNetworkFailure(new TypeError("Failed to fetch")), true);
    assert.equal(isNetworkFailure(new Error("Token has expired")), false);
});
