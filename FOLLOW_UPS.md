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

- **Status:** Open — release gate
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
