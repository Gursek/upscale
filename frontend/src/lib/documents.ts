import { apiFetch } from "$lib/api";

/**
 * Opens a printable page the API renders (invoice, void slip, return slip)
 * in a new tab. The tab is opened before the request so popup blockers allow it.
 */
export async function openPrintable(path: string, init?: RequestInit) {
    const popup = window.open("", "_blank");
    try {
        const response = await apiFetch(path, init);
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.error || "Unable to open the document");
        }
        const html = await response.text();
        if (!popup) throw new Error("Allow popups to print documents");
        popup.document.open();
        popup.document.write(html);
        popup.document.close();
    } catch (e) {
        popup?.close();
        throw e;
    }
}
