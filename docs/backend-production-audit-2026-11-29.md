# FastCons rebuild: backend and data audit

**Date:** 29 November 2026 (Asia/Ho_Chi_Minh)

**Repository:** `haibui204-dev/cong-truong-crm`

**Baseline:** [`04681cf73a869be21a8a7cb528934be09a4dae96`](https://github.com/haibui204-dev/cong-truong-crm/tree/04681cf73a869be21a8a7cb528934be09a4dae96), the UI audit branch, not the older M0 on `main`.

## Decision

The current `pilot/` application has useful business correctness and authorization foundations, but **it is a local synthetic pilot, not an online service ready for large concurrent usage**. Keep the repository's intended **modular monolith + PostgreSQL** direction. First bound the work performed by each interaction, preserve transaction invariants during migration, and introduce explicit resource budgets and operational measurement. More application replicas alone would multiply several present bottlenecks.

The accompanying [production plan](production-capacity-plan.md) defines the target design, workload assumptions, fairness controls, SLO proposals, recovery requirements and delivery gates. No hosting tier, concurrent-user capacity or production response-time guarantee has been established by this audit.

## Evidence and boundaries

All 39 baseline files were verified by Git blob hash against the published commit. Review covered `pilot/server.py`, `commercial.py`, `payment_flow.py`, `backup.py`, the frontend request pattern, schema, tests and architecture documents. References below describe the baseline; subsequent fixes are identified explicitly.

Experiments used newly created temporary SQLite databases, generated credentials and loopback HTTP. No live FastCons, customer environment, production database or real account was exercised. Archived [growth results](benchmarks/2026-11-29-data-growth.json) include source fingerprints, fixtures, query counts, plans and raw timings. The [concurrency results](benchmarks/2026-11-29-concurrency.json) record their own fingerprints and limitations. Scripts and reproduction commands are in [tests/performance](../tests/performance/README.md).

The current server deliberately binds `127.0.0.1`, accepts only loopback hosts and checks the HTTP origin. Findings labeled **P1** are blockers to exposing this architecture as a broadly concurrent online service; they do not imply that the current isolated sandbox is publicly reachable.

## Findings and disposition

| ID | Priority | Evidence and effect | Disposition |
|---|---|---|---|
| BE-01 | P1 availability | Commercial create takes `BEGIN IMMEDIATE` before reading the JSON body. One incomplete authenticated body holds the database writer slot across all projects. | Fixed in this change: parse the bounded body before beginning the transaction; regression verifies an unrelated writer can proceed. Production deadlines and admission controls remain necessary. |
| BE-02 | P1 resource control | `Sandbox` uses `ThreadingHTTPServer`; no active-request cap, socket deadline or per-user/project admission budget. Each API request opens a SQLite connection. | Production runtime, ingress, bounded admission and finite pool/request budgets required. |
| BE-03 | P1 concurrency | SQLite writes serialize globally. The fresh database uses rollback journal mode; connections wait up to five seconds for locks. | PostgreSQL migration with explicit aggregate/row locking and preserved financial/state invariants. WAL alone does not remove the single-writer limit. |
| BE-04 | P1 identity | Every validly shaped login runs synchronous scrypt. No login work cap, account disable/recovery/MFA, global revocation or production origin/cookie configuration. | Mature account system or managed identity; bounded authentication work and explicit account lifecycle. |
| BE-05 | P1 retry safety | Create endpoints generate a new ID on every call and ignore `Idempotency-Key`. A response lost after commit can lead to a duplicate create on retry. | Scoped persisted idempotency contract; keep current voucher/recognition uniqueness protections. |
| BE-06 | P1 growth | Manager refresh launches 14 GETs, worker refresh nine; full lists and histories expand per-record queries. A 5,000-record fixture produced 30,043 SELECT executions and 17.76 MB for a manager refresh. | Lazy module reads, bounded pages, summary endpoints, batch authorization/action evaluation and on-demand history. |
| BE-07 | P1 for expansion | Project routes accept only `[A-Z]`; no production provisioning, workspace dimension or versioned schema migration. A valid `AA` project lists successfully but its project routes return 404. | Stable opaque IDs, explicit organization scope, durable grants/revocation and versioned migrations. |
| BE-08 | P2 robustness | Escaped unpaired Unicode surrogates pass JSON parsing and can raise `UnicodeEncodeError`, closing a request without a structured response. | Fixed in this change: reject text that cannot be encoded as UTF-8 at the JSON boundary; retain valid Vietnamese and emoji input. |
| BE-09 | P1 launch gate | Request logging is disabled; all SQLite operational errors become the same 503. There are no SLO metrics, readiness/drain contracts, protected scheduled backups or demonstrated production RPO/RTO. | Redacted observability, classified errors, versioned deployment/migration and restore drills before real use. |
| BE-10 | P2 data migration | Foreign keys link an obligation to a proposal/revision but do not correlate their project IDs or enforce equality to the approved amount. A foreign-key check alone also cannot prove aggregate non-overpayment. | Preserve API checks and add appropriate scoped constraints plus transactional reconciliation for imports, migrations and every writer. This is a direct-writer risk, not a demonstrated HTTP authorization bypass. |

**Source map:** [request parsing, dispatch, login and commercial route](https://github.com/haibui204-dev/cong-truong-crm/blob/04681cf73a869be21a8a7cb528934be09a4dae96/pilot/server.py#L370-L470); [database and initialization](https://github.com/haibui204-dev/cong-truong-crm/blob/04681cf73a869be21a8a7cb528934be09a4dae96/pilot/server.py#L141-L176); [financial paths](https://github.com/haibui204-dev/cong-truong-crm/blob/04681cf73a869be21a8a7cb528934be09a4dae96/pilot/server.py#L681-L752); [commercial lists and inbox](https://github.com/haibui204-dev/cong-truong-crm/blob/04681cf73a869be21a8a7cb528934be09a4dae96/pilot/commercial.py#L121-L148); [workspace refresh](https://github.com/haibui204-dev/cong-truong-crm/blob/04681cf73a869be21a8a7cb528934be09a4dae96/pilot/ui.js#L130-L150).

### Two concrete request-handling defects

For BE-01, a single request sent headers and one byte of its declared commercial-create body. Once the handler reached body reading, another SQLite connection could not acquire a write transaction: its bounded 100 ms probe returned `database is locked` after 103.1 ms. Completing the original body produced HTTP 201 and released the writer slot. This demonstrates a specific transaction-scope defect, independently of throughput assumptions.

The correction moves body parsing before lock acquisition. Permission and workflow checks dependent on current database state remain part of the request's authorized transaction. An incomplete client can still occupy a request thread in this development server; the fix does not supply the missing production deadline or connection limit.

For BE-08, a JSON-escaped unpaired surrogate in a login password caused the request thread to fail during UTF-8 encoding. Boundary validation now returns a controlled 400 before hashing or persistence. This is distinct from a general catch-all exception handler: unexpected faults still need classified, redacted production telemetry.

### Concurrency migration is a correctness change

The current global SQLite write lock protects checks such as remaining obligation balance followed by payment insertion. A mechanical PostgreSQL translation can remove that accidental serialization. Two transactions must not both observe the same available balance and then over-allocate it.

Lock the relevant obligation/approval aggregate, recheck role, state, version and remaining balance, and commit the business write, immutable event and outbox record together. Use uniqueness for duplicate recognition/vouchers and conditional version updates for stale edits. A cross-row total cannot be protected by an ordinary `CHECK` constraint alone. Exercise these races through independent database connections after migration. [PostgreSQL locking](https://www.postgresql.org/docs/current/explicit-locking.html); [constraint limitations](https://www.postgresql.org/docs/current/ddl-constraints.html).

## Measured data-growth behavior

The fixture contains N tasks, proposals, technical cases, payment cases, commercial cases, travel requests and correspondence records in project A, plus separate-project sentinels. Proposal, technical and commercial histories have two revisions; commercial cases span three kinds, with role-based visibility. Data is synthetic and seeded directly for read-path analysis; this is not evidence that bulk imports or write APIs can sustain the same volume.

| Records per main module | Database bytes | Manager refresh GETs | SQL SELECT executions | Uncompressed JSON bytes | Sum of serial endpoint medians |
|---:|---:|---:|---:|---:|---:|
| 100 | 704,512 | 14 | 644 | 371,811 | 24.141 ms |
| 1,000 | 4,874,240 | 14 | 6,044 | 3,562,290 | 90.562 ms |
| 5,000 | 23,179,264 | 14 | 30,043 | 17,764,611 | 428.556 ms |

Each endpoint had one traced sample for query counts and three untraced timing samples after that warm-up. **The last column adds separate sequential HTTP measurements; it is not concurrent browser page-load time.** It excludes WAN, TLS, rendering, production storage and representative contention. Small timing samples support diagnosis, not statistical p99 claims. JSON sizes are uncompressed application bytes, not measured wire transfer after compression.

At 5,000 records per main module:

| Read path | Visible result rows | SELECT executions | JSON bytes | Median local HTTP time |
|---|---:|---:|---:|---:|
| Tasks, manager | 5,000 | 3 | 1,970,000 | 23.603 ms |
| Technical, manager | 5,000 | 5,003 | 5,395,286 | 104.179 ms |
| Payment cases, manager | 5,000 | 10,003 | 2,182,786 | 65.456 ms |
| Inbox, manager | 15,833 | 10,003 | 2,060,780 | 89.403 ms |
| Commercial, manager | 1,666 | 5,002 | 1,896,467 | 61.994 ms |

The role-dependent commercial row count matters: the manager does not see all three case kinds. A user allowed to see every own commercial case has a more expensive path; archive details include that measurement. Query counts include authentication reads but exclude seed/login operations, PRAGMAs and transaction commands.

### Why work grows

Payment list serialization executes history and role queries per case. Technical lists fetch history per case. Commercial serialization reads actor/action context, revisions and events per visible dossier. Inbox processing checks commercial roles and event actors for each candidate even when many candidates yield no actionable item. The database queries are local and individually cheap here, but the pattern would also multiply network round trips if copied directly to a remote database.

`EXPLAIN QUERY PLAN` shows whole-table scans for several inbox branches and temporary sorting for some list orders. Existing project indexes are valuable; they do not cover every assignee/state/sort access path. Choose composite or partial indexes from the final bounded PostgreSQL queries and validate with representative `EXPLAIN (ANALYZE, BUFFERS)`. Do not add an index to every column or run expensive analysis on production by default.

The next UI/backend performance change should load the authorized context, a compact inbox summary and the active module, with a default page of 50 and server-enforced maximum of 100 proposed for validation. Lists should contain summary fields; detail/history and option search should be separate bounded endpoints. Repeated role checks should be batched. The total SQL work per page must stay approximately constant as unrelated history grows.

**A page of finance rows must not be presented as the whole-project total.** When adding aggregate dashboards, supply authorized server-calculated totals separately from detail pages, with clear cutoff/snapshot semantics. Search, counts, exports and cached values require the same permission scope as records.

## Bounded connection probe

The separate probe created a fresh database with 100 read-fixture tasks. It made 128 requests per phase at 1, 4, 16 and 32 concurrent clients. Reads requested the task list; writes repeatedly updated independent tasks with valid versions. Login ran once outside timed phases. The load generator and application shared one process/host, and every request used a new TCP connection.

| Clients | Read p95 | Read responses / attempts | Write p95 | Write responses / attempts |
|---:|---:|---:|---:|---:|
| 1 | 1.807 ms | 128 / 128 HTTP 200 | 1.328 ms | 128 / 128 HTTP 200 |
| 4 | 21.693 ms | 128 / 128 HTTP 200 | 6.122 ms | 128 / 128 HTTP 200 |
| 16 | 1,091.931 ms | 128 / 128 HTTP 200 | 1,029.266 ms | 127 / 128 HTTP 200; 1 reset |
| 32 | 1,626.567 ms | 128 / 128 HTTP 200 | 1,063.933 ms | 114 / 128 HTTP 200; 14 resets |

Latencies include failures and connection establishment. At 16/32 clients, TCP-connect p95 was about one second; the observed server inherited a listen backlog of five and HTTP/1.0. This is evidence that connection handling substantially influenced the tail. It is **not evidence that every slowdown was a database lock wait, nor that production fails at 16 users**. There were no observed HTTP 503s in these phases. No uncontrolled connection flood was performed.

Final SQLite integrity and foreign-key checks passed. The database contained 497 committed status-change events, matching the 497 acknowledged successful writes. A request-response reconciliation in this run does not replace a general lost-response/idempotency design.

A closed-loop generator issues less work when responses slow down. Future capacity acceptance therefore needs a separate, sufficiently provisioned generator with an open arrival-rate workload, as well as representative browser journeys. [k6 open/closed workload explanation](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/open-vs-closed/).

## Data correctness, authorization and analytical meaning

The synthetic growth fixture passed integrity/foreign-key checks, six cross-project access-denial checks at every scale and an inbox scope check. At the largest scale, 833 recognized obligations totaled **749,700,000 VND**; recorded allocations totaled **499,800,000 VND**; remaining balance was **249,900,000 VND**. These agree with independently calculated fixture expectations. This verifies those paths for this fixture, not every permission or financial case.

The current API correlates project, approval and amount before recognizing obligations, but the schema does not encode every such relationship. A new importer or direct SQL writer could satisfy existing foreign keys while associating an obligation with another project's approved proposal or a mismatched amount. Production migrations and imports must use the same invariant boundary, with scoped relationships/constraints where expressible and explicit reconciliation where not. Passing `foreign_key_check` is necessary evidence, not a complete business-integrity certificate.

Preserve the distinction between a proposal, an approved workflow, a recognized obligation and a recorded payment allocation. An approval is not evidence that money left a bank account. Dashboard totals and exports must share documented definitions and authorization. A multi-request screen can combine values from different instants; financial reconciliation needs an explicit server-side snapshot/cutoff contract.

The current pilot displays bounded per-obligation amounts and does not sum project-wide financial totals in JavaScript. No current rounding bug was found in that path. Future aggregates need exact transport: a pure arithmetic probe with 9,008 individually valid amounts (9,007 at the maximum and one 1 VND below it) yields exactly 9,007,999,999,990,991 VND, but parsing that JSON number as JavaScript `Number` produces 9,007,999,999,990,992. Decimal-string JSON and `BigInt` preserve the value. This is a future aggregate-contract requirement, not evidence of incorrect totals in the tested fixture. See the [integer boundary probe](../tests/performance/money_integer_boundary.js) and [recorded result](benchmarks/2026-11-29-money-integer.json).

Production data work must also cover membership revocation without deleting historical actor references, explicit lifecycle states, upgrade paths for populated old databases, history growth and archival, and returned payment/travel flows that currently lack a full revision/resubmission path. These are release-scope decisions, not features implied by a fast API.

## Foundations to retain

- Server-side membership and object access checks, parameterized SQL and enabled foreign keys.
- Optimistic versions, immutable submitted revisions/decisions/events and tested separation of duties.
- Integer VND, duplicate obligation/voucher controls, over-allocation checks and commit-before-success behavior.
- Random session tokens stored as hashes, server-side expiry, HttpOnly/SameSite cookies and origin restrictions appropriate to the local pilot.
- Strict JSON object/body limits, bounded business text, restricted static assets and browser security headers.
- Isolated backup tooling that refuses overwrite, checks integrity/references/over-allocation and removes sessions from restored copies.

These are useful contracts for the production migration. The local backup utility is not yet scheduled off-host backup, PITR, failover or a proven restoration objective.

## External architecture facts

Python's documentation explicitly does not recommend `http.server` for production. SQLite documents a single writer, including in WAL mode; WAL can improve reader/writer overlap but does not turn the file into a distributed multi-writer database. PostgreSQL connection limits allocate resources and should be budgeted, not raised as a substitute for query optimization or admission. [Python](https://docs.python.org/3.12/library/http.server.html); [SQLite WAL](https://www.sqlite.org/wal.html); [PostgreSQL connection configuration](https://www.postgresql.org/docs/current/runtime-config-connection.html).

## Functional verification of this change

The candidate passed **25 server/recovery tests**, **3 payment-policy tests** and **7 JavaScript/model tests** locally. The two new regressions cover incomplete commercial bodies and invalid Unicode while retaining authorization and valid Vietnamese/emoji behavior. The incomplete-body regression fails on the baseline and passes after the fix. JavaScript syntax, benchmark Python syntax, archived JSON parsing and local report links were checked.

The existing GitHub Actions functional/browser workflow now also runs for PRs targeting `audit/**`, so this stacked backend review receives the same gate as sprint PRs. Performance probes remain manual diagnostic evidence rather than machine-dependent throughput assertions in CI. The PR's checks identify the published commit and remote result; local verification does not imply browser or production load coverage.

See the [production plan](production-capacity-plan.md) for prioritized implementation and validation gates. This audit and its fixes remain reviewable branch work; production rollout and real-data use are separate decisions.
