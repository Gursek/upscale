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
				additionalManifestEntries: [{ url: 'index.html', revision: String(Date.now()) }]
			}
		})
	]
});
