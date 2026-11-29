# Pilot PostgreSQL trên trình duyệt · PROD-03/04

This is an isolated, synthetic implementation of **Đề xuất mua vật tư**, not a hosted service or production login system. It runs side-by-side with the SQLite pilot and does not change the existing trial. Base: `feat/postgres-material-purchases` at `df3364183671029aae145f8de70acdaf777957b6`. See the [domain contract](material-purchase-foundation.md).

## Run locally

Use only a disposable PostgreSQL 17 database and Python 3.12+. First create separate migration and runtime logins as described in the [runtime-role setup](postgres-runtime-roles.md). The server only binds to `127.0.0.1`, enforces its exact HTTP host, and uses test-only passwords and cookies. Never publish it via a proxy, tunnel or public listener. Use one isolated schema per developer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r foundation/browser-requirements.txt
export CRM_MIGRATION_DSN='<local non-superuser migration-owner DSN>'
export CRM_RUNTIME_DSN='<local restricted runtime-login DSN>'
export CRM_RUNTIME_ROLE='<runtime PostgreSQL login name>'
export CRM_SANDBOX_CURSOR_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
.venv/bin/python -m foundation.seed_browser --schema crm_sandbox_my_preview
unset CRM_MIGRATION_DSN CRM_RUNTIME_ROLE
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_my_preview --port 8765
```

Open `http://127.0.0.1:8765` on that machine. The seed uses only migration credentials, applies migrations and runtime grants in one transaction, and prints random passwords for three fictional accounts. Keep them local and out of Git. The server uses only `CRM_RUNTIME_DSN`, checks the effective role/grants before opening its listener and rechecks each new database connection. `CRM_SANDBOX_DSN` is no longer accepted; there is no privileged fallback. Seeding refuses an existing schema; use the explicit [upgrade command](postgres-runtime-roles.md#upgrade-a-populated-synthetic-schema) for an existing preview. Stop with Ctrl+C. Dispose of the database only after confirming it is dedicated to this synthetic preview.

1. Sign in as `site-a`, create a purchase request with an exact VND estimate.
2. In a separate browser context sign in as `manager-a`, return the request with a reason.
3. On the author session, select **Tải lại**, amend and resubmit. Reopen it in the manager session, check the new estimate, approve it, and inspect **Lịch sử xử lý**. There is no real purchase, stock release, debt or payment.
4. Sign in as `site-b` in a separate context to check project separation. A login on the same account revokes that account's previous session; a different account needs a different context.

## HTTP contract (same origin)

- `POST /api/session`: JSON `login,password`; rotates existing sandbox session. `GET /api/session`: current identity. `DELETE /api/session`: invalidates that token server-side across listeners. Session expires after one hour. Credentials are salted scrypt verifiers; PostgreSQL stores only session-token hashes. Expiration/revocation is enforced at request start; an already authenticated in-flight operation may finish. Current project membership and actions are still checked by the domain service on every write.
- `GET /api/projects`: authorized 50-row pages. `GET /api/workspaces/{workspace}/projects/{project}/materials`: 50 by default, max 100; `limit` and signed `after` supported. Both cursor signatures bind actor, route and the page parameters. Two listeners of the same installation need the same key and database.
- `GET .../materials/{request}`: scoped detail and most recent 20 audit/snapshot entries, with a truncation indicator. `POST .../materials`: existing domain actions, version and caller-generated UUID key; strict field sets, no client identity. The browser command lifecycle below distinguishes an unknown write outcome, a confirmed save whose display needs refreshing, and a rejected command that needs review.
- All writes enforce the declared loopback Origin, capped request body, and no cross-origin CORS. Session cookies are HTTP-only and SameSite=Strict. No personal data is collected. This HTTP loopback configuration intentionally does **not** set Secure cookies; HTTPS, Secure cookies and production identity/rate limiting are prerequisites to online use.
- Waitress is used for the loopback runtime with four workers and finite connection/body/header bounds ([runtime knobs](https://docs.pylonsproject.org/projects/waitress/en/latest/arguments.html)). PostgreSQL connections are opened per request (not pooled); finite local limits are defensive defaults, not a capacity measurement.

## Browser command and recovery contract

A command captures one user intent: the original payload, idempotency key, account/project scope, request ID and observed version where applicable. Its lifecycle is explicit:

| Stage | Browser behavior | Permitted recovery |
|---|---|---|
| Editing | The user prepares a temporary draft against the displayed record/version. | Submit once to capture a command. |
| Sending | Keep the captured command fixed while awaiting its receipt. | Do not replace its payload, key, scope or version, or create another command for the same intent. |
| Outcome unknown | A lost response, timeout or server failure does not establish whether the write committed. Keep the original command and draft in memory. | Retry the exact captured command so the server can return the original receipt without repeating its effect. |
| Save confirmed | A successful receipt establishes that the command was saved. Retire the submitted form and command **before** fetching the list or detail. | If a follow-up read fails, show that the save succeeded and retry **GETs only**. Do not offer another submission of the saved form. |
| Conflict received | HTTP 409 rejects the attempted command. Preserve its temporary draft, original scope and base version for review; do not overwrite them with a refreshed record. | Fetch the latest authorized record separately. The user must review it and explicitly apply retained input before manually submitting a new command, and only if the current action remains permitted. |

A generic HTTP 409 is not permission to silently replace the version or issue a new idempotency key. It can also mean the original key was used with different input. Loading newer data alone must not turn a rejected decision into approval of that newer revision. A permitted new command requires a new, explicit user decision after review; an unknown command retains its original identity until its outcome is known.

Current authorization takes precedence over retaining a draft. A current 403/404 that makes the selected record or project unavailable clears that unavailable content and its retained input. A 401 clears session-scoped records, forms, pending commands and conflict state before returning to login. These drafts and recovery details exist only in the current tab's memory; project/account changes, sign-out, closing the tab or reloading the page discard them. There is no durable draft storage or offline-write guarantee.

## Evidence and the next release gate

CI runs the domain suite, runtime permission/locking/upgrade tests, and HTTP and desktop/mobile Chromium journeys against PostgreSQL. Application operations authenticate as an actual restricted runtime login; a separate owner connection provisions fixture accounts and membership changes. Coverage includes cross-listener logout/expiry, cross-project refusal, signed pagination and current revocation, populated 001/002→003 migration, and a committed submission retried after the browser loses the response. The two listeners exercise shared state in one test process, not two separately managed production instances. There is no physical iPhone/Safari evidence.

The recovery correction requires browser regressions at 1440×900 and 390×844 covering a successful POST followed by failed list/detail reads, GET-only refresh with no extra command or database effect, a retained draft/base version after 409, explicit review before a permitted new command, and clearing unavailable or expired-session data. The existing lost-response case must continue to prove that the original payload/key is retried. These are required acceptance checks for the correction; a pass must be recorded against its exact tested candidate before being claimed.

The restricted-role change supplies and tests the specific database privilege boundary in its [runbook](postgres-runtime-roles.md); it does not turn the synthetic application into a production identity or tenant-isolation system. Before any online pilot, replace synthetic identity with the approved provider and add production-grade session and admission controls, metrics and alerts, a bounded connection pool, tested backup/restore, and separately provisioned replicas. Do not merge, deploy or import source data based on this local test.
