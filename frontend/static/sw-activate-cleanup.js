self.addEventListener('activate', (event) => {
	event.waitUntil(
		Promise.all([
			caches.delete('upscale-products'),
			caches.delete('upscale-auth-me')
		])
	);
});
