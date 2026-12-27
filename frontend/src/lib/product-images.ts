import { apiJson, onSharedReadsForgotten } from "$lib/api";

type ImageLinks = Record<string, string>;

// The server's links last 5 minutes; reuse them for 4 so a page opened again
// soon after shows its pictures at once.
const REUSE_MS = 4 * 60 * 1000;
const linkCache = new Map<string, { at: number; links: Promise<ImageLinks> }>();
onSharedReadsForgotten(() => linkCache.clear());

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
