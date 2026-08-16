# UpScale Backup, Restore, and Staging Runbook

## Scope and current status

This runbook covers the repository-side procedure for backing up the current
Supabase PostgreSQL database, proving that the backup can be restored, and
connecting a separate Render/Vercel staging deployment to an isolated Supabase
project.

The dated evidence sections below record the production logical backup,
throwaway restore verification, and isolated staging setup completed on
2026-08-16. Do not run any restore, truncation, or migration against the
production database.

Current deployment topology:

- Vercel hosts the static frontend.
- Render hosts the persistent Flask/Gunicorn backend.
- Supabase hosts PostgreSQL and the `product-images` Storage bucket.
- Render does not host the current database, so the database backup/restore is
  performed through Supabase or PostgreSQL tooling, not through a Render disk
  snapshot.

## Required isolation

Create independent staging resources before connecting the application:

| Setting | Production | Staging requirement |
| --- | --- | --- |
| `DATABASE_URL` | Production Supabase database | Staging Supabase database only |
| `SUPABASE_URL` | Production project | Staging project only |
| `SUPABASE_SERVICE_ROLE_KEY` | Production project key | New staging project key |
| `SUPABASE_STORAGE_BUCKET` | `product-images` | Separate staging bucket/project |
| `SECRET_KEY` | Production secret | New unrelated staging secret |
| `JWT_SECRET_KEY` | Production secret | New unrelated staging secret |
| `CORS_ORIGINS` | Production frontend | Staging frontend origin only |
| `VITE_API_BASE_URL` | Production API | Staging Render API only |
| SMTP settings | Production mail | Disabled or sandbox mail account |
| Scale ingest settings | Production device | Unset or staging-only device/secret |

Use the Supabase direct connection for migrations, `pg_dump`, and restores when
the operator network supports it. Otherwise use the Supavisor **session pooler**
on port 5432. Do not use the transaction pooler on port 6543 for these jobs.

Never store connection strings, service-role keys, dumps, or restored customer
data in this repository. Use a restricted temporary directory or an encrypted
backup location outside the working tree.

## Option A: Supabase restore to a new project

For a paid Supabase project with physical backups enabled, the preferred restore
test is **Database Backups → Restore to a New Project** in the source project's
dashboard.

1. Select a known production backup or PITR timestamp.
2. Restore it into a newly created project with a clearly non-production name.
3. Do not attach Vercel, Render, SMTP, scale devices, webhooks, or other external
   integrations yet.
4. Record the source backup timestamp, new project reference, operator, start
   time, completion time, and any provider warnings.
5. Verify the restore using the checks below.
6. Sanitize the restored application data before allowing application access.

Supabase's project clone is database-only. Storage objects/settings, API keys,
Auth settings, Edge Functions, Realtime settings, and other project-level
configuration require separate staging setup. Disable copied database extensions
or jobs that can call external systems before enabling access.

## Option B: Logical backup and restore

Use this path when provider cloning is unavailable or when a portable logical
backup is required. The commands follow Supabase's current CLI restore workflow.
The Supabase CLI and Docker Desktop are required for `supabase db dump`; `psql`
is required for restore.

### Homebrew `pg_dump` fallback used on this workstation

On 2026-08-16, the production project was still on the Supabase Free plan, so
managed backups and restore-to-new-project were unavailable. The Supabase CLI
and Docker were also not installed. The approved equivalent logical-backup path
used Homebrew `libpq` instead:

```bash
brew install libpq
export PATH="/opt/homebrew/opt/libpq/bin:$PATH"
pg_dump --version
```

Homebrew installs `libpq` keg-only, so use the explicit binary path or the
temporary `PATH` above; do not modify a user's shell profile just for this
procedure. The installed `pg_dump` was PostgreSQL 18.6 and the server reported
PostgreSQL 17.6, which is a supported client/server direction.

The Supabase direct database hostname for this project published only IPv6, and
the operator workstation had no IPv6 route. Therefore the backup used the
Supavisor **session pooler on port 5432**, as allowed by this runbook's IPv4
fallback guidance. Never substitute the transaction pooler on port 6543 for
`pg_dump` or restore operations.

For the current application, the backup was intentionally scoped to the
`public` application schema. Supabase-managed roles, Auth, Storage objects, and
other project-level configuration are outside this archive and must be handled
separately when required:

```bash
umask 077
UPSCALE_BACKUP_DIR="$(mktemp -d -t upscale-backup.XXXXXX)"
export UPSCALE_BACKUP_DIR

/opt/homebrew/opt/libpq/bin/pg_dump \
  --dbname "$UPSCALE_PROD_DB_URL" \
  --format=custom \
  --compress=9 \
  --no-owner \
  --no-privileges \
  --schema=public \
  --file "$UPSCALE_BACKUP_DIR/upscale-production-public.dump"

chmod 600 "$UPSCALE_BACKUP_DIR/upscale-production-public.dump"
/opt/homebrew/opt/libpq/bin/pg_restore \
  --list "$UPSCALE_BACKUP_DIR/upscale-production-public.dump"
```

Here `UPSCALE_PROD_DB_URL` must be the session-pooler connection string from the
Supabase **Connect** panel with port 5432. Keep it only in the current process;
do not save it in the repository or shell history.

Backup evidence recorded on 2026-08-16:

- artifact: `backups/upscale-production-public.dump` in the repository-local,
  Git-ignored `backups/` directory with directory mode 0700 and file mode 0600;
- size: 109,012 bytes;
- SHA-256: `368f8d2e33d2d5133d7e534952561e0e9ff7d7e1b961ed3865c791522fad2ed0`;
- archive validation: `pg_restore --list` succeeded with 117 catalog entries;
- restore verification: completed on 2026-08-16 against a throwaway local
  PostgreSQL 17 cluster bound only to a private Unix socket. The restore used
  `--single-transaction`, `--exit-on-error`, `--no-owner`, and
  `--no-privileges` and completed without errors;
- source/restored row counts matched for all 11 application tables in the
  verification query: `users` 15, `products` 28, `suppliers` 1, `invoices` 35,
  `invoice_items` 49, `audit_log` 241, `e_journal` 57, `x_readings` 7,
  `z_readings` 4, `token_blocklist` 22, and `scale_readings` 2,315;
- source revision, restored revision, repository migration head, and
  Flask-Migrate `db current` all matched `c6e8f1a2b4d7`;
- synthetic restore-only smoke test: registration returned 201, login returned
  200, and authenticated `/api/auth/me` returned 200. The synthetic user and
  its audit rows were removed afterward, restoring the original counts;
- isolation: the verification cluster had an empty `listen_addresses` setting,
  used a mode-0700 Unix-socket directory, rejected host authentication, and was
  stopped after verification. The smoke-test process explicitly used the local
  database URI and disabled production Supabase Storage and SMTP settings. It
  was never connected to Render, Vercel, or a production device.

### 1. Prepare a protected backup location

Run this outside the repository:

```bash
umask 077
UPSCALE_BACKUP_DIR="$(mktemp -d -t upscale-backup.XXXXXX)"
export UPSCALE_BACKUP_DIR
```

Set the connection strings only for the current shell. Copy the direct or
session-pooler URLs from each Supabase project's **Connect** panel:

```bash
export UPSCALE_PROD_DB_URL='postgresql://<production-connection-string>'
export UPSCALE_STAGE_DB_URL='postgresql://<staging-connection-string>'
```

Before continuing, visually confirm that the two hostnames/project references
are different.

### 2. Create the production logical backup

```bash
supabase db dump --db-url "$UPSCALE_PROD_DB_URL" -f "$UPSCALE_BACKUP_DIR/roles.sql" --role-only
supabase db dump --db-url "$UPSCALE_PROD_DB_URL" -f "$UPSCALE_BACKUP_DIR/schema.sql"
supabase db dump --db-url "$UPSCALE_PROD_DB_URL" -f "$UPSCALE_BACKUP_DIR/data.sql" --use-copy --data-only -x "storage.buckets_vectors" -x "storage.vector_indexes"
```

Record file sizes and checksums without printing database contents:

```bash
wc -c "$UPSCALE_BACKUP_DIR/roles.sql" "$UPSCALE_BACKUP_DIR/schema.sql" "$UPSCALE_BACKUP_DIR/data.sql"
shasum -a 256 "$UPSCALE_BACKUP_DIR/roles.sql" "$UPSCALE_BACKUP_DIR/schema.sql" "$UPSCALE_BACKUP_DIR/data.sql"
```

A successful backup has three non-empty files, all commands exit with status 0,
and the checksums are stored in the restricted backup record.

### 3. Restore only to the isolated staging project

The target should be a new project with no application traffic. Enable any
non-default extensions used by production before the restore.

```bash
psql \
  --single-transaction \
  --variable ON_ERROR_STOP=1 \
  --file "$UPSCALE_BACKUP_DIR/roles.sql" \
  --file "$UPSCALE_BACKUP_DIR/schema.sql" \
  --command 'SET session_replication_role = replica' \
  --file "$UPSCALE_BACKUP_DIR/data.sql" \
  --dbname "$UPSCALE_STAGE_DB_URL"
```

The command must exit with status 0. Do not ignore arbitrary errors. Supabase
documents a small set of provider-role ownership/grant errors that may require
editing the generated role/schema files; compare any such error with the
official troubleshooting section before proceeding.

## Restore verification before sanitization

Run the following against production and the isolated restore, save the output,
and compare it. Do not paste customer rows or secret values into tickets or the
repository.

```sql
SELECT 'users' AS table_name, count(*) FROM public.users
UNION ALL SELECT 'products', count(*) FROM public.products
UNION ALL SELECT 'suppliers', count(*) FROM public.suppliers
UNION ALL SELECT 'invoices', count(*) FROM public.invoices
UNION ALL SELECT 'invoice_items', count(*) FROM public.invoice_items
UNION ALL SELECT 'audit_log', count(*) FROM public.audit_log
UNION ALL SELECT 'e_journal', count(*) FROM public.e_journal
UNION ALL SELECT 'x_readings', count(*) FROM public.x_readings
UNION ALL SELECT 'z_readings', count(*) FROM public.z_readings
UNION ALL SELECT 'token_blocklist', count(*) FROM public.token_blocklist
UNION ALL SELECT 'scale_readings', count(*) FROM public.scale_readings
ORDER BY table_name;
```

Also verify:

```sql
SELECT version_num FROM public.alembic_version;
```

The 2026-08-16 backup starts at `c6e8f1a2b4d7`; the current repository head is
`f2c4e6a8b0d1`. From a Render staging shell or a local backend shell configured
with the staging environment, verify:

```bash
flask --app app:create_app db heads
flask --app app:create_app db current
```

Both should identify the same head before application smoke testing. A
successful database restore means:

- schema and application-table row counts match the source backup;
- the Alembic revision matches the repository head;
- required primary, foreign-key, invoice-number, and Z-reading uniqueness
  constraints exist;
- no `psql` statement failed; and
- the database is still isolated from all application and external traffic.

The `/api/health` endpoint alone is not restore proof because it does not query
the database.

## Mandatory staging sanitization

The database contains credentials and regulated or identifying data, including
password hashes, seller/TIN and machine details, buyer details, statutory
discount IDs, receipt snapshots, audit snapshots, IP/device data, password-reset
state, and scale readings. Product `image_url` values may also point to the
production Storage project.

There is no reviewed selective-anonymization or staging seed script in this
repository. Until one exists, the approved safe seed is **schema plus entirely
synthetic application data**.

After the restore comparison is recorded, confirm the staging project reference
again and purge all application rows in the staging SQL editor:

```sql
BEGIN;

TRUNCATE TABLE
  public.token_blocklist,
  public.scale_readings,
  public.invoice_items,
  public.e_journal,
  public.audit_log,
  public.x_readings,
  public.z_readings,
  public.invoices,
  public.suppliers,
  public.products,
  public.users
RESTART IDENTITY CASCADE;

COMMIT;
```

Re-run the table-count query and require zero rows in every application table.
If a provider-level clone copied Supabase Auth users or other service-managed
data, remove or anonymize those through the corresponding staging service before
opening access. This application currently authenticates through `public.users`,
not Supabase Auth, but provider-managed schemas still need review.

Seed staging only with synthetic data:

1. Register a staging-only owner using an `example.invalid` address or a
   controlled test mailbox.
2. Enter fictional business, TIN, branch, machine, accreditation, PTU, supplier,
   buyer, and discount-ID values clearly marked `TEST` or `STAGING`.
3. Create synthetic products without production image URLs.
4. Upload test images only after the staging Storage project and bucket are
   confirmed.
5. Create a small set of test invoices and reports through the UI so audit and
   e-journal records are generated normally.

Do not reuse production password hashes, customer details, BIR identifiers,
invoice/e-journal records, Storage URLs, SMTP recipients, scale device secrets,
or access/refresh tokens in staging.

## Provisioned and seeded staging database — 2026-08-16

The separate Supabase project `upscale-staging` was provisioned independently
of both production and the throwaway local restore-verification cluster:

| Setting | Staging value / handling |
| --- | --- |
| Project reference | `memkrqkqvtzlxcivgaos` |
| Region | Southeast Asia (Singapore), `ap-southeast-1` |
| `SUPABASE_URL` | `https://memkrqkqvtzlxcivgaos.supabase.co` |
| `DATABASE_URL` | Supavisor session endpoint on port 5432; password remains a provider/deployment secret |
| `SUPABASE_SERVICE_ROLE_KEY` | Staging project's own `service_role` key; value remains only in provider/deployment secret storage |
| `SUPABASE_STORAGE_BUCKET` | `product-images-staging`, isolated; must be private before the Phase 1 image cutover |
| `RUN_MIGRATIONS` | `false` until an intentional migration run |
| `MIGRATION_ALLOWED_PROJECT_REF` | `memkrqkqvtzlxcivgaos` |
| SMTP | Disabled/unset; do not copy production SMTP variables |
| Data API | Disabled because this backend uses SQLAlchemy rather than the Supabase Data API |

The staging service-role JWT was verified to carry role `service_role` and the
staging project reference. The production service-role JWT carries the separate
production reference `oewoucusunleiuxcqbtf`; the two credentials are not
interchangeable. No key, database password, or complete connection string is
stored in this repository.

Before migration, the staging Table Editor showed no application tables, the unauthenticated
project API returned HTTP 401 (reachable but protected), and the staging
project had separate provider credentials and Storage. The post-migration,
database-backed verification is recorded below.

Use this non-secret environment shape for the future staging Render service;
fill secrets only in Render/Supabase secret controls:

```dotenv
FLASK_ENV=production
AUTO_CREATE_DB=false
RUN_MIGRATIONS=false
MIGRATION_ALLOWED_PROJECT_REF=memkrqkqvtzlxcivgaos
DATABASE_URL=postgresql://postgres.memkrqkqvtzlxcivgaos:<STAGING_DB_PASSWORD>@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require
SUPABASE_URL=https://memkrqkqvtzlxcivgaos.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<STAGING_SERVICE_ROLE_KEY>
SUPABASE_STORAGE_BUCKET=product-images-staging
SMTP_HOST=
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_FROM=
```

The `aws-0` session-pooler hostname above is the endpoint assigned by the
staging project's Supabase **Connect** panel. Do not infer this shard from the
production endpoint; copy the exact per-project connection details. An initial
attempt using the draft `aws-1` hostname failed authentication before Alembic
ran and left the empty staging schema unchanged.

### Guarded migration and synthetic seed evidence

The staging migration was executed only after the following negative test:

- `MIGRATION_ALLOWED_PROJECT_REF=memkrqkqvtzlxcivgaos` with a
  production-project `DATABASE_URL` exited 1 with `target Supabase project does
  not match MIGRATION_ALLOWED_PROJECT_REF`;
- no Flask-Migrate subprocess ran during that rejection; and
- the staging database still had zero application tables at that point.

The approved staging session endpoint and project allowlist were then supplied
to `backend/scripts/run_migrations.py` with `RUN_MIGRATIONS=true`. The runner
logged only host `aws-0-ap-southeast-1.pooler.supabase.com` and project reference
`memkrqkqvtzlxcivgaos`, applied the complete linear migration chain, and exited
0. Direct database verification returned Alembic revision `c6e8f1a2b4d7`.
Immediately before seeding, all 11 application tables had zero rows.

Synthetic data was created through the real registration, settings, product,
invoice, void, and reading endpoints. The one-time seed was fail-closed to the
staging project reference, required `RUN_MIGRATIONS=false`, required the staging
Storage URL/bucket, required SMTP to be disabled, and refused any non-empty
application table. No production dump rows, password hashes, Storage URLs,
buyer records, statutory IDs, or other production application data were copied.
The resulting staging dataset contains:

- one owner at `owner@staging.example.invalid`, with its generated password in
  the local macOS Keychain service `upscale-staging-synthetic-owner`;
- five fake products with explicit staging SKUs and no image URLs;
- seven fake invoices and nine line items, including VATable/VAT-exempt mixed
  sales, Senior Citizen and Solo Parent test discounts, and one traceable void;
- three X-readings and two Z-readings covering 2026-08-14 and 2026-08-15, while
  2026-08-16 remains open; and
- 13 e-journal rows and the audit events generated by the exercised routes.

The closed-day readings produced totals of PHP 494.00 (two active sales and one
void) and PHP 875.00 (three active sales with PHP 65.00 of discounts). The
second Z-reading reported an accumulated grand total of PHP 1,369.00.

Post-seed verification used a fresh login and performed authenticated reads of
the owner, products, invoices, X/Z readings, and dashboard, plus invoice and
daily e-journal exports. Health and login both returned HTTP 200. The effective
Flask database driver was PostgreSQL, the target project reference was staging,
`AUTO_CREATE_DB=false`, `RUN_MIGRATIONS=false`, SMTP was disabled, and no SQLite
fallback occurred. The production project remained read-only during the check;
all 11 production application-table counts exactly matched the pre-seed
baseline recorded in the restore evidence above. The repository regression
suite also completed with 67 tests passed; its existing 820 deprecation warnings
remain the separately deferred medium-priority cleanup.

The migration-operation database password was rotated after verification and
is not recorded in the repository. Retrieve or reset provider credentials only
through Supabase secret controls when attaching the future staging service.

## Attach staging infrastructure

Create a separate Render service such as `upscale-api-staging`. Do not repoint
the production service. Configure all staging variables in the environment
matrix above before the first deploy.

Important startup behavior: `render.yaml` runs this guarded command on every
service start:

```bash
python3 scripts/run_migrations.py && gunicorn --workers 2 --threads 4 --timeout 120 wsgi:app
```

Migrations are skipped unless `RUN_MIGRATIONS=true`. When enabled, the runner
requires `MIGRATION_ALLOWED_PROJECT_REF`, extracts the target project reference
from the direct or Supavisor connection details, refuses mismatches, and rejects
the transaction pooler on port 6543. It logs only the credential-free hostname
and project reference before invoking Flask-Migrate. Return `RUN_MIGRATIONS` to
`false` after the intentional migration deploy.

Create a separate Vercel staging project or preview environment whose
`VITE_API_BASE_URL` points only to the staging Render service. Configure the
staging backend's `CORS_ORIGINS` to allow only that staging frontend.

## Post-attachment smoke test

1. Confirm `/api/health` returns `{"status":"ok"}`.
2. Confirm `flask --app app:create_app db current` equals the repository head.
3. Register/login using only the synthetic staging account.
4. Create and retrieve a synthetic product.
5. Upload a test image and confirm its URL uses the staging Supabase project.
6. Create a cash sale and confirm the invoice is present only in staging.
7. Print/reprint the staging invoice.
8. Generate X- and Z-readings and export the e-journal/activity log.
9. Confirm no real email was sent and no production scale device was contacted.
10. Check the production database row counts or activity metrics and confirm the
    staging test caused no production changes.

Record the test timestamp, operator, backup timestamp/checksums, source and
target project references, migration revision, row-count comparison, purge
evidence, smoke-test result, and any deviations. Do not record passwords, keys,
full connection strings, or production row contents.

## Repository safety findings

- No tracked production PostgreSQL connection string, Supabase key, JWT secret,
  or application secret was found. Deployment secrets are environment-driven.
- `render.yaml` marks database, CORS, Supabase, SMTP, and device secrets as
  operator-supplied (`sync: false`).
- Production and staging-style environments refuse to start without
  `DATABASE_URL`; the local SQLite fallback is limited to development and test
  contexts.
- Supabase Storage configuration is independent of `DATABASE_URL`. If staging
  accidentally receives production `SUPABASE_URL` and service-role credentials,
  image uploads will affect production Storage. Hosted production-style
  environments now refuse image uploads when those variables are absent; local
  disk fallback is limited to development/test.
- Restored `products.image_url` values can continue referencing production
  Storage even when the staging Storage environment is correct. The mandatory
  purge avoids this.
- A missing frontend `VITE_API_BASE_URL` falls back to
  `http://localhost:5000/api`; it does not silently select production, but the
  deployed staging frontend will be broken.
- `CORS_ORIGINS` and the documented production Vercel URL are configuration
  examples, not hardcoded runtime allowlists.
- The scale service defaults to localhost, while remote scale transfer URLs,
  account binding, and secrets are environment-driven. Leave them unset in
  staging unless a staging-only device is intentionally provisioned.
- No production seed script was found. Test fixtures use in-memory SQLite and
  explicitly recreate only their test databases.
- The checked-in Alembic chain is linear and currently ends at
  `f2c4e6a8b0d1`. Startup migrations require the explicit
  `RUN_MIGRATIONS=true` flag and log the target hostname first.

## Phase 1 product-image Storage cutover

Product images now use private Storage objects. New uploads are written below
`organizations/<organization_id>/branches/<branch_id>/products/<uuid>`. The
application returns short-lived signed URLs only after an authenticated,
tenant-scoped product lookup.

Existing objects are deliberately **mapped, not moved**. Migration
`f2c4e6a8b0d1` adds `products.image_storage_path` and extracts the object path
from known Supabase public/signed URLs or the legacy local-upload layout. It
retains `products.image_url`, so the database migration is additive and a code
rollback does not depend on reversing a Storage object move.

Use this cutover order separately in each environment:

1. Restore and verify the database in an isolated target.
2. Run migrations through `f2c4e6a8b0d1` and require zero unmapped Supabase
   product URLs:

   ```sql
   SELECT count(*) AS unmapped_supabase_images
   FROM products
   WHERE image_url LIKE '%/storage/v1/object/%'
     AND image_storage_path IS NULL;
   ```

3. Deploy the application code that resolves `image_storage_path` through the
   authenticated `/api/products/<id>/image-url` endpoint.
4. Run `backend/scripts/ensure_supabase_storage.py` with that environment's own
   `SUPABASE_URL`, service-role key, and bucket. The script creates a private
   bucket or changes an existing public bucket to private.
5. Confirm an authorized product image loads, a different organization receives
   404 from the image-access endpoint, and a direct legacy public object URL no
   longer provides anonymous access.

Do not make an existing bucket private before steps 2 and 3 succeed: older
application versions depend on public URLs. Database backups cover the lookup
references but not Storage object bytes; retain an independent Storage export
or provider backup before the production cutover.

## Follow-up hardening

These are findings, not changes included in this runbook:

1. Add an explicit environment name and display a persistent `STAGING` banner.
2. Add a reviewed, repeatable synthetic seed script; do not build a selective
   production-data sanitizer until its fields and verification tests are
   formally reviewed.
3. Strengthen the migration guard further with an approved database
   host/project-reference allowlist before accreditation deployment.
4. Add backend `Cache-Control: no-store` headers for authenticated identity and
   product responses during Phase 5 security hardening.

## References

- [Supabase: Backup and Restore using the CLI](https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore)
- [Supabase: Restore to a new project](https://supabase.com/docs/guides/platform/clone-project)
- [Supabase: Connect to Postgres](https://supabase.com/docs/guides/database/connecting-to-postgres)
