import { apiJson, currentSessionContext, onSharedReadsForgotten, onSignedOut } from "$lib/api";

type ImageLinks = Record<string, string>;

// The server's links last 5 minutes; reuse them for 4 so a page opened again
// soon after shows its pictures at once.
const REUSE_MS = 4 * 60 * 1000;
const linkCache = new Map<string, { at: number; links: Promise<ImageLinks> }>();
onSharedReadsForgotten(() => linkCache.clear());

export const PICTURE_CACHE = "upscale-product-pictures";
const SAVED_LINKS_KEY = "upscale-picture-links";

/**
 * The last links seen on this device, for this sign-in. Their tokens may
 * have expired, but the offline worker answers a picture it already holds by
 * file name alone, so a page can show cached pictures before fresh links
 * arrive. A link to a picture it doesn't hold just fails until replaced.
 */
function savedLinks(): ImageLinks {
    const context = currentSessionContext();
    if (!context) return {};
    try {
        const saved = JSON.parse(localStorage.getItem(SAVED_LINKS_KEY) ?? "null");
        if (saved?.organizationId === context.organizationId && saved?.membershipId === context.membershipId) {
            return saved.links ?? {};
        }
    } catch {
        // Unreadable: start again.
    }
    return {};
}

// Saved by picture file, not product: a product whose picture was replaced
// must not show the old one, even briefly.
function saveLinks(products: Record<string, any>[], links: ImageLinks) {
    const context = currentSessionContext();
    const byFile: ImageLinks = {};
    for (const product of products) {
        const url = links[String(product.id)];
        if (url && product.image_storage_path) byFile[product.image_storage_path] = url;
    }
    if (!context || Object.keys(byFile).length === 0) return;
    try {
        localStorage.setItem(SAVED_LINKS_KEY, JSON.stringify({
            ...context,
            links: { ...savedLinks(), ...byFile },
        }));
    } catch {
        // Storage full or blocked: pictures still load, just not early.
    }
}

/** Forget saved links and cached pictures at sign-out. */
function forgetPictures() {
    linkCache.clear();
    localStorage.removeItem(SAVED_LINKS_KEY);
    if (typeof caches !== "undefined") void caches.delete(PICTURE_CACHE).catch(() => {});
}
onSignedOut(forgetPictures);

/** Links saved from earlier visits for these products' current pictures. */
export function savedImageLinks(products: Record<string, any>[]): ImageLinks {
    const byFile = savedLinks();
    const links: ImageLinks = {};
    for (const product of products) {
        const url = product.image_storage_path && byFile[product.image_storage_path];
        if (url) links[String(product.id)] = url;
    }
    return links;
}

/** Ask for signed picture files with CORS, so the worker can cache them. */
export function pictureCrossOrigin(url: string | null | undefined): "anonymous" | undefined {
    return url && url.includes("/storage/v1/object/sign/") ? "anonymous" : undefined;
}

function branchOf(product: Record<string, any>): string | null {
    const url = product.image_access_url;
    if (!url) return null;
    return new URL(url, "http://local").searchParams.get("branch_id");
}

function branchImageLinks(branchId: string, includeArchived: boolean): Promise<ImageLinks> {
    const key = `${localStorage.getItem("access_token") ?? ""} ${branchId} ${includeArchived}`;
    const hit = linkCache.get(key);
    if (hit && Date.now() - hit.at < REUSE_MS) return hit.links;
    const links = apiJson<{ images: ImageLinks }>(
        `/products/image-urls?branch_id=${encodeURIComponent(branchId)}${includeArchived ? "&include_archived=1" : ""}`
    ).then((result) => result.images ?? {});
    linkCache.set(key, { at: Date.now(), links });
    links.catch(() => {
        if (linkCache.get(key)?.links === links) linkCache.delete(key);
    });
    return links;
}

/**
 * Links for the pictures of these products: {product id: url}. One request
 * per branch signs every picture in it, instead of one request per picture.
 */
export async function productImageLinks(
    products: Record<string, any>[],
    { includeArchived = false } = {}
): Promise<ImageLinks> {
    const branches = new Set<string>();
    for (const product of products) {
        if (product.image_storage_path && product.image_access_url) {
            const branch = branchOf(product);
            if (branch) branches.add(branch);
        }
    }
    const found: ImageLinks = {};
    await Promise.all([...branches].map(async (branch) => {
        try {
            Object.assign(found, await branchImageLinks(branch, includeArchived));
        } catch {
            // No pictures (offline, say): the products still show.
        }
    }));
    saveLinks(products, found);
    return found;
}

/** These products with their picture links filled in from ``links``. */
export function withImageLinks<T extends Record<string, any>>(products: T[], links: ImageLinks): T[] {
    return products.map((product) =>
        product.image_storage_path && product.image_access_url
            ? { ...product, image_url: links[String(product.id)] ?? product.image_url ?? null }
            : product
    );
}
