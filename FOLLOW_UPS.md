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
