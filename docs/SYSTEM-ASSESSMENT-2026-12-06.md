# UpScale POS — System Assessment (6 Dec 2026)

**Scope:** RMO No. 24-2023 compliance, offline/downloadable goal, performance on the
current free-tier hosting, role management, and where Expense and Payroll fit.
**Basis:** current `feat/offline-state` working tree (code read, not live-tested), the
5 Aug 2026 Comprehensive Assessment, and the RMO text. This is a technical readiness
review, not legal advice; items marked **[BIR]** need confirmation at your RDO visit.

---

## 1. Verdict in one paragraph

Phases 0–1 fixed the foundations the August assessment flagged (tenant model, shifts,
terminals, private storage, honest offline states). The remaining accreditation
blockers are almost all in **Phase 2 (sales integrity)** and **Phase 4 (closing/audit)**:
invoice numbering is still user-scoped and will collide on rollover, voids produce no
separate numbered document, refunds/returns don't exist, and the e-journal is built on
demand instead of saved daily. Separately, the **free hosting tier is the most likely
cause of the slowness** and is also a compliance risk (no guaranteed backups/retention).
Role management is worth doing now: the backend already has the roles; what's missing is
a staff screen, a stock-counter role, and per-person logins — which the RMO's activity-log
requirement effectively demands anyway.

---

## 2. RMO 24-2023 compliance — current state

Legend: ✅ meets · 🟡 partial · ❌ missing · ➖ likely not applicable to you (non-VAT, software-only)

### 2.1 Section IV(5) — system specifications

| Req. | What the RMO asks | Status | Evidence / gap | Fix in |
|---|---|---|---|---|
| (a) Accumulated Grand Total + reset counter | ≥12 digits, reset counter shown on Z | 🟡 | Totals exist; reset counter lives on `User`, not per terminal | Ph 2 |
| (b) Tamper-free | No training / no-sale mode | ✅ | No training mode found. Keep it that way (if you ever add one, receipts must carry the "THIS IS NOT A SALES INVOICE…" text) | — |
| (c) Activity log | Who did what, values, timestamps, incl. developer/remote access | 🟡 | Hash-chained `AuditLog` with membership attribution. Not DB-enforced append-only; developer/DB-console access is not logged | Ph 4 |
| (d) Non-volatile memory / recovery | Data survives power loss; backups | 🟡 | Postgres + verified backups (Ph 0). **Supabase Free has no managed backups/PITR and pauses after inactivity** — see §4. Offline: IndexedDB can be evicted unless persistent storage is granted | Ph 5 + hosting |
| (e) E-journal | Daily `.txt` of all invoices, adjustments, X & Z | ❌ | `GET /readings/ejournal/export` reconstructs on request; no scheduled daily file; no refund docs to include | Ph 4 |
| (f) X / Z readings | Shift X, daily Z, reprintable, no sales after Z for that date | 🟡 | Real cashier shifts now exist (Ph 1). Z lock exists. Z uniqueness is `user_id + business_date` (DATA-001); adjustments section incomplete | Ph 2/4 |
| (g) Backend reports | BIR Sales Summary, SC/PWD/NAAC/Solo Parent books, Void report | 🟡 | Exports exist; no refund report; void report lacks void-document numbers | Ph 2/4 |
| (h) Sequential SN | ≥6-digit, zero-padded, reset prefix, never disturbed | ❌ blocker | `uq_invoice_user_number (user_id, invoice_number)` — reset counter not in key, so `00-000001` and `01-000001` collide; series is per user, not per terminal/MIN | **Ph 2** |
| (i) Reprint | Marked "REPRINT" with print date/time | ✅ | Reprint count + timestamp + banner | — |
| (j) Push to EIS | JSON to BIR EIS | ➖ **[BIR]** | EIS is currently mandated for large taxpayers/exporters/e-commerce; likely N/A for you — confirm | Ph 3 |
| (k) Validation seal (QR etc.) | For e-invoicing under subscription | ➖ **[BIR]** | Only if you're classed as e-invoicing/subscription software | Ph 3 |
| (l) Data retention / access at place of business | Records retained and retrievable at registered address | 🟡 | Backups verified; no retention policy or "download everything for this branch" function. Offline-capable local copy helps here | Ph 4/5 |
| (m) Sales data transmission | EIS JSON + Unique ID | ➖ **[BIR]** | Same as (j) | Ph 3 |

### 2.2 Section IV(7) — what the receipt must show

| Item | Status | Note |
|---|---|---|
| Registered name, business style, address | ✅ | From seller snapshot |
| "NON-VAT REG TIN" + 9-digit TIN + 5-digit branch code | 🟡 | Label correct; TIN/branch formats not validated |
| MIN, serial / software licence no. | 🟡 | Printed, but currently one value per account — must become **per terminal** (each terminal gets its own PTU/MIN) |
| Invoice no. ≥6 digits + reset counter | 🟡 | Format right (`00-000123`), uniqueness wrong (see h) |
| Date, qty, description, unit cost, total | ✅ | |
| Buyer name/address/TIN/business style | 🟡 | Business style captured but not printed |
| VAT lines / mixed breakdown | 🟡 | As a **non-VAT** seller you should print SSPT and Exempt breakdown (item m), and **hide** VATable/VAT/Zero-rated lines rather than print zeros. Zero-rated being blocked in the validator is therefore *not* a blocker for you |
| "EXEMPT" on the face (item l) | ❌ **[BIR]** | Needed if your sales are not subject to VAT *or* percentage tax (e.g. fresh meat under Sec. 109(A)). Confirm which applies to you |
| SC/PWD/NAAC/Solo Parent: TIN, ID no., **discount % and breakdown**, signature | 🟡 | ID, TIN, name and signature line printed; **rate (5%/20%) not shown**; discount still invoice-wide, not per eligible line |
| Supplementary-document disclaimer "THIS DOCUMENT IS NOT VALID FOR CLAIM OF INPUT TAX." | ❌ | Needed on void/refund/return documents once they exist |
| Supplier name, address, TIN **+ branch code**, accreditation no./dates, PTU no./date | 🟡 | Printed from settings; no supplier branch code field; values are blank until you're accredited (expected) |

> **Note on later rules:** RA 11976 (Ease of Paying Taxes Act) and RR 7-2024 replaced
> Official Receipts with Sales Invoices for goods and services from 2024. The receipt
> already says "INVOICE", which matches. **[BIR]** confirm any EOPT-era wording changes
> at your visit, since the RMO predates EOPT.

### 2.3 Things the BIR demo will try that would fail today

1. Issue invoice #999999, then the next sale → number collision (h).
2. Void a sale → they expect a **separate, numbered void document** referencing the original.
3. Process a return/refund → feature doesn't exist.
4. Ask for yesterday's e-journal file → it's generated now, not saved then.
5. Run two terminals → both draw from one user-level series.

All five are Phase 2/4 work. Nothing in Phase 3 (blocked on BIR) prevents starting them.

---

## 3. Offline + "downloadable" — what compliance means for the design

The RMO requires every invoice to carry its sequential number at the moment it's issued.
Today an offline sale only gets its number after it syncs, so **an offline sale can't
print a valid invoice yet**.

The good news: the RMO numbers invoices **per machine** (each terminal has its own
MIN/PTU and series). That makes offline work cleanly:

- **Terminal-owned series.** Each terminal holds its own counter locally and issues
  numbers offline; the server never issues a number for that terminal, it only checks
  the uploaded sequence has no gaps or duplicates. This replaces the current
  server-assigned model and should be designed in Phase 2 so it isn't rebuilt in Phase 5.
- **Durable local storage.** Call `navigator.storage.persist()` and keep the local
  journal in IndexedDB. Browsers can still clear it, so for a "downloadable" app that
  satisfies non-volatile memory (d), consider wrapping the existing SvelteKit build in
  **Tauri** later (small desktop installer, real on-disk SQLite). Start as an installable
  PWA; move to Tauri if BIR or device reality demands it.
- **Z-reading needs connectivity or local authority.** Either Z is generated locally per
  terminal and uploaded, or Z is blocked until the terminal has synced. Pick one in Phase 4.

---

## 4. Performance — why the live site feels slow

I couldn't identify the live API URL from the repo to time it, so these are ranked by
likelihood from the setup:

| # | Cause | Effect | Fix | Cost |
|---|---|---|---|---|
| 1 | **Render Free sleeps after ~15 min idle** | First request after idle waits ~30–60 s+ while the server boots (and `render.yaml` runs the migration script on every start) | Render Starter plan (always on). Free workaround: an external uptime ping every 10 min — works, but it's a hack | ~US$7/mo |
| 2 | **Region mismatch** (Render default Oregon vs. Supabase likely Singapore) | Every DB query crosses the Pacific (~150–200 ms each); a checkout does many (auth, membership, shift lock, stock locks, audit chain) | Put Render and Supabase in the **same region** (Singapore for PH users). Check both dashboards | Free |
| 3 | Unpaginated lists | `GET /invoices` returns **all** invoices; products also unbounded | Server-side pagination + date filter; composite index `(organization_id, branch_id, date_time)` | Free |
| 4 | N+1 queries | `_invoice_to_dict` loads each invoice's items separately | `selectinload(Invoice.items)` | Free |
| 5 | Supabase Free pauses after 7 days idle | Site "dead" after holidays | Supabase Pro, or ensure regular use | ~US$25/mo |
| 6 | Reads go to the network | Every screen waits on the API | The offline-first work (local product catalogue, local sales) also makes the POS feel instant | (Ph 5) |

**Recommendation:** fix #2 today (free), then #3–4 (half a day). For the production
system you'll submit for accreditation, budget roughly **US$32/month** (Render Starter +
Supabase Pro): free tiers have no managed backups and can sleep/pause, which undercuts
IV(5)(d) and (l). Check current prices; these are approximate.

Add one request-timing log line (route, ms, DB query count) before optimizing further,
so you measure instead of guessing.

---

## 5. Role management — yes, do it now

**Current state:** the backend already has `owner / manager / cashier / auditor` on
`Membership`, enforced with `@roles_required(...)` in ~45 places. What's missing:

- No way to **invite staff** or manage memberships (no endpoint or screen) — so in
  practice everyone probably logs in as the owner, which defeats the activity log (c):
  the BIR wants to see *who* voided a sale.
- No **stock counter** role.
- Role lists are hard-coded per route, so adding a role means editing dozens of decorators.

**Recommended roles** (fixed set, no custom-role builder — simpler to audit):

| Capability | Owner | Manager | Cashier | Stock counter | Auditor (read-only) |
|---|:-:|:-:|:-:|:-:|:-:|
| Sell, open/close own shift, X-reading | ✓ | ✓ | ✓ | | |
| Void / refund | ✓ | ✓ | manager PIN override | | |
| Z-reading | ✓ | ✓ | | | |
| Stock counts | ✓ | ✓ | | ✓ | |
| Stock adjustments | ✓ | ✓ | | submit → manager approves | |
| Products & prices | ✓ | ✓ | | | |
| Reports, e-journal, BIR exports | ✓ | ✓ | own shift | | ✓ |
| Staff & roles, settings, terminals | ✓ | | | | |
| Expenses (later) | ✓ approve | ✓ submit/approve ≤ limit | submit petty cash | | ✓ view |
| Payroll (later) | ✓ | | | | |

**Implementation:** map roles → permission strings (`sales.void`, `inventory.count`, …)
and check permissions, not roles, in the decorators. Add: staff invite (email or
owner-set temporary PIN), suspend/revoke, branch scope, and a **quick cashier switch by
PIN** on a shared terminal so staff don't share one login. Size: **M** (about one phase-week).
It touches no BIR-numbering logic, so it's safe to slot in before Phase 2.

---

## 6. Expense and Payroll

Both are feasible now that the tenant/branch model is stable. Two cautions:

1. **Re-accreditation risk.** The RMO (IV.12) says major enhancements after accreditation
   ("additional functionality, additional reports, change of database platform…") require
   **re-accreditation**. **[BIR]** Ask whether expense/payroll modules count if they never
   touch sales data. If they do count, either build them before applying, or keep them as
   a separate app that shares login only.
2. **Keep them out of sales data.** Expenses and payroll must never alter invoices,
   X/Z, or the grand total. They read sales summaries; they don't write to them.

| Module | MVP scope | Size |
|---|---|---|
| Expense | Categories, vendor, amount, date, branch, receipt photo (private storage), submit → approve, void-not-delete, monthly report; petty-cash tie-in to shifts | L |
| Payroll | Employees linked to memberships, pay schedules, attendance from shifts, SSS/PhilHealth/Pag-IBIG and withholding tables **with effective dates**, 13th-month pay, locked pay runs (never recalculated after finalizing), payslips | XL |

Build expense first (smaller, immediately useful, builds the approval flow that payroll reuses).

---

## 7. Suggested order of work

| Step | Work | Why here |
|---|---|---|
| 0 | Finish today's OFFLINE-001 rollout (checklist §8–12) | In flight |
| 1 | **Hosting quick wins:** same region, pagination, eager loading, timing logs | Free, fixes slowness now |
| 2 | **Roles & staff management** (incl. stock counter, PIN switch) | Small; makes the audit trail meaningful before Phase 2 builds on it |
| 3 | **Phase 2:** terminal-owned numbering (designed for offline), void/refund/return documents, DATA-001 | Clears most demo blockers |
| 4 | BIR visit → **Phase 3** (receipt format, EXEMPT/SSPT, discount rate display, EIS answer, re-accreditation question) | Run in parallel with step 3 |
| 5 | **Phase 4:** saved daily e-journal, Z per terminal, audit hardening | Remaining demo blockers |
| 6 | **Phase 5:** offline issuing with local journal; persistent storage; consider Tauri; upgrade hosting to paid | Delivers the "downloadable, works offline" goal |
| 7 | Expense module | After sales integrity is stable |
| 8 | Phase 6 quality pass → **apply for accreditation** | |
| 9 | Payroll | After the BIR answer on re-accreditation |

### Questions to bring to the BIR visit
1. Are our sales VAT-exempt (print "EXEMPT") or subject to percentage tax (print SSPT breakdown)?
2. Terminal numbering: one PTU/MIN per device? Can a browser/PWA terminal hold its own series offline?
3. Is EIS / validation seal required for us?
4. Which statutory discounts must we support at launch?
5. Would adding expense/payroll modules after accreditation trigger re-accreditation?
6. Is an installable web app acceptable as "POS software", or do they expect an installed program?
7. Any EOPT-era (RR 7-2024) changes to invoice wording or retention period?
