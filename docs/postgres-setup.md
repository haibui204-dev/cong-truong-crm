# PostgreSQL foundation · local setup (synthetic only)

Run the PostgreSQL browser pilot against a disposable database. This guide covers
the schema on this branch (migrations `001`–`021`: material requests, browser
sessions, runtime membership lock, project tasks, task no-op receipts, technical
dossiers, project files, work breakdown/BoQ, construction schedule, daily diary,
installed-quantity measurements, project counterparties and revisioned
owner/subcontract agreements, material allowances and purchase orders, delivery
receipts and site stock, site attendance, measured certification, claims/advances,
and claim list indexes). It does
not provision production, import real data or create a restore procedure.

Rows 11–12 add `012_counterparties_agreements.sql`: workspace-scoped
organizations whose project roles are client/supplier/subcontractor (the same
organization may hold a different role on another project), project contacts,
and owner/subcontract agreements whose lines pin the exact BoQ baseline version,
work item and published unit. Agreement line revisions append an immutable
version with a reason, so the previous awarded quantity and rate stay readable.
The loopback preview serves the bounded list and create/revise forms at
`/counterparties?project=/api/workspaces/<workspace>/projects/<project>/materials`
and the API at `GET/POST .../counterparties` and `GET/POST .../agreements`
(manager-only writes, cursor-bounded reads).

Rows 13–14 add `013_allowances_purchases.sql`: one material allowance per work
item/BoQ line in the published unit (no conversion), revisioned with a reason so
previous limits stay readable, and computed consumption from released installed
quantities (slice C) with an explicit over-limit flag that is never clamped.
Purchase orders belong to a supplier counterparty, pin BoQ lines with ordered
quantity and integer VND unit price, and move draft → issued → cancelled with an
append-only command receipt. Lines start with zero received quantity; the
delivery receipts arrive in S4-003, while outstanding = ordered − received is
already shown. The loopback preview serves the forms at
`/supply?project=/api/workspaces/<workspace>/projects/<project>/materials` and
the API at `GET/POST .../allowances` and `GET/POST .../purchase-orders`
(manager-only writes, cursor-bounded reads).

Rows 15–16 add `014_deliveries_stock.sql`: delivery receipts post against an
issued purchase order, line by line, so two partial deliveries reconcile
outstanding = ordered − received to zero and an over-receipt is refused before
any write (the received quantity is raised by the receipt trigger and can never
negative). The append-only stock ledger records receipt, issue, transfer (two
linked legs) and reversal movements per site/work item/BoQ line with a signed
direction and explicit source references; a reversal references its original
movement and may be partial, so nothing is netted silently. Derived
`stock_balances` is trigger-maintained: `opening + movements = closing` holds by
construction for each site and pinned line. The loopback preview serves the
forms at `/stock?project=/api/workspaces/<workspace>/projects/<project>/materials`
and the API at `GET/POST .../stock-sites`, `GET/POST .../deliveries` and
`GET/POST .../stock` (manager-only writes, cursor-bounded reads).

Row 17 adds `015_site_attendance.sql`: one attendance record per project,
Vietnam business date, crew and member with hours limited to two decimals and
one member's active total capped at 24 hours per business date across crews. A
duplicate project/date/crew/member is refused (409; partial unique index plus a
unique_violation trigger) and a correction appends a new active version with a
mandatory reason while the superseded row is preserved and marked corrected.
Records are never updated in place and can never be deleted; only the
correction marker changes. The loopback preview serves the forms at
`/attendance?project=/api/workspaces/<workspace>/projects/<project>/materials`
and the API at `GET/POST .../attendance` (member writes, `from`/`to`
date-range reads with cursors; future Vietnam business dates are refused).

Row 18 adds `016_certification.sql`: a capacity ledger per `(workspace, project,
measurement, party_type, party_id, direction, uom)` keeps owner and each
subcontract party independent, allocation links pin an exact contract-line
revision and released measurement version and move active → retired only by an
explicit QS remap, and certificates are immutable accepted snapshots of the
allocation/measurement versions, contract revision, party, unit, direction,
quantity, decision, actor/time and evidence. Releasing a measurement version
holds every affected basis in the release transaction; while held no new
allocation or certificate can consume stale capacity, accepted certificates and
old links stay byte-identical, and a remap clears the hold only when active
allocations fit the released source, recording any accepted excess as an open QS
exception (never negative headroom). The loopback preview serves the read view at
`/certifications?project=/api/workspaces/<workspace>/projects/<project>/materials`
and the API at `GET/POST .../certifications` (manager-only writes,
`measurement_id`-scoped read). Claims and payments are not created here.

Rows 19–20 use `017_claims_advances.sql`. For claim lists,
`GET .../claims?limit=50` defaults to 50 and accepts limits 1 through 100.
The response retains `claims` and adds `after` (a signed opaque token or
`null` at the end); `party_type` and `party_id` are an optional pair.
Keep the same filter and limit on follow-up calls with `after`. The list keeps
ascending creation time, then claim UUID for ties. Cursors are scoped to account,
workspace, project, filters and page size. This is live pagination, not a
point-in-time export; it does not change claim detail or financial write rules.
The claims screen consumes `after` for Next/Previous and resets pagination after
a confirmed write. It preserves the previous view if a refresh fails.

### Migration lineage for the cumulative commercial candidate

Authoritative migrations `018_payables.sql`, `019_budget_cashflow.sql` and
`020_successor_debit.sql` are unchanged. New isolated schemas can apply 001–021;
a populated schema with the exact owner's 001–020 ledger can append
`021_claim_list_indexes.sql`. It adds the existing chronological indexes
without changing business rows. A repeat with the exact 001–021 ledger is a no-op.

**Compatibility hold:** #46/#47 used `018_claim_list_indexes.sql`; #48/#49
used `019_claim_list_indexes.sql`; #50/#51/#52 used `020_claim_list_indexes.sql`.
A retained schema with any of those filenames, an unverified ledger or unknown lineage
must not run this candidate. The runner intentionally rejects the legacy draft
ledger; do not rename/delete applied records, manually skip migration checks,
or recreate data to bypass the hold. Inventory filename/hash pairs from an
authorized migration-owner export and decide the recovery path separately.
Only fresh disposable CI or exact verified owner successor-debit lineage is in this scope.
These indexes use transactional ordinary CREATE INDEX; verify write contention
and cutover separately before considering any non-disposable deployment.
The budget/cashflow values and controls in this candidate are owner's existing
synthetic behavior. Preserving those reports does not approve any accounting
classification, sign convention, or financial business policy.

Row 10 progress warnings add no migration: `foundation/progress.py` is a
read-only projection over those schedule, approved-diary, released-quantity and
BoQ rows. It reports quantity progress only as `% khối lượng BoQ line`, with an
explicit `no_data` state when a line has no released measurement (never an
implied 0 or 100%), and flags scheduled items/milestones whose planned finish
passed without positive completion evidence. The loopback preview serves it at
`/progress?project=/api/workspaces/<workspace>/projects/<project>/materials`
and `GET .../progress?as_of=YYYY-MM-DD&limit=…&after=…` (cursor-bounded).

## Requirements

- PostgreSQL 17.
- Python 3.12 or later on Linux/macOS, or WSL2 on Windows. The attachment store
  is POSIX-only and the full test suite assumes POSIX file permissions; native
  Windows is not a confirmed environment for those checks.

## Database and roles

Create a disposable database and two separate logins as a PostgreSQL
administrator. Use one runtime login per active preview schema. Replace the
placeholder names and passwords locally; never commit them.

```sql
CREATE DATABASE crm_preview;
CREATE ROLE crm_preview_migrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE crm_preview_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE crm_preview TO crm_preview_migrate, crm_preview_runtime;
GRANT CREATE ON DATABASE crm_preview TO crm_preview_migrate;
```

Set each password interactively with `\password crm_preview_migrate` and
`\password crm_preview_runtime`. Do not grant the runtime login database
`CREATE`, schema ownership or membership in another role. The runtime validator
rejects privileged or inherited authority when the server opens a connection.

## Environment

From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r foundation/browser-requirements.txt

export CRM_MIGRATION_DSN='postgresql://crm_preview_migrate:<password>@127.0.0.1:5432/crm_preview'
export CRM_RUNTIME_DSN='postgresql://crm_preview_runtime:<password>@127.0.0.1:5432/crm_preview'
export CRM_RUNTIME_ROLE='crm_preview_runtime'
export CRM_SANDBOX_CURSOR_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
```

Keep `CRM_SANDBOX_CURSOR_KEY` stable for the lifetime of a schema: outstanding
list cursors are signed with it. The migration and runtime DSNs are used by
different commands below; the preview process must not keep the migration DSN.

File attachments also need a private object directory on a POSIX filesystem:

```sh
export CRM_SANDBOX_OBJECT_ROOT='<absolute path outside the checkout>'
chmod 700 "$CRM_SANDBOX_OBJECT_ROOT"
```

Use one root per schema and the same root in every preview process for that
schema. Without the variable, the preview serves the dossier workflow without
stored attachments.

## Create a fresh synthetic schema

```sh
.venv/bin/python -m foundation.seed_browser --schema crm_sandbox_my_preview
```

The command creates the `crm_sandbox_*` schema, applies every migration, configures
runtime grants and prints one-time synthetic logins and passwords. Store them for
the walkthrough only; they are not written to the repository.

## Upgrade an existing schema

Stop every preview process using the schema first. With the migration DSN and
runtime role set:

```sh
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_my_preview
```

The command verifies each applied migration against its recorded SHA-256 digest,
applies pending forward migrations and refreshes the scoped grants in one
transaction. Applied migration files are immutable: editing one makes the command
fail instead of drifting the schema. Do not point an older build at an upgraded
schema.

## Run the preview

```sh
unset CRM_MIGRATION_DSN CRM_RUNTIME_ROLE
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_my_preview --port 8765
```

Open `http://127.0.0.1:8765/` and sign in with the synthetic credentials. The
server binds loopback only, validates the runtime grants on every new connection
and does not auto-migrate. `--pool-size` accepts 1–4 connections and defaults to 2.

## Tests

Set `CRM_TEST_ADMIN_DSN` to a disposable database administrator DSN and run the
suites from the repository root. The fixture creates an isolated schema plus
random migration and runtime logins, then drops them. Never point the variable at
a database you want to keep.

```sh
export CRM_TEST_ADMIN_DSN='postgresql://<admin>:<password>@127.0.0.1:5432/crm_test'
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_material_requests.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_runtime_roles.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_browser_app.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_processes.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_dossiers.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_project_files.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_tasks.py -v
.venv/bin/python -m pytest -q tests/test_postgres_migrations.py tests/test_postgres_boq.py tests/test_postgres_schedule.py tests/test_postgres_diary.py tests/test_postgres_quantities.py tests/test_postgres_counterparties.py tests/test_postgres_supply.py tests/test_postgres_stock.py tests/test_postgres_attendance.py
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_pool_503.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_pilot_assets.py -v
```

`test_postgres_recovery.py` runs in the separate recovery workflow because it
needs two PostgreSQL service containers and `docker exec`; see
[`postgres-recovery.yml`](../.github/workflows/postgres-recovery.yml).

## Boundary

The runtime login is an existing record-access boundary, not a complete
multi-tenant isolation proof. End-user authorization stays in the domain and HTTP
layers, the schema owner remains trusted and the pilot handles synthetic data only.
Production identity, backups, malware scanning and operational recovery are
separate gates.
