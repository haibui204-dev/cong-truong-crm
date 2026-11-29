# FastCons rebuild: production capacity and reliability plan

**Planning date:** 29 November 2026 (Asia/Ho_Chi_Minh)

**Status:** proposed engineering plan; no deployment or production capacity certification.

**Evidence:** [backend/data audit](backend-production-audit-2026-11-29.md) of source `04681cf73a869be21a8a7cb528934be09a4dae96`, plus two focused request-handling fixes in this branch.

## 1. Production outcome and assumptions

The goal is a responsive construction workflow system in which ordinary users can read, submit and review work without a large project, export or login surge consuming everybody else's capacity. Correct approvals, exact money, project access and recoverable records remain release requirements at every load level.

Keep the already selected **Python modular monolith + PostgreSQL** design. First prove a complete production vertical slice and its invariants; split services only when independent scaling, ownership or fault isolation justifies the extra operations. A switch to async code, a larger VM or Kubernetes does not establish capacity by itself.

The initial planning unit is one organization with multiple projects. If multiple organizations share the service, workspace isolation becomes a mandatory schema and authorization boundary before onboarding the second organization. A project is not automatically a separate legal tenant. Fairness applies to authenticated users and projects immediately, and to organizations when present.

| Input still to agree | Working assumption for this plan | Why it changes sizing or design |
|---|---|---|
| Active usage | Model 100, 1,000 and 10,000 simultaneously active users as scenarios, not a forecast | Registered accounts and idle sessions do not specify request demand |
| Interaction rate | One refresh-equivalent interaction per active user per 30 seconds; 3x correlated burst | Morning login, deadlines and refresh-after-write can correlate arrivals |
| Location | Validate from the users' actual Vietnam/mobile network and chosen hosting region | Local API timing excludes WAN and device rendering |
| Data | Synthetic growth/skew representing the agreed 12-month horizon, including history | Number of projects alone misses large projects and accumulated revisions |
| Attachments | Size, count, versions and retention unspecified | Object storage/egress and scanning may exceed transactional data costs |
| Availability and recovery | Proposed targets below; require business acceptance | Durability and disaster recovery affect cost and failover architecture |
| Budget/team | Unspecified | Prefer managed hosting and managed PostgreSQL; do not invent monthly cost or delivery dates |

This plan can be implemented without accepting its largest scenario as an immediate commitment. Select a launch envelope, test it and publish the measured supported envelope before increasing enrollment.

## 2. Target architecture

```mermaid
flowchart TD
  U["Web and mobile browsers"] --> E["TLS ingress and admission"]
  E --> A["Stateless modular API replicas"]
  A --> D["PostgreSQL primary and outbox"]
  D --> W["Bounded background workers"]
  A --> F["Private attachment storage"]
  W --> F
  D --> B["Protected backup and PITR"]
  A --> O["Metrics, traces and redacted logs"]
  W --> O
```

**Ingress and API.** Use a supported production WSGI/ASGI runtime behind TLS ingress. Select the framework through a vertical-slice parity exercise, considering authorization, validation, migrations, session handling, testability and operating knowledge. Preserve the current domain rules and tests; do not mechanically wrap the development handler and call the migration complete. Deploy stateless replicas with readiness checks, graceful draining and immutable versioned artifacts. Two replicas across failure domains are a starting availability topology; N-1 peak-load and dependency failure tests determine whether it works.

The edge needs size/header limits, an idle-read policy, an actual total request-body deadline where supported, maximum connection counts and trusted-origin/proxy handling. NGINX's `client_body_timeout`, for example, measures gaps between reads, not the total time allowed for a slowly trickled body. Buffer small JSON before acquiring database resources; set application deadlines too. [Python production warning](https://docs.python.org/3.12/library/http.server.html); [NGINX body timeout](https://nginx.org/en/docs/http/ngx_http_core_module.html#client_body_timeout).

**Identity.** Prefer managed OIDC identity or a mature account system with provisioning, disable/recovery, privileged-role MFA and prompt session revocation after access changes. Use Secure/HttpOnly cookies, an explicit SameSite/CSRF policy and verified canonical origins/proxy trust. Cap login work and active sessions; schedule indexed expiry cleanup. Credentials and signing keys need protected storage and rotation. Keep domain authorization in the application even when authentication is external.

**Transactional storage.** Use managed PostgreSQL with a provider-supported version, private networking, least-privilege roles and a bounded connection pool. Keep authoritative permissions, workflow decisions, obligations and payment allocations in this database. Critical reads after a write use the primary. A later read replica can serve explicitly stale analytical workloads after lag is measured; it must not silently serve the next approval or balance decision.

**Background work.** Start with a durable outbox table and bounded workers when notifications, exports, scanning or integrations are introduced. Save the domain change and outbox row in the same transaction. Workers claim bounded batches, acknowledge completion, retry with limits and deduplicate effects. Delivery is at least once; an external side effect can happen before a worker crashes, so database claim locking alone cannot make delivery exactly once. A managed broker is an optional next step when backlog, throughput or independent consumer needs justify it. [Transactional outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html).

**Attachments.** Store metadata and authorization in PostgreSQL, binary files in private object storage. Authorize upload intent, enforce size/type, quarantine and scan before release, and verify access for downloads. A download gateway can preserve per-download authorization. Short-lived signed URLs are an option only after their revocation/expiry semantics are accepted. Reconcile storage inventory with metadata and backup retention. Large uploads and downloads should not occupy an application database transaction.

**Optional shared infrastructure.** Introduce Redis for a demonstrated shared limiter, short-lived cache or coordination requirement; never make it the source of financial truth. A limiter can instead be supplied by a capable gateway. Add PgBouncer when connection churn or replica count warrants it and test transaction-pooling compatibility. Neither cache nor pooler compensates for unbounded queries.

## 3. Bound the work of every interaction

### Read contract

Change initial navigation to authorized context/inbox summary plus the active module, targeting **no more than three application reads** in the steady navigation path. Session/bootstrap, a mutation itself, attachment traffic and deliberate detail requests must be counted separately. The current manager's 14-GET refresh is a measured baseline; the three-read target is an engineering proposal.

Lists should default to 50 rows with an enforced maximum of 100, stable cursor pagination, whitelisted server-side filters/sort and bounded text search. Paginate revision/event history separately. Option selectors should search authorized results instead of downloading all suppliers or accepted technical cases. Cursor keys must include a deterministic tie breaker, such as `(due, id)`, and scope must be revalidated on every page. A cursor is not an authorization grant.

Bind cursors to the authorized scope, filter and sort. Deterministic order does not create a snapshot: changing a due date or status can move a record between pages. Define ordinary browsing as a live view that can be refreshed, without promising an immutable complete set across edits. Financial reconciliation and exports need a common database snapshot, materialized report version or proven immutable-event cutoff for every page and its totals; an `as_of` label alone does not establish consistency.

Set a provisional **100 KB uncompressed JSON budget per ordinary list page**, excluding intentional detail/attachment content. Measure a constant query budget per endpoint; propose at most ten SQL statements for an ordinary list page, including authorization, with specific documented exceptions. These are review gates, not a promise that ten individually expensive statements are fast. Query plans, rows examined and bytes returned still matter.

Batch roles and permissible actions, use joins or bounded prefetch, and remove per-case history expansion. Preserve current object-level visibility when optimizing; a faster query that exposes an invisible case is a failed change. Update only affected rows and summaries after writes, coalesce duplicate reads, cancel obsolete browser requests and isolate module errors so one optional panel does not block the whole workspace.

### Data model and analytical accuracy

Use stable opaque project/dossier IDs. Version schema changes and rehearse upgrades on populated previous versions. Introduce workspace IDs where the agreed product scope requires them, including tenant-scoped uniqueness and cross-table relationships. Carry verified scope into caches, search, jobs, downloads, exports and aggregate queries. Database row-level security can be an additional control if implemented with a non-owner, non-superuser application role without `BYPASSRLS` and correctly scoped transaction context; it does not replace authorization tests. Never leave per-user scope in pooled session state accidentally. [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html).

Keep UTC instants and Asia/Ho_Chi_Minh business dates explicit. Distinguish submission, approval, obligation recognition and recorded allocation in the data dictionary. Separate list pages from totals. Financial reports require an authorized server-side snapshot or declared cutoff; independently fetched modules otherwise describe different instants.

Each obligation's paid amount and available balance must include **all valid allocations**, even when its voucher/history detail is paginated. Every writer, including import and migration tools, must enforce project/proposal/approved-amount correlation and non-overpayment. Use scoped foreign keys/uniqueness where possible, and transaction logic plus reconciliation for rules that cross rows; a successful foreign-key check does not prove those business invariants.

Use exact integer/decimal arithmetic for financial aggregates. Current bounded per-obligation values fit JavaScript's exact range, but future project/organization sums need a decimal-string JSON contract and exact client formatting. Check database aggregate overflow/type behavior and avoid conversion back to floating point. Define snapshot freshness and reconciliation checks independently of screen response speed.

Proposed analytical read-model freshness is **p95 within 60 seconds** for ordinary summaries, with an explicit `as_of` timestamp. Approval eligibility, version checks and available balances are synchronous authoritative reads. Track review cycle time (median/p90), overdue actionable work, return/resubmission rate and completion throughput; document event definitions and denominators before comparing projects. Do not place a large analytical scan in the interactive request path.

### Transaction and retry contract

Parse and validate bounded input before lock acquisition. Within a short transaction, recheck current permission/state, lock the relevant aggregate or perform an atomic version-conditional update, enforce uniqueness/balance rules, and append audit/outbox records. Perform no remote calls while holding a database transaction. Use a consistent lock order; bounded retries must restart the full transaction when the selected isolation level requires it. [PostgreSQL locks](https://www.postgresql.org/docs/current/explicit-locking.html); [constraints](https://www.postgresql.org/docs/current/ddl-constraints.html).

For creates and other retryable effects, persist `(workspace/project, authenticated principal, operation type, idempotency key)`, a canonical request fingerprint and the completed response atomically with the effect. The same key/body returns the original outcome; a different body with the same key is rejected. Define key retention and an operation-status endpoint for ambiguous mobile timeouts. Financial business uniqueness must remain effective after idempotency records expire. A version conflict requires refreshed state and user resolution rather than a blind replay.

Enforce uniqueness of the active scoped idempotency key in the database. Simultaneous duplicates must receive the same completed outcome or a bounded in-progress response, never execute a second effect. Recheck **current** authentication and resource access before disclosing a stored response or operation status; a formerly authorized key must not bypass a later membership revocation.

## 4. Capacity model: users, requests and connections

Do not equate accounts, signed-in sessions, active users, open sockets, requests in flight and database sessions. They consume different resources. For a proposed workload:

`refresh RPS = active users / seconds per refresh × reads per refresh`

The scenarios below contain only manager-style refresh traffic. Add mutations, searches, logins, jobs and attachment work using their own measured rates and costs before sizing a deployment.

| Active users (assumed) | Refreshes/s at one per 30 s | Current 14-read pattern RPS | Proposed 3-read pattern RPS | Proposed pattern at 3x burst |
|---:|---:|---:|---:|---:|
| 100 | 3.33 | 46.7 | 10 | 30 |
| 1,000 | 33.33 | 466.7 | 100 | 300 |
| 10,000 | 333.33 | 4,666.7 | 1,000 | 3,000 |

Reducing 14 reads to three would reduce this particular request count by 78.6%. That does not establish an equivalent CPU, cost or latency improvement: the contents and query costs must also shrink. A single endpoint that aggregates the same 14 unbounded operations would retain the underlying problem.

For a stable measured interval, **average** in-flight work is approximately arrival rate multiplied by **mean** time in that stage. At an *assumed* 300 requests/s and 200 ms mean request time, the average is 60 requests in flight. If mean connection-held database time is *assumed* 50 ms/request, the average DB occupancy is 15. These are arithmetic examples; neither number sizes a pool, and substituting p95 for the mean would be incorrect. Burstiness, tail latency, hot-row serialization, locks and CPU/I/O determine the actual limits.

### Explicit connection budget

Without a pooler, calculate:

`web replicas × processes per replica × maximum connections per process + all job pools + operations/migration reserve ≤ tested database connection budget`

Count overflow connections, rolling-deployment surge and every service/process. For illustration only, a tested budget of 60 could be allocated as follows:

| Consumer | Example cap |
|---|---:|
| At most 4 normal API replicas × 2 processes × pool maximum 5 | 40 |
| 2 worker processes × pool maximum 2 | 4 |
| Monitoring, migration and operations reserve | 6 |
| One extra API replica during rollout | 10 |
| Total including rollout | 60 |

This is not a recommendation to purchase four replicas or configure 60 connections. Actual limits must be measured on the selected database. Autoscaling beyond four normal replicas in this example requires a new allocation; otherwise it spends the rollout reserve. PostgreSQL allocates resources based on connection settings, and a larger `max_connections` is not proof of greater throughput. [Connection configuration](https://www.postgresql.org/docs/current/runtime-config-connection.html).

The ledger is a cap on **all live processes**, including old instances still draining: at most five API replicas in total during rollout, and four total worker database connections including any worker-rollout overlap. A desired replica count or nominal surge setting is not enough. Enforce these live caps, reserve additional budget, or serialize rollouts so draining processes cannot exceed the allocation.

If PgBouncer is introduced, maintain **two** ledgers: application-to-pooler client connections and pooler-to-PostgreSQL physical connections. Sum physical pools across pooler instances and database/user combinations; cap both client admission and server pools. Do not double-count client pools as PostgreSQL sessions or assume one pooler's cap is global. Test session state, prepared statements and cursors against the chosen mode. [PgBouncer configuration](https://www.pgbouncer.org/config.html); [feature compatibility](https://www.pgbouncer.org/features.html).

### Resource scaling and long-lived clients

Establish the per-replica safe throughput from the real mixed workload with acceptable p95/p99 and resource headroom. Then require `(replicas - 1) × tested safe throughput per replica ≥ agreed peak` if N-1 operation is part of the target; separately verify the database and shared dependencies at that load. Reserve a measured margin rather than running at the first saturation point.

Scale application replicas for application saturation, not automatically for slow database queries. Monitor admission wait, inflight work and CPU together; restrict scaling when the database pool/locks are the bottleneck. Use maximum replica limits, cooldown and a scale-in drain policy. Queue workers have separate scaling and DB budgets.

The current product does not require a dedicated database connection for every signed-in browser. If SSE/WebSockets are introduced, test their idle connection count, memory, file descriptors and reconnect bursts separately from ordinary RPS. Authenticate/revalidate streams, apply caps and reconnect jitter, and release database connections between events. Minimal invalidation events can trigger an authorized bounded read; push messages should not bypass permissions.

## 5. Fairness and controlled overload

Implement a global capacity cap together with authenticated-user and project/organization quotas. Use separate sustained rates, burst allowances and maximum concurrent work. Cost-weight expensive operations; one report should not consume the same token as a tiny record read if measured costs differ materially. Per-IP controls can supplement abuse handling, but office and mobile users may share an address, so IP alone is not fair allocation.

Reserve interactive application/DB capacity for reads, submissions and decisions. Put exports, imports, attachment scanning and integrations into separately bounded queues/workers. Use project-aware scheduling and per-project job concurrency to keep a large backlog from monopolizing workers. Queues need maximum length, maximum age, retry limits and a recoverable failed-job path; an infinite queue turns overload into a long outage.

Reject documented caller-quota excess with **429**, and global service exhaustion with **503**. Give a meaningful `Retry-After` when a retry is appropriate. Count overload of legitimate within-budget traffic as a bad user outcome. Reject before expensive authentication hashing, SQL or report generation when the relevant limit can be evaluated safely. A shared limiter must use atomic state or gateway enforcement; approximate framework cache throttling is not a hard global concurrency control. [DRF throttle limitations](https://www.django-rest-framework.org/api-guide/throttling/).

Use exponential backoff with jitter, a small retry count and an overall deadline, with retry ownership at one layer. Automatically retry only safe/idempotent operations under the documented contract. Preserve the user's draft and show whether a submission's result is unknown. During overload, defer optional analytics and background work while preserving authoritative decisions; stale financial eligibility must never authorize a write. [Google SRE overload guidance](https://sre.google/sre-book/handling-overload/).

Initial **tuning proposals**, to be validated per route: pool acquisition no more than 100 ms; lock wait no more than 200 ms for ordinary interactive work; statement budget around one second; total application deadline around two seconds. Deadlines must compose from a remaining request budget, not restart for each query. Expensive work moves to a job with its own deadline. These values are starting hypotheses, not blindly applied defaults.

Fairness acceptance should compare a quiet project's p95 under its normal load with and without another project's intentionally excessive report/export load. Propose no more than 20% relative degradation while staying within the absolute route SLO and with no correctness failures. Define both workload and fair shares before running this test; quotas must accommodate the promised envelope of a legitimately large customer.

## 6. SLOs, telemetry and data operations

All values below are **proposed launch objectives**, not measured current performance or contractual guarantees.

| Objective | Proposed target | Measurement boundary |
|---|---|---|
| Eligible interactive request success | At least 99.9% over a rolling 30 days | Good outcomes / eligible requests observed at ingress; include upstream timeouts/resets, unexpected 5xx and overload of legitimate within-budget traffic; expected validation/authorization/conflict outcomes classified separately |
| External reachability | At least 99.9% successful scheduled probes over 30 days | Independent probes from agreed user regions test DNS, TLS, connect and minimal authorized journey; missing observations are investigated, not counted as successful |
| Ordinary reads | p95 ≤300 ms; p99 ≤1,000 ms | Ingress receipt to complete API response; page/payload limits apply |
| Ordinary mutations | p95 ≤500 ms; p99 ≤1,500 ms | Through durable commit and response; external jobs measured separately |
| Visible module usable | p95 ≤2 seconds | Navigation/click to useful interactive content on an agreed device/network profile; report cold/warm paths separately |
| Asynchronous summaries | p95 freshness ≤60 seconds | Commit timestamp to visible authorized analytical projection; show `as_of` |
| Notifications/job delivery | Defined per job class; start with p95 ≤30 seconds for ordinary notifications | Durable enqueue to accepted delivery attempt; external provider failure separately reported |
| Correctness | Zero unauthorized disclosures, duplicate financial effects or invariant violations in release testing | Hard release gates, not tolerable error-budget events |

The API success objective is request-based; it must not be translated into a downtime-minute guarantee. Ingress cannot observe client failures that never reach it, so external probes and first-party client telemetry separately cover reachability and real user outcomes, with sampling/coverage reported. Report latency by route and successful/failed outcome, and pair it with success rate so fast failures cannot improve the apparent service. Aggregate fleet histograms correctly; do not average percentiles. [SLO design](https://sre.google/workbook/implementing-slos/).

Instrument a request/trace ID across API, database and jobs. Collect traffic, p50/p95/p99, response bytes, rejected/queued work, pool acquisition wait, query/lock duration, deadlocks, open transactions, CPU/memory/I/O, worker queue age and retry counts. PostgreSQL normalized query statistics identify repeated/expensive queries. Keep user IDs, raw paths, tokens, request bodies and sensitive SQL values out of metric labels and logs; use controlled-cardinality route labels and protected sampled traces for detailed diagnosis. [OpenTelemetry](https://opentelemetry.io/docs/concepts/observability-primer/); [pg_stat_statements](https://www.postgresql.org/docs/current/pgstatstatements.html).

Dashboards should include response quality by route, project-size cohort and device/network profile, plus total capacity and error-budget burn. Alert on sustained user impact and saturation with named owner roles and runbooks. Authentication failures, abnormal exports and repeated denied access require a separate security signal without exposing credentials. Data-quality jobs should reconcile obligations/allocations, orphan references, duplicate business keys, audit continuity and stale outbox projections.

## 7. Recovery, change safety and operational ownership

Use protected off-host backups and continuous WAL/PITR, encryption with recoverable key custody, retention and monitoring of backup/WAL age. A replica is not a backup against accidental deletion or logical corruption. Restore into a clean environment and verify schema version, counts, constraints, audit sequence, balances, permissions and attachment references before declaring success. [PostgreSQL PITR](https://www.postgresql.org/docs/current/continuous-archiving.html).

Carry forward the pilot backup utility's session invalidation guarantee. A restore can revive previously revoked sessions/grants and pending jobs: invalidate restored sessions, reconcile access revocations against authoritative records, and keep outbound workers paused until side effects and deduplication state are reconciled. Retain recoverable object versions for the database PITR window and verify restored attachment contents, not only their metadata references, before reopening service.

Propose **RPO ≤5 minutes for a defined disaster-recovery scenario and RTO ≤60 minutes**, subject to business acceptance and timed drills. Define the scenario: single-instance failure, zone failure, region loss and malicious/corrupt writes have different recovery procedures. If acknowledged financial writes must survive ordinary primary failover with no loss, require and test a suitable synchronous durability/failover policy. Do not infer RPO zero from an asynchronous standby or from the backup target. A region-loss zero-data-loss requirement would require a separately assessed topology and latency/cost tradeoff.

Use staged releases, feature flags and expand/migrate/contract schema changes. Prove that old and new application versions can coexist during a rollout, then remove old columns only after the compatibility window. An application rollback cannot undo an irreversible database transformation; document forward repair/restore choices. Backup before destructive maintenance is necessary but not a substitute for a tested rollback plan.

Assign responsibility by role before launch: product/process owner for workflow definitions and enrollment; backend owner for invariants/migrations; platform operator for capacity, patching, secrets and recovery; data owner for retention, reconciliation and authorized exports; on-call owner for incident triage and communications. No real individual or staffing commitment is inferred here.

## 8. Validation and delivery gates

The local probes establish defects and growth patterns. They do not establish throughput, durability, availability, mobile performance or multi-tenant capacity. Test the production-shaped stack in an isolated synthetic environment with independent generators and enough generator headroom. Use open arrival-rate API load plus representative browser journeys; record dropped generator iterations and achieved arrival rate. A slowing closed-loop client can otherwise make an overloaded server appear to receive less demand. [k6 workload models](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/open-vs-closed/); [dropped iterations](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/dropped-iterations/).

| Gate | Required evidence |
|---|---|
| Correctness/parity | Existing workflow/authorization tests ported; independent-connection approval/version/overpayment races; idempotency after lost response; Unicode/input robustness; cross-scope lists, counts, cache, export and file checks |
| Data scale | Agreed 12-month cardinality and revisions, a deliberately large project, realistic state skew, cold/warm cache; bounded queries/payloads and finance reconciliation |
| Normal peak | 60-minute mixed workload at the agreed offered peak, route success/p95/p99 gates, generator headroom and no unbounded resource growth |
| Spike and overload | Planned 3x arrival burst for five minutes; distinguish any promised burst envelope from beyond-capacity tests; outside the envelope require controlled 429/503, bounded memory/queues and recovery within two minutes after load returns |
| Soak | Four-hour run with sessions, mutations and jobs; stable memory, pool use, queue age and correctness |
| Fairness | Excess work from one project alongside normal users; quiet-project p95 within the agreed relative and absolute limits |
| Failure | Required peak with an API replica unavailable; slow bodies, pool/lock exhaustion, worker crash after effect-before-ack, database failover and retry correctness |
| Recovery/change | Timed restore to a clean environment; measured RPO/RTO and reconciliation; populated-schema upgrade and rollback/forward-repair rehearsal |

Encode agreed route/error/invariant gates in the performance harness. Do not require ordinary SLOs at arbitrary overload beyond purchased capacity. Recovery and graceful degradation are the goals of that test. Do not run these scenarios against a live customer environment without an independently approved test window and scope.

### Prioritized work packages

These engineering items refine existing WP02/WP07 and relevant workflow packages; they do not replace the product backlog or its scope approvals. Effort and calendar dates require staffing and the chosen launch envelope.

| Package | Priority / owner role | Work and acceptance | Dependencies |
|---|---|---|---|
| PROD-01 | Immediate / backend | Two request-boundary fixes in this branch; focused regressions and existing suites pass | None |
| PROD-02 | Before load growth / frontend + backend | Active-module reads, bounded pages/history/options, batched roles; stable query/page budgets and authorized totals | API contract and retained permission tests |
| PROD-03 | Before online pilot / backend | Production runtime vertical slice, versioned migrations, opaque IDs, account lifecycle and scope model | Workflow/identity/scope decisions |
| PROD-04 | Before real writes / backend + data | PostgreSQL, aggregate locks, exact money, idempotency, immutable events; race/retry/reconciliation suite passes | PROD-03 |
| PROD-05 | Before online pilot / platform | TLS ingress, finite deadlines, bounded pools, health/drain, secrets and global/user/project admission | PROD-03/04; measured resource budget |
| PROD-06 | Before real operations / platform + data | Metrics/traces/logs, SLO dashboards, query stats, alert/runbook ownership | Instrumented production slice |
| PROD-07 | Before background work / backend | Transactional outbox, bounded fair workers, retry/deduplication and failed-job recovery | PROD-04/05 |
| PROD-08 | Before real documents / backend + platform | Private storage, authorized downloads, scan/quarantine, metadata/retention reconciliation | Identity/scope and data-retention decisions |
| PROD-09 | Before real data / platform + data | Protected backup/PITR; restore, failover, migration and financial reconciliation evidence | Production-shaped database and ownership |
| PROD-10 | Before enrollment / QA + platform | Peak, burst, soak, fairness, N-1 and failure gates; publish supported workload envelope | PROD-02 through relevant PROD-09 |
| PROD-11 | Controlled launch / product + operator | Small authorized pilot, monitor SLOs and data quality, expand only within measured envelope | Required gates passed and separate real-data/hosting decision |
| PROD-12 | Growth / engineering | Tune indexes/read models; add pooler/cache/replica or split a component only for measured bottlenecks | Telemetry, utilization and business demand |

**Immediate next engineering priority after the two fixes: PROD-02 and a production vertical slice for PROD-03/04.** They address the dominant work amplification and the concurrency semantics that infrastructure changes cannot safely solve alone.
