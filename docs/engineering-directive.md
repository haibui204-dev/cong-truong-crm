# Fastcons Rebuild Full Stack Production Directive

**Version 1 · 29 November 2026 · Asia/Ho_Chi_Minh**

Repository navigation: [Contributor instructions](../AGENTS.md) · [Parallel development across operating systems](parallel-development.md). The source-state observations below are pinned to the inspected `cec9782` candidate; this repository edition adds the collaboration baseline and QA branch coverage described in the parallel guide.

**Subsequent integration handoff:** [The 29 November integration candidate](integration-baseline-2026-11-29.md) succeeds the initial collaboration baseline and records the reviewed PR #11–14 stack. The source observations in section 2 remain historical; new dependent work follows the current branch and exact SHA in that handoff.

**Mandate:** Develop Fastcons rebuild into a dependable construction operations platform that stays responsive as projects, records and simultaneous activity grow. Every feature must preserve correct business decisions, exact financial records, access boundaries and recoverability while keeping work bounded and understandable for field users.

This directive governs future product, frontend, backend, data, platform and QA work for `haibui204-dev/cong-truong-crm`. Retain the selected Python modular monolith and PostgreSQL direction. Develop through complete, tested business workflows and expand production use only within a measured operating envelope.

**MUST** identifies a release requirement. **SHOULD** identifies the default approach; an exception needs a recorded reason, owner, evidence and review date. The numerical service targets and calendar bands below are planning proposals. The existing synthetic-data and draft-PR boundaries remain active until separately changed by the project owner. This directive does not itself authorize deployment, real-data import, external integration or merging.

## 1 Product purpose and scope

Fastcons rebuild should help a project manager identify blockers and responsible people, help a field engineer find the next action, and help a reviewer decide against the correct evidence and revision. The primary hierarchy remains company or workspace, project, work item or dossier, decision, execution and reconciliation. The home screen remains **Việc của tôi**. [Product scope](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/product-scope.md)

Prioritize access and business correctness first, recoverability and reliable operation next, then response quality, usability and feature breadth. A faster response must never come from weaker permission checks, incomplete financial totals or prematurely acknowledged writes.

Core scope includes projects and work, versioned requests and reviews, technical and commercial dossiers, counterparties, obligations and reconciliation, correspondence, private evidence, reliable notifications and operational reporting. New capabilities must solve an observed user problem and identify their accountable process owner.

Accounting ledgers, payroll, tax, bank execution, electronic invoicing, legally executed signatures, a sales CRM, FastCons synchronization and autonomous AI actions require separate product decisions. The application must remain useful when an assistant or external provider is unavailable. These boundaries carry forward the existing product scope.

## 2 Current engineering baseline

The following is a repository snapshot on 29 November 2026. Future work must refresh branch and PR state before selecting its base.

| Component | Verified position | Engineering consequence |
| --- | --- | --- |
| `main` | Early M0 at `0682560492fdc25398945ac1ae67953a578d7450` | It is not the latest pilot baseline. |
| Active pilot | Python and SQLite in `pilot/`; vanilla browser JavaScript; `site/` is the older browser-storage prototype | Production requires an intentional runtime and database migration. |
| Audit integration | `audit/ui-bugs-20261129` at `2a0ede584728801191cbf301b8c2287a9e20be9e`; PR #10 merged into this branch; PR #9 remains draft | Preserve the dependent branch history and distinguish integration from release. |
| Performance candidate | Draft PR #11 at `cec978260d034eca720de22bce5063159fcbf8d9` | Bounded lists and active-module reads are candidate work, not a production deployment. |
| Candidate CI | Run `46247982004` completed successfully for that head | This establishes the recorded synthetic functional/browser checks, not production capacity. |
| QA at inspected source baseline | PR bases `sprint/**` and `audit/**` | Add the actual integration and release branches to required CI when branch governance changes. |

Sources: [README](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/README.md), [PR #9](https://github.com/haibui204-dev/cong-truong-crm/pull/9), [PR #10](https://github.com/haibui204-dev/cong-truong-crm/pull/10), [PR #11](https://github.com/haibui204-dev/cong-truong-crm/pull/11), [candidate CI](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46247982004), [workflow](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/.github/workflows/pilot-qa.yml).

The production backlog must retain four concrete gaps. Returned payment cases and travel requests lack complete revision/resubmission lifecycles. The financial schema currently permits one project voucher record against one obligation, while the target requires separate evidence and allocations. Production account lifecycle, versioned upgrades and cross-replica operation are unfinished. Capacity, failover and recovery remain future gates. [UI audit](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/ui-audit-2026-11-29.md), [financial schema](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/pilot/server.py), [backend audit](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/backend-production-audit-2026-11-29.md).

## 3 Target architecture

Use one modular application with clear internal ownership, a production Python runtime, PostgreSQL as the transactional source of truth, stateless API replicas and independently bounded workers. Prefer managed services where they reduce operating burden within the agreed budget. Hosting region and topology must be selected using measured Vietnam network performance, recovery needs and data-handling requirements. [Existing architecture](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/architecture-and-delivery.md)

```mermaid
flowchart TD
  U["Web and mobile browsers"] --> E["TLS ingress and admission"]
  E --> A["Stateless Python API replicas"]
  A --> D["PostgreSQL and durable outbox"]
  D --> W["Bounded background workers"]
  A --> F["Private object storage"]
  W --> F
  A --> O["Metrics traces and redacted logs"]
  W --> O
  D --> B["Protected backups and recovery"]
```

| Module | Owns | Boundary to preserve |
| --- | --- | --- |
| Identity and access | Accounts, memberships, grants, sessions and revocation | Authentication never replaces object and action authorization. |
| Projects and work | Projects, milestones, tasks, assignment and acceptance | Work completion has its own meaning and evidence. |
| Requests and review | Templates, submitted revisions, routing and decisions | A decision applies to the exact revision and policy version. |
| Technical and commercial records | Domain-specific dossiers and accepted evidence relationships | A shared workflow mechanism cannot erase domain-specific checks. |
| Counterparties and reconciliation | Partners, obligations, evidence and allocations | Financial writes have one invariant boundary and exact arithmetic. |
| Documents | Object metadata, versions, quarantine and access | Files are private and linked to authorized business records. |
| Audit and delivery | Immutable events, outbox, notifications and integration jobs | Durable events and bounded retries preserve intent. |
| Reporting | Authorized read models, cutoffs and definitions | Reporting cannot independently alter financial truth. |

Keep HTTP handlers and browser components thin. Business commands, validation, authorization and transaction boundaries belong in explicit application/domain services. Imports, workers and administrative tools must use these same boundaries. A shared database is compatible with module ownership; it does not permit arbitrary cross-module writes.

Select the maintained Python framework and WSGI/ASGI runtime through one complete vertical slice. Evaluate authentication, migrations, validation, testing, pooling, operations and team familiarity. Preserve useful domain tests while replacing the development server. Python explicitly cautions against production use of `http.server`. [Python documentation](https://docs.python.org/3/library/http.server.html)

Introduce additional infrastructure only against a documented need. Redis requires a demonstrated cache or shared-limiter use; PgBouncer requires a connection-management need; read replicas require an explicitly stale read workload; a broker requires durable-delivery or consumer needs beyond the initial outbox; a separate service requires independent scaling, ownership or failure isolation. Kubernetes and a complete frontend framework rewrite are not launch prerequisites.

Each addition needs an architecture decision record describing the problem, alternatives, operational owner, failure behavior, scope controls, recurring cost and recovery/removal path.

## 4 Business and data invariants

### Workflow rules

Every workflow MUST have a versioned transition table defining the source state, authorized actor, required evidence, separation of duties, new state and audit event. Define relevant return, revise, resubmit, withdraw, cancel, reopen, delegate and replace-evidence paths before enabling the workflow for real use.

Submitted revisions and decisions MUST preserve historical meaning. A template or routing change applies according to an explicit version policy; it cannot silently rewrite an in-flight or accepted dossier. Corrections create linked revisions, supersession or compensating events. They do not overwrite the original evidence or reviewer.

Recheck current permission, source state and record version in the transaction that records the decision. A previously rendered button, assignment, signed cursor or retry key grants no authority. A stale version produces a controlled conflict and a recovery path. Deactivate users and memberships without deleting historical actor references; reassign pending work through an audited process.

Payment and travel return/resubmit gaps are mandatory completion work before those modules enter real operation. A workflow that claims to support correction must not leave a returned record without a valid next action. [Current gaps](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/ui-audit-2026-11-29.md)

### Financial rules

**Approval, obligation recognition and verified payment allocation are separate business events.** Approval does not establish bank settlement, legal issuance or accounting entry. The UI, API, permissions and reports must preserve this distinction. [Financial definitions](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/product-scope.md)

Implement separate `PaymentEvidence` and `PaymentAllocation` entities. One evidence item can support several allocations. Within one correctly locked transaction, enforce both the evidence amount available for allocation and each obligation's available balance. Lock all affected aggregates in a deterministic order. Maintain durable scoped business uniqueness independently of expiring retry records.

Define partial recognition, advances, retained amounts, valid offsets, corrections and reversals before including them in settled balances. Unverified or unallocated amounts remain visibly separate. The pilot's current recognition behavior must not be mistaken for this broader model.

Store and calculate VND exactly as integers; use appropriate exact decimals and explicit currency/rounding rules if other currencies are introduced. Transport potentially large financial amounts as decimal strings and format them without a lossy floating-point conversion. Test aggregate bounds as well as individual values.

Balance and paid calculations MUST include all applicable allocations even when displayed evidence/history is paginated. Financial reports and exports require a common database snapshot, materialized report version or proven immutable cutoff. A timestamp label alone does not make independently fetched totals consistent.

Example acceptance case: a verified evidence item of 10,000,000 VND allocates 4,000,000 and 6,000,000 to two valid obligations. A duplicate retry has no additional effect. A simultaneous attempt to allocate another 1 VND is rejected. An authorized correction preserves the original evidence and produces an exactly reconcilable result.

All writers must enforce the same rules, including migrations and imports. Scoped foreign keys and uniqueness constrain relationships; cross-row balance rules also need transactional logic and reconciliation. Migration from SQLite must explicitly preserve protections previously supplied by global writer serialization. [Backend audit](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/backend-production-audit-2026-11-29.md), [PostgreSQL locking](https://www.postgresql.org/docs/current/explicit-locking.html).

## 5 Access security and private documents

Make workspace ownership explicit in the production schema, even if launch serves one organization. Use project scope where applicable and narrower scopes for private administrative records. A project is not automatically a separate tenant. Before a second organization joins, prove separation across direct records, lists, counts, search, history, caches, exports, jobs, files and support/admin paths.

Use a mature identity lifecycle with controlled provisioning, account disablement and recovery, privileged-role MFA, session expiry and prompt revocation. Define Secure/HttpOnly cookies, SameSite/CSRF behavior, canonical origins, trusted proxies, secret custody and rotation. Bound expensive login work. Keep application authorization current even when authentication is delegated to OIDC.

Use least-privilege application and storage identities. Restrict database connectivity to authorized application, worker and operations identities through private or equivalently restricted networking. Verify TLS on service connections and encrypt databases, private objects and backups at rest, with controlled and recoverable key custody. If row-level security is adopted, test it under the actual non-owner runtime role without bypass privileges and with transaction-scoped tenant context; do not leak scope through pooled session state. PostgreSQL documents owner and privileged-role exceptions to RLS. [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)

Maintain a threat model and a version-pinned security requirements matrix. Use applicable OWASP ASVS controls as a proposed verification baseline, with business-logic and financial cases added. Record requirement, implementation, owner and test evidence; do not describe a checklist as certification. [OWASP ASVS](https://asvs.owasp.org/)

Private attachments are a release feature with their own lifecycle: authorize upload intent; bound bytes, file count and processing; validate type/content; quarantine and scan; release only clean authorized objects; preserve versions; log sensitive access appropriately; and reconcile object inventory with metadata. Store binary objects outside transactional tables and application local disks. Large transfers must not hold a database transaction.

Choose download semantics deliberately. A gateway can enforce current access on every download. If short-lived signed URLs are used, document the accepted revocation window and avoid treating an issued link as instantly revocable. Test expired, replaced, unscanned, oversized and cross-scope files. Object retention and version recovery must cover the database recovery window.

Dependency, secret and static-analysis checks belong in the delivery pipeline. An unresolved exploitable critical/high-severity issue in an enabled release path blocks launch unless the accountable security owner documents a reviewed mitigation and limited exception. Access leaks, financial corruption and invalid authorization cannot be waived as ordinary reliability-budget consumption.

## 6 API database and migration contracts

Publish an API contract before parallel frontend/backend implementation. It must define identifiers, authorized scope, pagination, filters, error codes, field validation, timestamps, money, version conflicts, idempotency, operation status and compatibility. Return a correlation identifier with controlled errors. Use stable opaque project and record IDs rather than demo naming assumptions.

Lists default to 50 records and enforce a maximum of 100. History and option selectors have separate bounded contracts. Filters and order are allowlisted. Cursors bind identity/scope, route, query shape and limit, and each continuation rechecks current access. Live browsing may move under concurrent edits; exact exports require the report snapshot contract.

Replicas must share the necessary protected session and signing configuration. The current sandbox generates a cursor signing key per process; production needs key identifiers, rotation and validity rules that work across replicas and rolling restarts. Test alternating replicas, expired cursors and key rotation. [Current server](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/pilot/server.py)

For retryable commands, persist an idempotency key unique within the workspace or project, authenticated principal and operation type, together with a canonical request fingerprint and committed outcome atomically with the business effect. Concurrent duplicates receive the same outcome or a bounded in-progress response. Reuse with different input is rejected. Recheck current access before disclosing a replay or operation status. Define retention without weakening permanent business uniqueness.

Parse bounded input before locks; then check current authority/state, lock or conditionally update, enforce invariants, append audit/outbox and commit. Do not call remote services while holding the transaction. Retry the complete transaction only for understood transient cases with bounded attempts and one overall deadline. Independent PostgreSQL connections must test conflicting decisions, over-allocation and duplicate effects.

Critical post-write reads, approval eligibility and balances use the authoritative primary. A stale analytical projection or cache cannot authorize a financial or workflow mutation. Cache scope, invalidation, expiration and failure behavior must be explicit.

Every schema change has a versioned migration. Test upgrades on populated supported prior versions, mixed application versions during rollout and the recovery or forward-repair path. Use expand, migrate, then contract; remove old structures only after the compatibility window. A code rollback does not reverse an irreversible data transformation.

Imports need dry-run validation, scope checks, stable business keys, duplicate detection, rejected-row reports, source lineage and reconciliation. Production changes must use an auditable controlled path. Store UTC instants and explicit local business dates; display Vietnam business time consistently.

## 7 Frontend and mobile directive

Keep **Việc của tôi**, one active module, visible project/account context, Vietnamese accent-insensitive search and clear next actions. Establish shared components and design tokens for forms, tables, badges, navigation, confirmation and error states. New modules should follow these patterns instead of introducing their own interaction language.

Load the active module and necessary dependencies. Cancel obsolete reads and prevent stale responses from replacing a newer project or session. Let submitted mutations reconcile to their real outcome; navigation cancellation does not establish that a write failed. Handle unauthorized, empty, loading, retry, stale-version and unknown-result states explicitly.

Preserve forms after correctable failures, prevent duplicate submission and show whether a submission is saved, pending or of unknown outcome. Never show final approval or financial success before authoritative commit. Offer operation-status reconciliation after a lost response.

Define draft storage as a product policy. The current drafts are temporary memory. Server-saved drafts need access isolation, expiry, conflict handling and shared-device behavior. Full offline writes remain deferred until synchronization, revocation and conflict semantics are proven; offline capture must not silently approve a stale record.

Use WCAG 2.2 AA as the proposed accessibility objective and retain the project's 44 by 44 CSS pixel primary touch-control rule. Validate labels, errors, focus, keyboard operation, contrast, reflow and representative screen-reader journeys. The 44-pixel rule is a product choice; W3C's AA minimum target-size criterion has a different threshold and exceptions. [W3C target size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum)

Test real iPhone/Safari and representative Android journeys in addition to desktop and mobile Chromium viewports. Include slow/interrupted connections and large authorized projects. Measure click-to-usable content and successful task completion; screenshots alone do not prove usability.

Adopt frontend type checking and generated/validated API contracts incrementally where they reduce defects. A React, Vue or TypeScript migration needs a concrete maintainability benefit and preserved workflow tests; it is not proof of scale.

## 8 Capacity and fair resource use

A supported capacity is a workload envelope. Record active users, interaction rate, request mix, project-size skew, history growth, attachment volume, hosting/configuration, failure assumptions and required latency/success. Registered accounts, idle sessions, network sockets, requests in flight and database connections are different quantities.

The existing plan models one refresh-equivalent interaction per active user every 30 seconds and three reads per interaction. The following arithmetic covers refresh traffic only; writes, search, login, workers and files must be added separately. These are scenarios, not measured supported-user limits. [Capacity plan](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/production-capacity-plan.md)

| Assumed simultaneously active users | Refresh requests per second | Modeled threefold burst |
| ---: | ---: | ---: |
| 100 | 10 | 30 |
| 1,000 | 100 | 300 |
| 10,000 | 1,000 | 3,000 |

The calculation is active users divided by 30 seconds, multiplied by three reads. Use measured mean service time to estimate average in-flight work; do not substitute a tail percentile or use that average alone to size the system.

Retain the proposed ordinary-interaction budgets: at most three application reads for steady module navigation, 50 default/100 maximum list rows, approximately 100 KB uncompressed JSON per ordinary list page and at most ten SQL statements for an ordinary page including authorization, with documented exceptions. Bootstrap, deliberate detail, mutations and attachments are counted separately. Query plans, rows examined and actual latency remain gates; constant statement count does not prove constant work.

Every route/job class MUST bound input size, duration, concurrency, retry count and output work. Set finite ingress, body-read, pool-acquisition, lock and statement budgets from an overall deadline. Apply global admission together with authenticated-user and project/organization quotas. IP limits supplement these controls because office/mobile users can share an address.

Reserve interactive application/database capacity. Exports, imports, scans, analytics and integrations use separately bounded worker allocations, fair project scheduling, maximum queue age/length and a failed-job recovery path. A large project's background work must not consume the capacity promised to ordinary users elsewhere.

Use 429 for documented caller-quota excess and 503 for service exhaustion. Provide retry guidance where appropriate, with bounded exponential backoff and jitter at one retry-owning layer. Count rejection of legitimate within-budget work as a bad service outcome. Preserve drafts and authoritative decisions during degradation; defer optional analytics before exhausting the core service.

Maintain a live physical database connection ledger. Sum all API processes and their maximum pools, worker pools, operations/migrations, deployment surge and old instances still draining. Autoscaling cannot exceed that ledger. With a pooler, separately budget application-to-pooler clients and pooler-to-database connections across every pooler and user/database pool.

An illustrative budget is 40 normal API connections, four worker connections, six operational connections and ten rollout connections, totaling 60. These are planning arithmetic, not configuration recommendations. A larger `max_connections` or more replicas must not substitute for measured query, CPU, I/O and lock capacity.

If streams or WebSockets are later added, separately test idle-socket memory, file descriptors, reauthorization and reconnect bursts. Do not hold one database connection per browser. Read replicas, caches and component extraction require measured triggers and tested degradation behavior.

## 9 Durable jobs reporting and integrations

Write a domain change and its outbox record in the same database transaction. Workers claim bounded batches, limit concurrent jobs, retry known transient failures and expose dead-letter or failed-job recovery. Use at-least-once delivery with deduplicated effects. A crash after an external effect but before acknowledgment can repeat delivery; a claim lock alone cannot guarantee exactly-once external execution. [Transactional outbox guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)

Recheck applicable scope and current execution policy when jobs run and when users retrieve results. Give generated exports access controls, expiration and cleanup. A requester who has lost permission must not recover an export through an old job identifier.

Define metrics in a shared data dictionary. Task-completion percentage is not construction quantity progress; approved value is not cash paid; a visible page subtotal is not a project total. Operational reports should track review cycle time, overdue actionable work, returns/resubmissions and completion throughput with explicit denominators. Financial reports additionally require exact reconciliation and cutoffs.

Ordinary analytical read models may be eventually consistent with a visible `as_of` time. Eligibility, balances and accepted revisions remain synchronous authoritative checks. Keep expensive analytical scans outside the interactive path; adopt a reporting store only when measured needs justify its synchronization burden.

A future integration needs a field-level source-of-truth contract, authenticated and validated callbacks, replay protection, idempotent ingestion, rate limits, provenance, reconciliation, failure alerts and a disable switch. No synchronization begins by assuming that the same status label has the same meaning in two systems.

The current AI workflow remains a user-reviewed minimal-data handoff whose outputs are drafts. Any API-based assistant requires a separate data-flow and budget decision. Retrieved documents and model output cannot grant access, approve records, recognize liabilities or execute payment. Human authorization remains in the CRM.

## 10 Service objectives and operating policy

The following targets carry forward the production plan as **proposed launch objectives**. Validate them on the chosen stack and agreed device/network profile, then obtain product and operations acceptance before publishing a service commitment.

| Objective | Proposed target | Measurement boundary |
| --- | --- | --- |
| Interactive request success | At least 99.9% over rolling 30 days | Eligible requests observed at ingress, including legitimate within-budget overload failures |
| External reachability | At least 99.9% successful scheduled probes over 30 days | Independent DNS/TLS/connect and minimal authorized-journey probes |
| Ordinary API reads | p95 at most 300 ms; p99 at most 1,000 ms | Ingress receipt through complete response |
| Ordinary API mutations | p95 at most 500 ms; p99 at most 1,500 ms | Through durable commit and response |
| Visible module usable | p95 at most two seconds | Agreed devices/networks, cold and warm navigation reported separately |
| Analytical projection freshness | p95 at most 60 seconds | Commit to visible authorized projection |
| Ordinary notification attempts | Initial p95 at most 30 seconds | Durable enqueue to accepted attempt, with provider outcome separately tracked |
| Correctness and access | No unauthorized disclosure, duplicate financial effect or invariant failure in release tests | Hard release gates |

Classify expected validation, authorization and legitimate version-conflict responses explicitly. Track raw counts and exclusions; low-volume critical decisions must not disappear inside a fleet average dominated by list reads. Report success and latency together, aggregate histograms correctly and cover failures that never reach ingress through external probes and client telemetry with sampling and coverage reported. Missing probe observations are investigated and reported as a coverage gap; they are never silently counted as successful.

Request-based 99.9% success allows an error budget of 0.001 times eligible requests. It is not a downtime-minute guarantee. Once the agreed rolling budget is exhausted, pause elective production releases and enrollment expansion; allow security fixes and work needed to restore reliability. An integrity or access incident immediately stops the affected capability regardless of remaining availability budget. Resumption needs mitigation and release-owner review, plus return within the agreed rolling SLO or an explicitly documented, time-limited exception approved by the accountable product and operations owners. This is the proposed Fastcons operating policy, informed by [Google SRE's SLO guidance](https://sre.google/workbook/implementing-slos/) and [error-budget example](https://sre.google/workbook/error-budget-policy/).

Instrument correlated request/job IDs, route-level rates and latency, response bytes, admission rejections, pool waits, SQL/lock duration, open transactions, CPU/memory/I/O, queue age and retries. Keep credentials, bodies, private documents and raw financial values out of routine logs and metric labels. Use controlled-cardinality labels and protected sampled diagnostics.

Alerts need a responsible role, severity, action and runbook. Page on sustained user impact or rapid error-budget burn; turn capacity trends into planned work. Track data-quality failures separately from availability, including duplicate keys, broken references, allocation mismatches, audit continuity and stale projections.

## 11 Recovery and safe change

Use protected off-host backups and PostgreSQL point-in-time recovery with monitored recoverable age, retention and key custody. A replica is not protection against logical deletion. Restoring a database also requires appropriate application configuration, files, secrets access and operational procedures. PostgreSQL PITR relies on a base backup and the required continuous WAL sequence. [PostgreSQL recovery documentation](https://www.postgresql.org/docs/current/continuous-archiving.html)

Retain the proposed disaster-recovery objectives of **RPO at most five minutes** and **RTO at most 60 minutes** for a clearly defined scenario. RPO is the accepted recoverable data-loss window; RTO is the time to a validated, usable service. Primary-instance failure, zone loss, region loss and corruption need separate scenarios and measured procedures. If normal primary failover must retain every acknowledged financial record, select and test a suitable synchronous durability policy; the backup RPO does not establish that guarantee.

Restore into a clean environment and reconcile schema versions, counts, scoped relationships, financial balances, audit history and actual attachment content. Preserve recoverable object versions across the database PITR window. Verify required encryption-key access without exposing keys in evidence.

Invalidate restored sessions, reconcile grants against authoritative revocations and keep outbound workers paused until external outcomes and deduplication records are reconciled. Restoration must not revive removed access or repeat external actions.

Use immutable versioned builds, health/readiness checks, graceful draining, feature flags and progressive rollout. The release manifest identifies source commit, schema version, artifact digest, configuration contract and test evidence. Define code rollback, forward repair and restore choices before a risky migration.

Proposed operating rhythm: automated backup-age checks daily, a timed clean restore monthly, and a broader failure/restore exercise quarterly and after material storage changes. Set the actual schedule and owners during operational readiness; this directive does not create scheduled tasks.

## 12 Required release evidence

Tests must match the changed risk. Preserve fast domain, API and browser regressions in normal PR work. Add PostgreSQL concurrency, upgrades, load and recovery gates when relevant; a cosmetic edit does not require a full disaster-recovery exercise.

| Gate | Required evidence before applicable release |
| --- | --- |
| Business parity | Approved workflow transitions, exact revision decisions, direct access denials, money definitions and correction paths |
| Concurrency and retries | Independent-connection races; one valid decision; no over-allocation or duplicate effects; lost-response recovery; revoked-access replay checks |
| Representative data | Agreed 12-month records/history, largest project and realistic skew; cold/warm behavior; authorized totals and reconciliation |
| Peak load | 60-minute mixed workload at agreed offered peak; achieved rate, success, p95/p99 and generator headroom recorded |
| Burst and overload | Five-minute modeled threefold burst; promised envelope distinguished from excess load; finite resources, controlled rejection and proposed recovery within two minutes after return to normal |
| Soak | Four hours of sessions, writes and workers with stable memory, pools, queue age and correctness |
| Fairness | A quiet project stays within its route SLO and proposed 20% maximum relative p95 degradation while another project exceeds its report/export share |
| Component failure | Required peak with one API replica unavailable; slow request bodies; pool/lock exhaustion; worker crash after effect-before-ack; database failover and retries |
| Recovery and migration | Timed clean restore, reconciled data/files/access, populated-version upgrade and mixed-version rollout/recovery |
| Field usability and security | Real-device core journeys, accessible forms, account lifecycle, private-file and cross-scope tests |

Use isolated synthetic environments with a production-shaped stack and independent generators. Open-arrival API load keeps offered demand independent of service slowdown; report dropped generator iterations and achieved rates. Combine this with realistic browser journeys. [k6 workload-model documentation](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/open-vs-closed/)

Do not claim a supported user count from loopback diagnostics, statement counts or a green sandbox suite. Each capacity report must identify source, schema, configuration, infrastructure, dataset, request mix, duration, failure conditions and limitations. A successful finite test does not demonstrate a rolling 30-day service objective.

Revalidate the operating envelope after material query/schema changes, new workload classes, major upgrades, topology changes or increased enrollment. Full load/failure exercises should be periodic and risk-triggered, not mechanically repeated for every minor change.

## 13 Delivery roadmap

Use the existing **WP01–WP07** product packages and **PROD-01–PROD-12** engineering packages as the backlog structure. The stages below sequence those packages. They do not create a competing ticket taxonomy. Calendar bands describe an illustrative 12–18 month direction; staffing, budget, dependencies and exit evidence determine actual dates.

| Planning band | Main outcome and package mapping | Exit condition |
| --- | --- | --- |
| Months 0–2 | Production foundation: baseline/PR review, domain contracts, runtime selection, PostgreSQL slice, identity, migrations and bounded API contracts. WP01–03; PROD-02–04 | One complete workflow preserves permissions, revisions and concurrency on the new stack, with populated upgrade and cross-replica tests. |
| Months 2–4 | Operable core: required correction/resubmission paths, evidence/allocation model, fair admission, telemetry, durable workers, private files when in launch scope and recovery. WP04–07; PROD-04–09 | Required workflows are operationally complete; account/file controls, reconciliation and timed restore pass. |
| Months 4–6 | Controlled operation: capacity/failure gates and separately authorized first real pilot. WP07; PROD-10–11 | One project and two initial templates run with reconciled data, accountable support and measured field usability. |
| Months 6–9 | Expand projects within demonstrated capacity; strengthen administration, support, import/export, closure and archival. PROD-12 | Next enrollment envelope passes performance/fairness/recovery gates and has acceptable operating cost. |
| Months 9–12 | Improve planning usefulness: milestones, dependencies, field records, baseline comparisons and defined management metrics. WP03–05 plus scoped backlog decisions | Users complete the core work reliably; new views improve measured workflow outcomes without distorting financial meaning. |
| Months 12–18 | Select enterprise capabilities: proven organization isolation, required SSO, versioned configurable workflows, approved integrations and larger analytical workloads. PROD-12 | Each addition has a customer need, owner, budget, security boundary and measured operating evidence. |

For the first authorized real pilot, retain one project and the material-proposal and payment templates; add a third only after the first flows have been evaluated. Proposed product gates are at least 90% of open in-scope tasks with an owner/deadline, every sampled decision traceable to its revision and actor, every sampled financial amount reconciled, and zero cross-scope access defects. Measure review time and correction burden against an actual baseline before setting improvement promises. [Existing pilot scope](https://github.com/haibui204-dev/cong-truong-crm/blob/cec978260d034eca720de22bce5063159fcbf8d9/docs/product-scope.md)

Gantt, advanced resources, dedicated mobile apps, full offline synchronization and service extraction remain demand-led work. A date on the roadmap does not override a failed stage gate.

## 14 Immediate work sequence

The next implementation cycle should execute the following sequence within the authorized synthetic/draft workflow.

1. **Reconcile the engineering baseline.** Review PR #11 on its actual base, preserve the audit fixes and document the canonical integration candidate. No automatic main merge follows from this directive.
2. **Finish the domain contract.** Record state transitions, role/action matrix, revision policy, entity ownership, financial definitions, corrections and integration exclusions under WP01/WP02.
3. **Build one production vertical slice.** Use login, project membership, a material request, immutable submission, approval/return, authorized bounded read and audit; include a real revision/decision race. Map this to PROD-03/04 rather than creating a new feature sprint.
4. **Prove financial concurrency.** Add the evidence/allocation model and exact-money contracts, then independent-writer races, split allocations, lost responses and corrections under WP05/PROD-04.
5. **Supply operational controls.** Add shared key/session configuration, bounded pools/admission, telemetry and restore evidence around that slice under PROD-05/06/09. Introduce outbox/files through PROD-07/08 when their workflows enter the slice.
6. **Expand migration by workflow.** Complete payment/travel correction paths, preserve the bounded-read UI and run matching parity/upgrade tests. Establish launch workload and run PROD-10 before any PROD-11 enrollment.

Parallel work is appropriate after contracts are stable: frontend recovery/components, domain and database migration, platform/observability, and QA can progress together. Their changes meet at shared API/state definitions and one integrated acceptance suite. Infrastructure and a UI shell alone do not complete the slice.

## 15 Ownership cadence and cost

Assign accountable people to these roles before online operation. One person can hold several roles; critical approval and verification duties still require appropriate separation.

| Role | Accountable for |
| --- | --- |
| Product/process owner | Workflow meaning, priorities, pilot scope, user acceptance and enrollment |
| Engineering lead | Architecture decisions, integration baseline, code review and technical release evidence |
| Backend/data owner | Invariants, migrations, financial definitions, imports and reconciliation |
| Frontend owner | Shared interaction patterns, accessible mobile journeys and recovery behavior |
| Platform/incident owner | Hosting, limits, patching, secrets, telemetry, incident response and restore drills |
| QA/security reviewer | Independent risk-based verification and documented release blockers |
| Business data owner | Source data approval, retention, access review and financial/process reconciliation |

Review delivery risks and critical defects weekly. Review SLOs, capacity trends, access changes, unit costs, retention growth and recovery evidence monthly. Review architecture, threat model, major dependencies, vendor choices and recovery scenarios quarterly. Review immediately after a serious incident or material scope change.

Track operating cost per active project/organization and per completed core workflow, plus storage/history growth, file egress, worker use, telemetry and backup retention. Define budget alerts and maximum enrollment before purchasing larger capacity. No hosting budget is assumed here.

Maintain lifecycle policies for business records, revisions, audit, attachments, sessions, retry keys, outbox, exports and diagnostics. Choose archival/partitioning from measured growth and retrieval/restore requirements. Retention and deletion decisions need the responsible data owner and applicable business/legal requirements; do not infer a universal retention duration.

Keep a supported-version inventory and patch cadence for Python, PostgreSQL, framework, browser dependencies and infrastructure. Rehearse major upgrades. Incident follow-ups require an owner and completion criterion, and recurring manual work should become controlled automation when its behavior is understood.

## 16 Definition of done and contributor handoff

A feature is complete when its full workflow works across UI, API, database, authorization, failure handling and operations. The PR or work item must identify the owner, purpose, scope, dependencies, applicable invariant changes, evidence and remaining limitations.

Before acceptance, verify the relevant permission matrix and direct-object tests, validation, version/retry behavior, money correctness, recoverable UI states, supported device journeys, populated migrations, bounded read/query/resource behavior, telemetry and recovery path. Use synthetic or explicitly approved sanitized fixtures. Source dossiers, credentials and sensitive attachments do not belong in Git.

Transition the draft stack to a clearly identified integration branch and eventually a protected releasable `main` through a separately authorized consolidation. Extend required CI to that branch, require review appropriate to the risk and publish immutable releases with manifests. Do not let years of dependent drafts become the release process.

This file is the engineering mandate. Retain `docs/product-scope.md` for product scope and `docs/production-capacity-plan.md` for workload/SLO details; `AGENTS.md` and `docs/parallel-development.md` provide contributor and coordination instructions. Add architecture decisions, API/data contracts, runbooks and exact release evidence in their dedicated locations. When details change, update the authoritative document and its references instead of maintaining contradictory copies.

### Standing instruction for future engineers

> Work on Fastcons rebuild in `haibui204-dev/cong-truong-crm`. Read the current repository instructions, product scope, engineering directive, capacity plan and relevant decision records. Verify the working branch and commit before editing; `main` may not contain the latest approved work.
>
> Preserve the Python modular-monolith and PostgreSQL direction, current scope boundaries, exact financial semantics, immutable submitted revisions and current server-side authorization. Treat a feature as a complete UI, API, data and operations workflow.
>
> Keep requests, queries, payloads, retries, queues and database pools bounded. Preserve 50-default/100-maximum pagination and authoritative all-record financial totals. Make retries idempotent, concurrency explicit and side effects recoverable. Test permission changes and uncertain write outcomes.
>
> Use synthetic data until real-data scope is authorized. Keep PRs draft and follow existing merge/deployment restrictions until the owner changes them. Do not connect FastCons, introduce autonomous decisions or expand financial execution scope implicitly.
>
> Deliver small reviewable changes against the correct base. Record exact source/schema/build evidence, explain the resulting behavior and test material risks. Update the relevant contracts and runbooks. Never label unmeasured throughput, an untested restore or viewport simulation as proven production capacity, recovery or real-device support.

## 17 Decisions required at implementation gates

Useful engineering work can proceed with the existing defaults. Resolve these decisions with the accountable owner before crossing their dependent gates.

| Decision | Current planning position | Required before |
| --- | --- | --- |
| Launch demand | Model 100/1,000/10,000 active-user scenarios; no supported count claimed | Capacity sizing and enrollment commitment |
| Organization model | One organization initially; explicit workspace ownership | A second organization and shared-service support |
| Hosting and budget | Managed services preferred where appropriate; provider/region/cost not selected | Purchasing and deployment |
| Runtime and identity | Select through a production vertical slice | Broad migration and public login |
| Recovery promise | Proposed five-minute RPO and 60-minute RTO for a defined scenario | Real-data acceptance and contractual commitment |
| Retention and documents | Private objects, scoped access and coordinated recovery | Real-document intake |
| Draft/offline behavior | Temporary drafts today; durable behavior to be designed | Promising saved drafts or offline writes |
| Financial corrections | Separate evidence/allocations and explicit correction semantics | Real reconciliation and imported financial history |
| Staffing and dates | Roles defined; no named staffing or fixed delivery dates assumed | Committed release calendar |

The first production milestone is a complete, observable and recoverable workflow on the target runtime and PostgreSQL, with authorization and concurrency proven. Expansion follows the evidence from that milestone.
