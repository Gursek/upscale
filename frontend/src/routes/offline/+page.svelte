<script lang="ts">
	import { goto } from '$app/navigation';
	import { Button } from '$lib/components/ui/button';
	import { subscribeQueuedRequests, type QueuedRequest } from '$lib/offline-queue';
	import { onMount } from 'svelte';
	import { CloudOff } from 'lucide-svelte';

	let queuedSales = $state<QueuedRequest[]>([]);
	let failedQueuedSaleCount = $derived(
		queuedSales.filter((queued) => queued.status === 'sync_failed').length
	);

	onMount(() => {
		return subscribeQueuedRequests((requests) => queuedSales = requests);
	});
</script>

<svelte:head>
	<title>Offline | UpScale POS</title>
</svelte:head>

<main class="min-h-screen bg-muted/30 px-4 py-8">
	<section class="mx-auto flex max-w-md flex-col items-center rounded-2xl border bg-background p-6 text-center shadow-sm">
		<div class="mb-4 rounded-full bg-amber-500/10 p-4 text-amber-700">
			<CloudOff class="size-8" />
		</div>
		<h1 class="text-xl font-semibold">You are offline.</h1>
		<p class="mt-2 text-sm text-muted-foreground">
			Authenticated product data is not cached. Reconnect before starting another sale.
		</p>
		{#if queuedSales.length > 0}
			<div class="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800" role="status">
				<p class="font-semibold">
					{queuedSales.length} sale{queuedSales.length === 1 ? '' : 's'} pending sync
				</p>
				<p class="mt-1">
					These are saved locally, are not completed invoices, and have no invoice numbers or printable receipts.
				</p>
				{#if failedQueuedSaleCount > 0}
					<p class="mt-1 font-medium">
						{failedQueuedSaleCount} need{failedQueuedSaleCount === 1 ? 's' : ''} sync attention after reconnecting.
					</p>
				{/if}
			</div>
		{:else}
			<p class="mt-3 rounded-full bg-muted px-3 py-1 text-xs text-muted-foreground" role="status">
				No sales are waiting to sync on this device.
			</p>
		{/if}
		<Button class="mt-5" onclick={() => goto('/pos')}>Return to POS</Button>
	</section>
</main>
