# UpScale Follow-up Register

## INFRA-001 — Allowlist the migration target project

- **Status:** Completed 2026-08-16
- **Trigger to unblock:** Separate Supabase staging project is provisioned and
  its project reference is available.
- **Reason:** Supavisor session-pooler hostnames can be shared by multiple
  Supabase projects. Host-only logging does not reliably distinguish production
  from staging.
- **Required change:** Add an explicit, environment-specific project-reference
  allowlist to `backend/scripts/run_migrations.py`. Before invoking
  Flask-Migrate, derive the non-secret project identifier from the configured
  Supabase connection, compare it with the expected allowlisted identifier, and
  refuse migration on missing, unparseable, or mismatched values.
- **Acceptance criteria:**
  1. Production and staging configure different expected project references.
  2. A matching target permits migration after logging a credential-free target
     description.
  3. A production/staging mismatch exits non-zero before `flask db upgrade`.
  4. Logs never contain the database password or complete connection URL.
  5. Automated tests cover direct Supabase URLs, session-pooler URLs, missing
     allowlists, and mismatches.
- **Do not implement before:** Staging exists and both intended project
  references can be verified independently.

Implementation: `backend/scripts/run_migrations.py` now requires
`MIGRATION_ALLOWED_PROJECT_REF`, extracts the target reference from direct or
Supavisor connection details, refuses mismatches and transaction-pooler port
6543, and logs only the credential-free host and project reference. Tests cover
direct/session URLs, missing allowlists, mismatches, and the port guard.

## DATA-001 — Block branch creation until Z-reading uniqueness is branch-aware

- **Status:** Completed 2026-12-06 — uniqueness is per terminal (stricter than per branch)
- **Resolution:** Migration `b3e8f1a5c7d2` (PR #26) replaced
  `uq_z_reading_user_business_date` with `uq_z_reading_terminal_business_date`
  (terminal + business date). A terminal belongs to exactly one branch, so two
  branches in one organization can each close the same business date, while a
  second Z for the same terminal and date stays rejected. Rows that predate
  terminals keep a partial legacy index. Counters, accumulated totals, reprint
  and post-Z locking use the same terminal boundary. Branch creation is still
  not exposed in the API or UI; that is now a product decision, not blocked here.
- **Trigger:** Before any branch-creation API/UI is exposed, or before a second
  branch can be activated in an organization.
- **Reason:** The legacy database constraint
  `uq_z_reading_user_business_date` is keyed by `user_id + business_date`.
  Multi-branch owners could therefore collide when two branches generate a
  Z-reading for the same business date, even though runtime queries are already
  organization/branch scoped.
- **Required change:** Replace the legacy uniqueness boundary with a
  branch-aware constraint (at minimum `organization_id + branch_id +
  business_date`) and verify Z counters and accumulated totals are independently
  maintained per registered branch/terminal policy selected in Phase 3.
- **Acceptance criteria:**
  1. Two branches in one organization can each generate exactly one Z-reading
     for the same business date.
  2. A duplicate Z-reading within the same branch remains rejected under
     concurrency.
  3. Z-reading lookup, reprint, counters, accumulated totals, and end-of-day
     locking all use the same branch boundary.
  4. Migration tests cover existing rows and fail on cross-branch ambiguity
     instead of silently discarding or merging readings.
- **Release rule:** No branch-creation feature may ship while this item is open.

## OFFLINE-001 — Bind queued sales to their original cashier shift

- **Status:** Completed 2026-12-06 — deployed (PR #20, #30, #31); post-deploy
  two-session regression test still to be run on the live site
- **Reason:** A queued sale currently carries only its terminal and branch. If
  its original shift closes and another shift opens on the same terminal, the
  replay can be assigned to the replacement shift and presented as a clean
  synchronization.
- **Required change:** Require the exact original `cashier_shift_id`, preserve a
  client transaction UUID and capture timestamp, reject an unaccepted replay
  against a closed shift, and make retries idempotent.
- **Local implementation:** New checkout payloads and IndexedDB records retain
  the exact shift, UUID, capture time, organization, and membership. Queue
  replay distinguishes confirmation, idempotent recovery, manager review, and
  transient retry. Cross-membership queue draining is blocked, and legacy
  unbound records are never automatically reassigned.
- **Release rule:** Offline checkout must not be used for live sales until the
  two-session regression test passes after deployment.

## SHIFT-001 — Preserve close snapshots and record post-close adjustments

- **Status:** Completed 2026-12-06 — deployed; late offline sales (PR #30) use
  the same append-only adjustments
- **Reason:** `expected_cash` and `cash_variance` are stored at shift closure,
  but a later void changes active sales without reconciling those stored
  figures. Production shift 12 demonstrated the resulting drift.
- **Required change:** Keep close figures immutable and create append-only,
  tenant-bound reconciliation records for post-close financial mutations.
  Reports must distinguish at-close figures from reconciled figures.
- **Local implementation:** Post-close voids append a single source-keyed cash
  adjustment in the same database transaction. Shift API responses expose the
  immutable at-close figures, adjustment total, and reconciled figures without
  rewriting the close snapshot.

## RELEASE-001 — Coordinate the strict checkout-contract deployment

- **Status:** Completed 2026-12-06
- **Resolution:** The deployed frontend has sent all three identity fields since
  the rollout; Supabase shows no invoice without `client_transaction_id` after
  August 2026, and there are no live users yet. The compatibility path and the
  `CHECKOUT_CONTRACT_MODE` setting were removed, so every checkout uses the
  strict contract and a request without the full identity is refused with
  HTTP 400. The Render `CHECKOUT_CONTRACT_MODE` variable is no longer read.
- **Reason:** Render and Vercel deploy independently. The strict backend now
  requires `cashier_shift_id`, `client_transaction_id`, and
  `client_captured_at`; the currently deployed frontend does not send them. A
  backend-first deployment would reject every checkout with HTTP 400.
- **Local implementation:** A temporary, explicitly configured checkout-contract
  mode (`compat` / `strict`) before rollout. In `compat`, requests containing
  all three identity fields use the strict exact-shift path; requests containing
  none use the audited legacy path; partially populated requests fail. Deploy
  the migrated backend in `compat`, deploy and verify the frontend, confirm
  legacy-contract use has stopped, then switch the backend to `strict` and
  remove the compatibility path in a follow-up change. Each legacy-path request
  emits a warning containing the exact query token
  `checkout_contract_legacy_used` plus organization, membership, and user IDs;
  no sale, customer, or credential data is logged.
- **Release rule:** The backend contract, frontend queue payload, migration,
  and differentiated sync UI must ship as one coordinated release. Do not
  rely on Render/Vercel completion order from the same Git push, and do not
  leave compatibility mode enabled after the coordinated cutover.

## UX-001 — Actively notify managers about permanent queue failures

- **Status:** Completed 2026-12-06 — on-screen only, by decision (no email or push)
- **Resolution:** The server's late-sales table is the managers' inbox. A
  device now hands over every permanently refused sale, not only closed-shift
  and closed-day ones: refusals the server reproduces itself (stock ran out,
  product removed, malformed TIN) are stored as `SALE_REFUSED` with the
  server's own message (`refusal_detail`, migration `d7f9b1c3e5a8`). Managers
  see them on the dashboard, in Cashier Shifts, and in the notifications bell
  in the navigation bar, from any device, and record or discard each one.
  Still device-only: a sale whose cashier lost access or whose shift does
  not belong to them (the server refuses the hand-over); the bell shows these
  on that device.
- **Reason:** The current implementation can persist a local "needs sync
  attention" state, but there is no server-side manager inbox, push
  notification, email, or other active escalation channel.
- **Required change:** Add an organization/branch-scoped manager alert once a
  durable server-side notification channel exists. Until then, the UI must say
  that manager review is required without implying a manager has been
  notified.
