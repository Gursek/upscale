function fallbackUuid(cryptoApi: Crypto) {
    const bytes = cryptoApi.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, "0"));
    return [
        hex.slice(0, 4).join(""),
        hex.slice(4, 6).join(""),
        hex.slice(6, 8).join(""),
        hex.slice(8, 10).join(""),
        hex.slice(10, 16).join(""),
    ].join("-");
}

export function createCheckoutIdentity() {
    const cryptoApi = globalThis.crypto;
    if (!cryptoApi?.getRandomValues) {
        throw new Error("Secure transaction identity is unavailable on this device");
    }
    return {
        client_transaction_id: typeof cryptoApi.randomUUID === "function"
            ? cryptoApi.randomUUID()
            : fallbackUuid(cryptoApi),
        client_captured_at: new Date().toISOString(),
    };
}
