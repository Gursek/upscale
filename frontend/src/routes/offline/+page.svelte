<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { subscribeQueuedRequests, type QueuedRequest } from '$lib/offline-queue';
	import { onMount } from 'svelte';
	import { CloudOff } from 'lucide-svelte';

	let queuedSales = $state<QueuedRequest[]>([]);
	let managerReviewSaleCount = $derived(
		queuedSales.filter((queued) => queued.status === 'needs_manager_review').length
	);
	let transientRetrySaleCount = $derived(
		queuedSales.filter((queued) => queued.status === 'transient_retry').length
	);
	let pendingSaleCount = $derived(
		queuedSales.filter((queued) => queued.status === 'pending_sync').length
	);

	onMount(() => {
		return subscribeQueuedRequests((requests) => queuedSales = requests);
	});
</script>

<svelte:head>
	<title>Offline sales · UpScale POS</title>
</svelte:head>

<main class="min-h-screen bg-muted/30 px-4 py-8">
	<section class="mx-auto flex max-w-md flex-col items-center rounded-2xl border bg-background p-6 text-center shadow-sm">
		<div class="mb-4 rounded-full bg-amber-500/10 p-4 text-amber-700">
			<CloudOff class="size-8" />
		</div>
		<h1 class="text-xl font-semibold">You are offline.</h1>
		<p class="mt-2 text-sm text-muted-foreground">
			This device has no saved copy of the POS for your sign-in yet. Connect once and open the POS; after that it opens without internet.
		</p>
		{#if queuedSales.length > 0}
			<div class="mt-3 w-full rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-left text-xs text-amber-900" role="status">
				<p class="font-semibold">
					{queuedSales.length} unconfirmed sale{queuedSales.length === 1 ? '' : 's'} on this device
				</p>
				<p class="mt-1">
					These are saved locally, are not completed invoices, and have no invoice numbers or printable receipts.
				</p>
				{#if managerReviewSaleCount > 0}
					<p class="mt-2 font-semibold text-red-800" role="alert">
						{managerReviewSaleCount} require{managerReviewSaleCount === 1 ? 's' : ''} manager review and will not retry automatically.
					</p>
				{/if}
				{#if transientRetrySaleCount > 0}
					<p class="mt-1 font-medium">
						{transientRetrySaleCount} will retry after the connection or server recovers.
					</p>
				{/if}
				{#if pendingSaleCount > 0}
					<p class="mt-1 font-medium">{pendingSaleCount} have not reached the server yet.</p>
				{/if}
				<ul class="mt-3 space-y-2" aria-label="Unconfirmed sales">
					{#each queuedSales as queued}
						<li class="rounded-md border border-amber-900/15 bg-background/70 p-2">
							<p class="font-semibold">
								{queued.status === 'needs_manager_review'
									? 'Manager review required'
									: queued.status === 'transient_retry'
										? 'Transient failure — retry pending'
										: 'Pending first sync'}
							</p>
							<p>Captured {new Date(queued.timestamp).toLocaleString()} · Original shift {queued.cashierShiftId ?? 'unknown'}</p>
							{#if queued.lastError}<p class="mt-1">{queued.lastError}</p>{/if}
							{#if queued.lastErrorCode}<p class="mt-1 font-mono text-[10px]">{queued.lastErrorCode}</p>{/if}
						</li>
					{/each}
				</ul>
			</div>
		{:else}
			<p class="mt-3 rounded-full bg-muted px-3 py-1 text-xs text-muted-foreground" role="status">
				No sales are waiting to sync on this device.
			</p>
		{/if}
		<Button class="mt-5" onclick={() => window.location.assign('/pos')}>Try again</Button>
	</section>
</main>
