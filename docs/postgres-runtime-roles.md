# Restricted PostgreSQL runtime · PROD-03/04

The application now authenticates directly as a dedicated PostgreSQL login with narrowly assigned grants. Migration and account/membership provisioning use a separate non-superuser schema owner. The server rejects privileged or misconfigured runtime connections before opening its listener, and checks every new connection for effective privilege drift.

Starting integration branch: `integration/production-foundation-20261129` at `53dce912b5e7a780d3bc240c73b522de08ef13ae`. This draft extends the existing synthetic material workflow. See the [integration record](integration-baseline-2026-11-29.md), [domain contract](material-purchase-foundation.md) and [browser guide](material-browser-pilot.md).

## Permission contract

| Capability | Runtime login | Migration/provisioning owner |
| --- | --- | --- |
| Read projects, membership, credentials, sessions and material records | SELECT on the eight explicitly listed tables | Owner access |
| Create requests, revisions, events and command receipts | INSERT only on the columns used by the workflow | Owner access |
| Change the current request | UPDATE only `state`, `version`, `revision` | Owner access |
| Rotate and remove synthetic sessions | INSERT session fields; UPDATE token/expiry; DELETE session rows | Owner access |
| Change membership, accounts, projects or credential provisioning | Denied | Explicit provisioning |
| Rewrite or remove revisions, events or command receipts | UPDATE, DELETE and TRUNCATE denied | Owner remains trusted; revision/event UPDATE/DELETE triggers still apply |
| Alter/drop permanent objects, disable triggers or grant protected access | Denied | Explicit migrations/provisioning |
| Assume another role or inherit owner/admin rights | Rejected by the runtime role contract; no memberships allowed | Outside runtime |
| Create temporary objects | May remain allowed by the disposable database policy | Unchanged |

The runtime must be a standalone LOGIN without SUPERUSER, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, with no role memberships, database CREATE, permanent-schema CREATE, or ownership of permanent schemas, relations, functions or types. Effective table and column permissions and grant options are checked, including rights inherited from PUBLIC. Database and schema owners are not valid runtime identities. The authenticated connection identity must match both PostgreSQL `session_user` and `current_user`; lowering an owner session with `SET ROLE` or `SET SESSION AUTHORIZATION` is not an accepted substitute for a separate runtime login.

The validator also rejects schema/database grant options, privileged parameter grants that could disable trigger enforcement or alter server configuration, and accessible SECURITY DEFINER routines outside the application schema and trusted system schemas. These checks inspect external privileges without modifying them. Catalog checks run on each new connection; their cost is part of the later pooling and capacity work.

`configure_runtime` resets grants to PUBLIC and the selected runtime role only inside the dedicated application schema, including pre-existing column grants and sequence/function grants, then assigns the explicit allowlist. It does not change database-wide PUBLIC CONNECT/TEMP policy, create roles or transfer object ownership. Extra tables or unsafe function grants cause validation to fail; future migrations must deliberately update the contract. No blanket grants to future application objects are installed.

This is a database privilege boundary for existing records and provisioning. End-user authorization remains in the domain and HTTP layers; there is no new row-level security policy. The runtime can read the schema's granted tables and append the writes its workflow requires. A fully compromised runtime can misuse those allowed operations; this change does not establish database-enforced tenant isolation or prove all possible append operations legitimate. The owner and database administrator remain trusted.

## Membership locking without membership writes

PostgreSQL requires UPDATE privilege on at least one column for a locking SELECT. Granting plain SELECT on `project_members` would break the existing `FOR SHARE` authorization lock. Migration 003 introduces `material_lock_membership(uuid, uuid, uuid)`, a small SECURITY DEFINER function owned by the non-superuser migration role. It performs the original scoped lookup and `FOR SHARE`, returning only the member role. The caller's outer transaction keeps that lock until commit or rollback. [PostgreSQL SELECT privileges](https://www.postgresql.org/docs/17/sql-select.html)

The function uses a fully qualified membership table and fixes `search_path` to `pg_catalog, pg_temp`. PUBLIC EXECUTE is revoked in the same migration transaction; only the configured runtime login receives an explicit execution grant. Temporary tables and caller search-path changes cannot redirect this helper to fake membership. The implementation follows PostgreSQL's guidance for safe definer functions. [PostgreSQL SECURITY DEFINER guidance](https://www.postgresql.org/docs/17/sql-createfunction.html#SQL-CREATEFUNCTION-SECURITY)

Membership writers use the real table through the provisioning connection. An UPDATE/DELETE that commits first makes a waiting runtime command observe the new authority or missing membership. If the command acquired its share lock first, the writer waits for that command to finish; subsequent commands and receipt retries recheck the new membership. The tests establish both orders with independent connections and observed blocking, rather than relying on timing alone.

## Fresh local setup

Use PostgreSQL 17, Python 3.12+ and a dedicated disposable database. Use one distinct runtime login per active preview schema: sharing a login across schemas would expose another schema's privileged membership helper and is rejected. A database administrator creates separate migration and runtime logins and assigns only the migration login database CREATE for creating the preview schema. Example names below are local placeholders, not production accounts; choose fresh names for another preview. In an administrator `psql` session:

```sql
CREATE DATABASE crm_preview;
CREATE ROLE crm_preview_migrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE crm_preview_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE crm_preview TO crm_preview_migrate, crm_preview_runtime;
GRANT CREATE ON DATABASE crm_preview TO crm_preview_migrate;
```

Use `\password crm_preview_migrate` and `\password crm_preview_runtime` in `psql` to set separate local secrets without putting passwords in committed SQL. Do not grant either login membership in the other role. The runtime must not receive database CREATE or CREATE on `public` or another permanent schema. A fresh PostgreSQL 17 database normally fits this setup; an older/custom database with broad PUBLIC CREATE grants will be rejected and needs its administrator to correct that policy deliberately.

From the repository root, use the real local connection values without committing them:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r foundation/browser-requirements.txt
export CRM_MIGRATION_DSN='<DSN authenticating as crm_preview_migrate>'
export CRM_RUNTIME_DSN='<DSN authenticating as crm_preview_runtime>'
export CRM_RUNTIME_ROLE='crm_preview_runtime'
export CRM_SANDBOX_CURSOR_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
.venv/bin/python -m foundation.seed_browser --schema crm_sandbox_my_preview
unset CRM_MIGRATION_DSN CRM_RUNTIME_ROLE
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_my_preview --port 8765
```

Seeding creates a new schema and synthetic accounts, applies migrations 001–003 and configures grants in one transaction. It refuses an existing schema. The runtime process needs only `CRM_RUNTIME_DSN`, the schema argument and `CRM_SANDBOX_CURSOR_KEY`; it does not read migration credentials. `CRM_SANDBOX_DSN` is removed with no compatibility fallback. Missing runtime configuration, owner credentials or unsafe effective grants stop startup. The HTTP adapter returns a generic 503 if a later new connection fails role validation, without exposing credentials or grant details to the browser.

## Upgrade a populated synthetic schema

Stop the local preview while explicitly applying the new migration and grant contract. Supply the non-superuser login that owns the existing schema and objects, plus the separately pre-created runtime role:

```sh
export CRM_MIGRATION_DSN='<existing non-superuser schema-owner DSN>'
export CRM_RUNTIME_ROLE='<separate restricted PostgreSQL login>'
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_existing_preview
unset CRM_MIGRATION_DSN CRM_RUNTIME_ROLE
export CRM_RUNTIME_DSN='<DSN for that restricted login>'
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_existing_preview --port 8765
```

The command applies forward checksummed migrations and grants atomically under the schema advisory lock. Migrations 001 and 002 are unchanged. Rerunning succeeds without rewriting existing requests, revision/event history, session data or command receipts. An existing preview owned by a superuser is deliberately rejected: its administrator must plan an explicit ownership transfer or use a fresh synthetic preview; the helper does not automatically reassign unrelated objects or assume administrator credentials. No zero-downtime mixed-version rollout is claimed.

## Verification and limits

`CRM_TEST_ADMIN_DSN` is exclusively the disposable fixture/bootstrap administrator. The fixture creates unique non-superuser migration and runtime logins, uses the owner for test data and administrative mutations, and uses direct runtime authentication for every application operation. No fallback to the former `CRM_TEST_DSN` is provided.

```sh
export CRM_TEST_ADMIN_DSN='<disposable local PostgreSQL administrator DSN>'
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_material_requests.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_runtime_roles.py -v
.venv/bin/python -m pip install playwright==1.65.2
.venv/bin/python -m playwright install --with-deps chromium --only-shell
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_browser_app.py -v
```

Acceptance includes the existing material workflow and concurrent/idempotent commands under the restricted login, direct SQL permission denials, attempted role disguises, temporary-table shadowing, grant drift, both membership-revocation lock orders, and populated 001/002→003 upgrades with unchanged history and replay receipts. The HTTP/browser suite retains conflict-draft and committed-write recovery coverage. Exact test counts, runtime versions, source/merge SHAs and CI run links belong in the PR's verified evidence after execution.

The CI workflow runs real PostgreSQL and Chromium on Ubuntu and preserves the legacy SQLite pilot gate. Local syntax checks alone do not establish database semantics. This slice does not introduce pooling, total request deadlines, two separate application processes, production identity/HTTPS, restore evidence, financial allocations or capacity claims; those remain the next engineering gates.
