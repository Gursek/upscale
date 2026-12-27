<script lang="ts">
	import '../app.css';
	import favicon from '$lib/assets/favicon.svg';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { API_BASE, apiJson, currentSessionContext, revokeCurrentSession, apiJsonShared } from '$lib/api';
	import {
		isNetworkFailure,
		readSnapshot,
		requestPersistentStorage,
		saveSnapshot
	} from '$lib/device-snapshot';
	import { drainOfflineQueue } from '$lib/offline-queue';
	// Registers its sign-out cleanup (saved picture links and cached pictures).
	import '$lib/product-images';
	import { auth, type User } from '$lib/stores/auth';
	import { canOpen, homePath } from '$lib/permissions';

	let { children } = $props();
	let ready = $state(false);
	const IDLE_TIMEOUT_MS = 8 * 60 * 60 * 1000;
	const PUBLIC_PATHS = ['/login', '/register', '/offline'];

	// Keep in-app navigation inside what this person may use. The server
	// enforces permissions; this only avoids showing pages that would 403.
	$effect(() => {
		const user = $auth;
		const path = page.url.pathname;
		if (!ready || !user || PUBLIC_PATHS.includes(path)) return;
		if (user.must_change_password && path !== '/account') {
			void goto('/account', { replaceState: true });
		} else if (!canOpen(user, path)) {
			void goto(homePath(user), { replaceState: true });
		}
	});

	onMount(() => {
		let idleTimer: ReturnType<typeof setTimeout>;

		async function logoutAndRedirect() {
			await revokeCurrentSession();
			auth.logout();
			await goto('/login', { replaceState: true });
		}

		function resetIdleTimer() {
			clearTimeout(idleTimer);
			if (localStorage.getItem('access_token')) {
				idleTimer = setTimeout(() => {
					void logoutAndRedirect();
				}, IDLE_TIMEOUT_MS);
			}
		}

		const updateOnline = () => {
			if (navigator.onLine) {
				void drainOfflineQueue(API_BASE, localStorage.getItem('access_token'));
			}
		};
		window.addEventListener('online', updateOnline);
		window.addEventListener('offline', updateOnline);
		window.addEventListener('mousemove', resetIdleTimer);
		window.addEventListener('keydown', resetIdleTimer);
		window.addEventListener('touchstart', resetIdleTimer);

		async function checkSession() {
			const publicPaths = ['/login', '/register', '/offline'];
			if (
				publicPaths.includes(page.url.pathname) ||
				page.url.pathname.startsWith('/login') ||
				page.url.pathname.startsWith('/register')
			) {
				ready = true;
				return;
			}

			const token = localStorage.getItem('access_token');
			if (!token) {
				await goto('/login', { replaceState: true });
				ready = true;
				return;
			}

			const context = currentSessionContext();
			let user: User;
			try {
				user = await apiJsonShared<User>('/auth/me');
				if (context) void saveSnapshot(context, 'user', user);
				void requestPersistentStorage();
			} catch (error) {
				// No network: carry on as the person this device last confirmed
				// for this same token. Anything else (expired, revoked) signs out.
				const offline = isNetworkFailure(error);
				const saved = offline && context ? await readSnapshot<User>(context, 'user') : null;
				if (offline && !saved) {
					// Keep the tokens: queued sales still need them to sync later.
					await goto('/offline', { replaceState: true });
					ready = true;
					return;
				}
				if (!saved) {
					auth.logout();
					await goto('/login', { replaceState: true });
					ready = true;
					return;
				}
				user = saved.data;
			}
			auth.login(user, token);
			const path = page.url.pathname;
			if (user.must_change_password && path !== '/account') {
				await goto('/account', { replaceState: true });
			} else if (!canOpen(user, path) || path === '/') {
				await goto(homePath(user), { replaceState: true });
			}
			ready = true;
		}

		// The build's service worker caches the app's own files so the POS can
		// open with no internet. It caches no API responses: those live in the
		// per-sign-in device snapshot, cleared at logout.
		if (!import.meta.env.DEV && 'serviceWorker' in navigator) {
			navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {});
		}

		void checkSession();
		resetIdleTimer();

		return () => {
			clearTimeout(idleTimer);
			window.removeEventListener('online', updateOnline);
			window.removeEventListener('offline', updateOnline);
			window.removeEventListener('mousemove', resetIdleTimer);
			window.removeEventListener('keydown', resetIdleTimer);
			window.removeEventListener('touchstart', resetIdleTimer);
		};
	});
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
	<link rel="manifest" href="/manifest.webmanifest" />
	<meta name="theme-color" content="#8B2635" />
</svelte:head>

{#if ready}
	{@render children()}
{:else}
	<div class="min-h-screen bg-muted/30 flex items-center justify-center px-4">
		<div class="rounded-2xl border bg-background p-6 text-center shadow-sm">
			<div class="mx-auto mb-3 size-8 animate-spin rounded-full border-2 border-primary border-t-transparent"></div>
			<p class="text-sm font-medium">Loading UpScale POS</p>
			<p class="mt-1 text-xs text-muted-foreground">Checking your secure session...</p>
		</div>
	</div>
{/if}
