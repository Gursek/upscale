import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';
import tailwindcss from '@tailwindcss/vite';
import { VitePWA } from 'vite-plugin-pwa';

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			adapter: adapter({
				pages: 'build',
				assets: 'build',
				fallback: 'index.html',
				precompress: false
			})
		}),
		VitePWA({
			registerType: 'autoUpdate',
			manifest: false,
			includeAssets: ['manifest.webmanifest', 'pwa-192.png', 'pwa-512.png'],
			workbox: {
				importScripts: ['/sw-activate-cleanup.js'],
				navigateFallback: '/index.html',
				globPatterns: ['**/*.{html,js,css,woff,woff2,ttf,otf,png,svg}'],
				// adapter-static writes index.html after this list is built, so
				// the glob never sees it. Every page navigation is answered with
				// it offline; a per-build revision makes each deploy re-fetch it.
				additionalManifestEntries: [{ url: 'index.html', revision: String(Date.now()) }],
				runtimeCaching: [
					{
						// Product pictures. Every page load gets a fresh signed link
						// (same file, new ?token=), so the browser's own cache never
						// hits. Look pictures up by file alone: an uploaded file never
						// changes, since a new picture always gets a new file name.
						// Only successful responses are kept, so an expired or
						// refused link is never cached. Cleared at sign-out.
						// Pictures come from Supabase, another site: Workbox only
						// applies a pattern to another site's addresses if it
						// matches from the start, so this one must name the scheme.
						urlPattern: /^https?:\/\/[^/]+\/storage\/v1\/object\/sign\//,
						handler: 'CacheFirst',
						options: {
							cacheName: 'upscale-product-pictures',
							matchOptions: { ignoreSearch: true },
							cacheableResponse: { statuses: [200] },
							expiration: { maxEntries: 500, maxAgeSeconds: 60 * 60 * 24 * 30 }
						}
					}
				]
			}
		})
	]
});
