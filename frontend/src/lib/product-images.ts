import { apiJson } from "$lib/api";


export async function resolveProductImageUrls<T extends Record<string, any>>(
    products: T[]
): Promise<T[]> {
    return Promise.all(products.map(async (product) => {
        if (!product.image_storage_path || !product.image_access_url) return product;
        try {
            const resolved = await apiJson<{ image_url: string }>(product.image_access_url);
            return { ...product, image_url: resolved.image_url };
        } catch {
            return { ...product, image_url: null };
        }
    }));
}
