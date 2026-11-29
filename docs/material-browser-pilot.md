# Pilot PostgreSQL trên trình duyệt · PROD-03/04

This is an isolated, synthetic implementation of **Đề xuất mua vật tư**, not a hosted service or production login system. It runs side-by-side with the SQLite pilot and does not change the existing trial. Base: `feat/postgres-material-purchases` at `df3364183671029aae145f8de70acdaf777957b6`. See the [domain contract](material-purchase-foundation.md).

## Run locally

Use only a disposable PostgreSQL 17 database with schema creation privileges and Python 3.12+. The server only binds to `127.0.0.1`, enforces its exact HTTP host, and uses test-only passwords and cookies. Never publish it via a proxy, tunnel or public listener. Use one isolated schema per developer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r foundation/browser-requirements.txt
export CRM_SANDBOX_DSN='<disposable local PostgreSQL DSN>'
export CRM_SANDBOX_CURSOR_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
.venv/bin/python -m foundation.seed_browser --schema crm_sandbox_my_preview
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_my_preview --port 8765
```

Open `http://127.0.0.1:8765` on that machine. The seed prints random passwords for three fictional accounts. Keep them local and out of Git. Seeding refuses an existing schema; select a different suffix instead of overwriting a previous test. Stop with Ctrl+C. Dispose of the database only after confirming it is dedicated to this synthetic preview.

1. Sign in as `site-a`, create a purchase request with an exact VND estimate.
2. In a separate browser context sign in as `manager-a`, return the request with a reason.
3. On the author session, select **Tải lại**, amend and resubmit. Reopen it in the manager session, check the new estimate, approve it, and inspect **Lịch sử xử lý**. There is no real purchase, stock release, debt or payment.
4. Sign in as `site-b` in a separate context to check project separation. A login on the same account revokes that account's previous session; a different account needs a different context.

## HTTP contract (same origin)

- `POST /api/session`: JSON `login,password`; rotates existing sandbox session. `GET /api/session`: current identity. `DELETE /api/session`: invalidates that token server-side across listeners. Session expires after one hour. Credentials are salted scrypt verifiers; PostgreSQL stores only session-token hashes. Expiration/revocation is enforced at request start; an already authenticated in-flight operation may finish. Current project membership and actions are still checked by the domain service on every write.
- `GET /api/projects`: authorized 50-row pages. `GET /api/workspaces/{workspace}/projects/{project}/materials`: 50 by default, max 100; `limit` and signed `after` supported. Both cursor signatures bind actor, route and the page parameters. Two listeners of the same installation need the same key and database.
- `GET .../materials/{request}`: scoped detail and most recent 20 audit/snapshot entries, with a truncation indicator. `POST .../materials`: existing domain actions, version and caller-generated UUID key; strict field sets, no client identity. The UI keeps an uncertain send in memory and retries with the exact same payload/key. Closing/reloading the tab loses the pending draft; there is no offline-write promise.
- All writes enforce the declared loopback Origin, capped request body, and no cross-origin CORS. Session cookies are HTTP-only and SameSite=Strict. No personal data is collected. This HTTP loopback configuration intentionally does **not** set Secure cookies; HTTPS, Secure cookies and production identity/rate limiting are prerequisites to online use.
- Waitress is used for the loopback runtime with four workers and finite connection/body/header bounds ([runtime knobs](https://docs.pylonsproject.org/projects/waitress/en/latest/arguments.html)). PostgreSQL connections are opened per request (not pooled); finite local limits are defensive defaults, not a capacity measurement.

## Evidence and the next release gate

CI keeps the 10 domain tests and adds HTTP and desktop/mobile Chromium journeys against PostgreSQL. Coverage includes cross-listener logout/expiry, cross-project refusal, signed pagination and current revocation, real migration 001→002 with an existing request, and a committed submission retried after the browser loses the response. The two listeners exercise shared state in one test process, not two separately managed production instances. There is no physical iPhone/Safari evidence.

Before any online pilot, replace synthetic identity with the approved provider and add production-grade session and admission controls, least-privilege DB grants, metrics and alerts, a bounded connection pool, tested backup/restore, and separately provisioned replicas. Do not merge, deploy or import source data based on this local test.
