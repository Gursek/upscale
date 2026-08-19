import assert from "node:assert/strict";
import test from "node:test";

import { createCheckoutIdentity } from "../src/lib/checkout-identity.ts";
import { classifySyncResponse } from "../src/lib/offline-sync-policy.ts";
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
