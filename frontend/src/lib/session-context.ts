export type SessionContext = {
    organizationId: number;
    membershipId: number;
};

export function sessionContextFromToken(token: string | null): SessionContext | null {
    if (!token) return null;
    try {
        const payloadPart = token.split(".")[1];
        if (!payloadPart) return null;
        const padded = payloadPart.replace(/-/g, "+").replace(/_/g, "/")
            .padEnd(Math.ceil(payloadPart.length / 4) * 4, "=");
        const payload = JSON.parse(atob(padded));
        const organizationId = Number(payload.organization_id);
        const membershipId = Number(payload.membership_id);
        if (!Number.isInteger(organizationId) || !Number.isInteger(membershipId)) {
            return null;
        }
        return { organizationId, membershipId };
    } catch {
        return null;
    }
}

export function belongsToSessionContext(
    value: { organizationId?: number | null; membershipId?: number | null },
    context: SessionContext
) {
    return value.organizationId === context.organizationId &&
        value.membershipId === context.membershipId;
}
