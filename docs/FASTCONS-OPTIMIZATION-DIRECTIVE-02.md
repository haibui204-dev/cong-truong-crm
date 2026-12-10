> **Supersession note — 2026-12-10 (Slice B rebuild).** This file is re-landed for history on the Slice A foundation (`feat/sliceA-foundation-tasks` @ `178c68d`), not as current acceptance. Its Pilot 0.8/#25 statements, tests, reviews and coverage claims are historical. This rebuild keeps Slice A migrations 001–007 byte-identical and adds `008_work_breakdown_boq.sql`, `009_construction_schedule.sql` and `010_daily_diary.sql`; the historical 001–009 "immutable migrations" reference applies to the retired Pilot lineage and is not an instruction to rewrite either set. The historical diary correctness risks (#27) are not claimed fixed. Do not claim production readiness; no merge or deployment is authorized. Relative links to `AGENTS.md`, `docs/engineering-directive.md`, `docs/parallel-development.md`, `docs/production-capacity-plan.md`, `docs/pilot-0.8.md` and `docs/handoff-pilot-0.8.md` are historical references whose files are intentionally not present in this tree; GitHub issue/PR links are historical and their live state is not asserted.

# FastCons Rebuild — Optimization Directive 02

**Date:** 2026-12-04 (Asia/Ho_Chi_Minh)  
**Scope:** `haibui204-dev/cong-truong-crm` only  
**Mode:** PM and systems engineering directive for the designated development coordinator, implementer, and independent reviewer.  
**Objective:** Stabilize Pilot 0.8, establish an evidence-based multi-user performance baseline, and remove architectural bottlenecks before expanding to the remaining contractor workflows.

## 1. Authority and execution boundaries

The owner has moved ChatGPT back to planning, optimization and directives. This file is a handoff, not a new application implementation or independent review. The designated local coordinator must reconcile actual Hermes/OpenCode readiness, active task claims and the owner's current tooling instructions before assigning work. Do not assume either tool is available or resume paused agents without checking authorization. If a local tool is unhealthy, use an authorized alternative and report the blocker; do not let recovery of agent tooling become unbounded project work.

- Synthetic fixtures and isolated test environments only. No real records, production infrastructure, live FastCons access, financial effects, external synchronization, merge, or deployment. Push new draft candidates only within the owner's existing authorization; otherwise return the local handoff.
- Retain Python modular monolith and PostgreSQL. Do not rewrite the application, introduce microservices, or buy infrastructure merely to increase theoretical scale.
- One active implementation owner per contract/shared path; a distinct reviewer. Record exact base/head, ownership and dependency status before writing. Do not force-push, overwrite another contributor's branch, or treat the old `main` as the active baseline.
- A green test suite does not authorize a production release. A benchmark cannot compensate for incorrect authorization, workflow decisions, financial calculations or restore behavior.

## 2. Reconcile the existing state before work

| Item | Last verified reference |
|---|---|
| Cumulative Pilot 0.8 candidate | [Draft PR #25](https://github.com/haibui204-dev/cong-truong-crm/pull/25), `a2f2774b82d3e52061637c862a1aa8afee6eb48d` |
| Shared integration target | `integration/production-foundation-20261129`, `53dce912b5e7a780d3bc240c73b522de08ef13ae` |
| PM directive | [Draft PR #32](https://github.com/haibui204-dev/cong-truong-crm/pull/32), `fd10cc471380e76574270bfdeb2c7ce4e6f38047`; documentation only |
| Incomplete successor work | `fix/pilot-0.8-diary-decision-version-20261204`; [test-only commit](https://github.com/haibui204-dev/cong-truong-crm/commit/aedfb294cd963ada06e6a725f54ae37cdfe39679) |
| Task claim to reconcile | [Issue #27 comment](https://github.com/haibui204-dev/cong-truong-crm/issues/27#issuecomment-7417937948), previously claimed by ChatGPT; prior Hermes/OpenCode pause recorded there |
| Local workflow | `c59-functional`, card `t_a04aac0f`; actual current card/claim/tool health not verified here |
| Coverage | 8/30 reported synthetic coverage (26.7%); row 8 has open correctness findings; 0/30 production accepted. Goal remains 27/30 (90%). |

The successor commit adds `test_historical_view_is_not_actionable` and `test_uncommitted_decision_cannot_cross_reopen_resubmit_cycle`. The successor branch still showed the old command contract on inspection. No negative or passing runtime results for the new tests are claimed here. The previously successful three hosted checks apply to the older #25 candidate, not this successor. The earlier independent review predates two recovery-test repairs on #25. Do not open duplicate tasks or discard the existing tests. Re-fetch refs and inspect any newer commits, open PRs, CI runs and local claims before selecting the base.

Required reading (files present in this tree): `docs/product-scope.md`, `docs/feature-audit-and-delivery-plan-2026-11-30.md`, `tests/README.md`. Historical required-reading paths that are **not present in this tree** (unavailable; named historical references only): `AGENTS.md`, `docs/engineering-directive.md`, `docs/parallel-development.md`, `docs/production-capacity-plan.md`, `docs/pilot-0.8.md`, `docs/handoff-pilot-0.8.md`. Also read [research #26](https://github.com/haibui204-dev/cong-truong-crm/issues/26) and issues [#27](https://github.com/haibui204-dev/cong-truong-crm/issues/27)–[#31](https://github.com/haibui204-dev/cong-truong-crm/issues/31). Reconcile this supplement with those documents, retaining the stricter applicable correctness and release requirements.

## 3. Workstream sequence and parallelism

| Lane | Priority | Start condition | Output |
|---|---|---|---|
| A — Correctness stabilization (#27) | P0 | Verified claim and ready implementer/reviewer | Reproduced defects, repaired contract, exact-candidate evidence |
| B — Measurement and workload harness (#29) | P1 | Verified claim; isolated benchmark paths | Baseline and repeatable synthetic performance evidence |
| C — Multi-crew/quantity architecture (#28) | P0 design | Verified claim; design only until A and domain decisions pass | ADR, data/lock/API contract, migration/test plan |
| D — Runtime/identity architecture (#30) | P1 design | Verified claim; design and test planning only initially | ADRs and costed connection/admission plan |
| E — Delivery register (#31) | P1 | PM after each verified checkpoint | Updated evidence, risks, dependencies and business acceptance |

Start A and non-overlapping B together if workers are available. C and D can prepare proposals without changing application or migration paths. Do not start row 9 implementation until A is independently verified and C's domain contract is accepted. B may measure the unfixed baseline to identify bottlenecks, but must label it as such and rerun against the repaired candidate. Coordinate changes to CI, migration numbering, runtime roles and shared HTTP/UI contracts through one integration owner.

## 4. Gate A: correctness before performance

**Task:** #27. Resume the successor branch only after reconciling the old claim; record a new owner and reviewer. Run the two existing regression tests against the unchanged application and retain actual failure output. If a test cannot run, label it NOT RUN and explain the environment issue; do not report a predicted failure as observed. Review the two recovery-test repair commits on the #25 head before dependent sign-off.

### A1. Command contract

Distinguish immutable content `revision` from monotonic workflow `version`. Every state-changing request must bind to the version and content actually shown to the actor. A create has an explicit expected initial version; save uses both base content revision and expected workflow version. A decision must also identify the current reviewed content/step. Do not synthesize a version server-side for a fresh stale-client request.

The transaction must recheck current actor/account/project/action authority, validate an existing exact receipt when appropriate, lock the intended aggregate, and compare current expected version, revision and transition eligibility before changing state. Write domain change, immutable event and receipt atomically. Replays of an already committed identical request must return the original result only after current authorization; reused key with different input must reject. A rejected unused stale request must leave no business effect or successful receipt. Distinguish stale intent from a legitimate retry, even across reopen/resubmit cycles without a new content revision.

Document compatibility for existing immutable command fingerprints and receipts. Do not recalculate old fingerprints or rewrite historical events. A legacy request without the new version field must never authorize a fresh mutation. If exact replay compatibility cannot be safely maintained, require an authorized receipt/status lookup and document the upgrade behavior. Test populated upgrade and restored historical receipts, including revocation. Decide whether a forward migration is genuinely necessary; preserve 001–009 unchanged.

### A2. Browser and history contract

A historical content view exposes no mutation actions, regardless of the current day's state. Show which content revision and current workflow version are being reviewed; never send a decision against content not displayed. After 409, preserve the user's unsubmitted input as policy permits, load the latest record, and require a new explicit review/intent. A lost response reuses the same key and payload; a confirmed successful write followed by a failed refresh must not cause another write. Account switch or access revocation clears private data and actions. Ensure state/version and selected content are coherently read, not mixed from incompatible snapshots.

### A3. Required test matrix

| Scenario | Required result |
|---|---|
| Rev 2 submitted, manager opens rev 1 | No approve/reopen/edit controls or mutation actions; direct old-revision command rejected |
| Manager views v2/rev1; approve, reopen and resubmit rev1 to v5 by authorized actors | Uncommitted v2 decision returns 409; no added event or change to v5 |
| Stale save, submit, reopen, and competing decisions | Old intent rejected; exactly one valid effect where applicable |
| Exact committed replay, including after subsequent state change | Same original receipt after current reauthorization; no duplicate event |
| Key reuse with changed body, cross-project, disabled actor, revoked membership | Rejected with documented status; no unauthorized disclosure or effect |
| Two independent reviewers/connections and lost response | Deterministic decision result and recoverable command status |
| Historical receipts from populated baseline and clean restore | History, ownership, access and compatibility preserved |
| Mobile/desktop browser review | Correct visible revision and controls; stale form and lost acknowledgement paths exercised |

Run the existing legacy, PostgreSQL foundation, browser, runtime role and clean-cluster recovery suites applicable to the cumulative candidate. Ubuntu/WSL2 or equivalent verified Linux environment is authoritative for POSIX-dependent tests; do not suppress native Windows limitations. A physical-device run remains separate from simulated Chromium viewports. The independent reviewer must inspect the final exact candidate and all fixes, including test-only commits. Record test merge SHA from CI checkout logs, not just PR status. Keep a successor draft PR; no merge or deployment. If A fails, hold dependent implementation and report exact blocker.

## 5. Gate B: database and multi-user optimization

**Task:** #29. Establish reproducible before/after measurements before changing indexes, lock granularity, request routing or infrastructure. Begin with the existing bounded runtime; preserve its safeguards. Use only an isolated synthetic database and loopback or separately authorized isolated test network. Never test a live tenant. Prefer a configurable open-arrival harness, independent generator headroom, deterministic fixture seed and correctness oracles outside the timed hot path.

### B1. Proposed workload (not measured capacity)

Use the existing #29 model: each active user averages three list/detail/navigation reads per 30 s, one mutation per 120 s, one search per 60 s and one login per 900 s. That is 0.126111 API requests/s per active user, before file traffic and background jobs. Treat login as a separate CPU-sensitive route. Model burst timing explicitly; not every request is equally costly. Actual route availability and mix must be documented, especially where modules are not yet implemented.

| Scenario | Active users (assumption) | Ordinary API RPS | 3x offered burst RPS |
|---|---:|---:|---:|
| Smoke | 10 | 1.26 | 3.78 |
| Tier A | 100 | 12.61 | 37.83 |
| Tier B | 1,000 | 126.11 | 378.33 |
| Stress/design only | 10,000 | 1,261.11 | 3,783.33 |

No user-count guarantee follows from these calculations. Count independently authenticated users and sessions, active request concurrency, open connections, DB physical connections and achieved rates separately. Current one-session-per-account behavior is a limitation, not something to hide by simulating devices with one shared cookie. Separate file and worker workloads and clearly label any not implemented.

Proposed initial dataset ladder (engineering fixtures, not company forecasts): 10/50/200 projects; 1,000/10,000/100,000 combined business records; 1/5/20 revisions per applicable aggregate across small and hot projects. Report actual per-table row counts and index sizes, active vs historical distribution, fixture generation time and caps. Ensure the largest eligible project has enough data to cross pagination limits. Do not silently exceed current 100 schedule-item/200 BoQ-row limits; model and report those as sandbox constraints until an accepted contract expands them. Test cold/warm behavior; keep data, seed, runtime, worker count and workload constant for comparisons. Include at least three repeated short comparisons where feasible before drawing performance conclusions.

### B2. Identify hotspots first

| Priority | Static observation or hypothesis from the inspected Pilot 0.8 candidate | Optimization experiment and acceptance |
|---|---|---|
| 1 | Diary writes take a project-wide advisory transaction lock; separate days may serialize | Measure independent-day versus hot-day throughput and lock waits. Design aggregate-specific locks and safe first creation with separately scoped idempotency uniqueness; prove no duplicate writes and no cross-project disclosure. Coordinate with C. |
| 2 | Diary revisions insert labor and materials in loops; up to 30 child rows | Measure SQL statements, lock-held duration and trigger overhead for maximum-sized valid revisions. Compare safe batched insert approach; preserve immutable history and completeness checks. |
| 3 | Diary detail exposes only newest 20 events; list API has a cursor while browser initially requests 50 records | Define complete bounded history and list traversal, signed scope/filter/actor-bound cursors, UI continuation and revocation tests. Do not increase default page size to hide missing navigation. |
| 4 | BoQ and schedule bounded by sandbox row caps | Profile authorized list/selector and schedule/BoQ joins at supported limits. Plan scalable indexed detail/history, bounded import preview and version-aware selectors before widening limits. |
| 5 | Login uses one sandbox session row per account; authentication work occupies a checked-out connection | Measure login CPU and DB hold time, rotate/revoke behavior and contention under surge; coordinate redesigned identity contract with D. Do not weaken password verification or session rechecks. |
| 6 | Launcher pool 1–4 per process (default 2), 500 ms checkout, 4 waiting requests, 2 s lock/5 s statement/6 s transaction timeout | Profile pool wait, connection hold, process queue, CPU/I/O and deadline composition. Do not simply increase pools or timeouts. Keep 503 overload controlled and distinguish documented caller quota 429. |
| 7 | Private file storage is synthetic/local with small caps | Keep present cap until a private streaming/scanning/storage contract is tested. Profile file work separately; don't allow file I/O to exhaust interactive database capacity. |

These observations are not proof of measured bottlenecks. Rank actual findings by frequency × cost × business impact, plus correctness/recovery risk. Collect authorized synthetic `EXPLAIN (ANALYZE, BUFFERS)` plans in the disposable environment (read-only queries or safe rolled-back test writes), normalized SQL metrics, lock/wait events, scanned versus returned rows, and per-route bytes/statements. Proposed ordinary page budget remains 50 default/100 max rows, approximately 100 KB JSON, <=10 SQL statements including authorization unless justified, and <=3 steady-navigation reads. Explicitly separate bootstrap, mutation, intentional detail, attachment traffic and historical pages. An index must have a measured benefit at representative cardinalities and documented write/storage cost. Preserve authoritative balance and permission semantics. Do not add caching before demonstrating need and a safe scope/invalidation contract.

### B3. Gate thresholds and execution ladder

Provisional targets from engineering directive, not a service promise:

- Eligible request success >=99.9%; reads p95 <=300 ms/p99 <=1 s; writes p95 <=500 ms/p99 <=1.5 s, measured end-to-end through durable response. Report route counts, expected validation/conflict responses, unexpected 4xx/5xx, timeouts, dropped iterations and generator limitations. Legitimate within-envelope overload is a bad outcome.
- Quiet-project p95 degradation <=20% against its normal-load baseline AND within the absolute SLO when another project exceeds its share. Measure mixed workloads, not just identical reads. Report per-route percentiles/histograms, not averaged percentiles.
- Zero permission violations, lost acknowledged writes, duplicate effects or incorrect totals in tested cases. Run correctness checks before and after each load stage; abort on any invariant failure.
- Stage 0: smoke and route/fixture validation; Stage 1: short steady/ramp profiling with repeated baselines; Stage 2: Tier A 60-min mixed peak, 5-min 3x burst (distinguish promised from excess workload), recovery <=2 min after excess subsides, 4-h soak; Stage 3: Tier B only after A passes on a production-shaped isolated environment and the budget is agreed. Test N-1 API process/replica, lost response and lock/pool exhaustion. Failure/recovery drills and real-device network evidence are separate.
- Keep a live connection ledger: sum normal and draining/rolling API processes × actual max pool, worker pools, migration/operations reserve, and any pooler physical connection caps. Make capacity admission global plus authenticated user/project/workspace fair limits, with bounded retry, queue age and request budgets. Do not prescribe a pool count from a mean occupancy estimate alone. No DB connection per idle browser.

For each trial record offered and achieved RPS, dropped work, statuses, p50/p95/p99, database CPU/I/O/active connections, pool/lock waits, query counts/bytes, process memory, queue depth/age, setup and test commands, exact SHA/schema, OS/hardware/runtime, seed and duration, cold/warm state, and invariant checks. Log redacted controlled-cardinality metrics. If long tests cannot run within available resources, return the shorter observed results and mark the longer gate NOT RUN. No extrapolation from a small loopback smoke test to 1,000 users.

## 6. Gate C: correct domain structure before row 9

**Task:** #28. Prepare one decision record and test plan; do not modify the schema before A is cleared and site/QS decisions are confirmed. Current diary grain is one project/day, one author and one scheduled work item. That is an intentional pilot limitation and a scaling risk, not a complete representation of a real jobsite.

Compare (1) project-date header plus independently versioned entries, and (2) independent work entries with a derived project-day report. Prefer independent entry identity with a project-day presentation, unless the field owner requires formal day-level submission and signs off its extra coordination semantics. Define explicit business uniqueness, stable entry IDs, crew/shift/work item/location ownership, exact revision and role transitions, reassignment, local business date and UTC audit instant. Decide whether daily reports aggregate authorized entries or become independently sealed revisions. Allow actual work outside the planned window only under an explicit flag/reason and accepted policy; do not conflate actual date with planned date or invent approval authority. Preserve schedule and BoQ pins as history.

Separate a physical measurement from commercial allocations. Scope identity to workspace/project and stable entry/work item, BoQ item and exact baseline version, UOM, decimal scale, date, location and evidence. Define duplicate detection, versioned release/correction and whether one physical measurement can be allocated across contractual directions/lines. Never join owner/subcontract records by label; never add incompatible units or double-count the physical quantity across owner and subcontract streams. Keep installed, certified, claimed, obligation and allocated-payment quantities/amounts distinct. Establish current vs cumulative and as-of cutoffs. Exact quantities and VND: decimal/integer storage and lossless API representations.

Lock design: specify aggregate lock key, safe concurrent creation, uniqueness of command keys, deterministic multi-aggregate lock order, short transaction boundaries and rollback/retry semantics. Demonstrate separate-entry concurrent progress and one valid effect for competing same-entry decisions. For future aggregates/reporting, derive from authoritative immutable effects; introduce projections only with reconciliation and explicit freshness. Do not use page totals as business totals.

Migration plan: preserve old revisions, events, decisions, receipts and links; explicitly map legacy diary day IDs into new entries and maintain legacy URL/receipt behavior or an accepted transition. No edits to applied migration checksums. Coordinate migration allocation after A. Test populated upgrade, previous revision readability, replay, scope/authority, rollback or forward repair, and clean restore with matching private evidence.

Independent fixture: 4.00 + 3.50 = 7.50 m³ installed; authorized correction first to 3.00 = 6.50. Original 4.00 and decision remain queryable; retry unchanged; stale edit rejects; two crews on same day and distinct projects isolated. Separate future certificate fixture: 32 installed, 30 certified, 2 remaining; subsequent source correction must not rewrite the signed-off 30, but produce an explicit discrepancy for authorized resolution. No row 18 credit for design fixture.

## 7. Gate D: production architecture without premature infrastructure

**Task:** #30. Prepare decision records with alternatives, ownership, recurring operational burden, failure behavior, measurable adoption trigger and rollback/removal. Do not enable public exposure of the synthetic launcher.

1. Identity: compare production identity options and per-device revocable sessions, account-wide disable, membership revocation and multi-process races. Pin MFA/privileged access, login admission/CPU budgets, TLS/Secure cookies, CSRF, trusted proxy and restore invalidation. Preserve access rechecks for cursor, command receipt, export and private download. Ensure no stale cache grants rights.
2. Runtime: choose maintained WSGI/ASGI approach through one full vertical slice with existing workflow/security tests. Keep stateless replicas, bounded admission/pools, composed deadlines and graceful drain. Define live connection budget including rollout and reserve. Validate the bottleneck before adding replicas or PgBouncer; for poolers maintain independent client and physical DB ledgers.
3. Files and jobs: private versioned object storage with upload intent, size/content checks, quarantine/scan, authorized download and recovery of actual bytes. Separate file network I/O from business locks. Transactional outbox for durable jobs, bounded leases/retries/queues, per-project fairness, deduplication and failure reconciliation. Do not make external calls under DB business locks or claim exactly-once delivery from a lease alone.
4. Operational readiness: telemetry by route and workload with redacted logs, alerts and runbooks; immutable builds, compatible populated schema upgrades, rollback/forward repair, off-host backups and PITR, timed clean restore and session/access reconciliation. Proposed physical-device click-to-usable p95 <=2s and proposed RPO <=5 min/RTO <=60 min require agreed scenarios and measured evidence. Do not promise these targets before qualification.

Defer Redis, read replicas, message brokers, Kubernetes, separate services and broad frontend rewrite unless an observed bottleneck, owner, operating cost, correctness/failure semantics and evidence justify the change. The existing architecture is a default, not a prohibition on a measured improvement.

## 8. Feature delivery and owner decisions

**Task:** #31. Keep the fixed 30-workflow denominator and rows 1–27 target. Distinguish implemented, synthetic evidenced, independently verified, physical-device checked, business accepted, and production admitted. Maintain the reported historical 8/30 and flag row 8 as under remediation; do not advance the score for fixes, docs, benchmarks, duplicate PRs or speculative design. Track 19 additional workflows to reach 27/30 once row 8 is cleared. Use the established wave sequence: 9–10 site quantities/progress, 11–17 counterparties/contracts/materials/labor, 18–23 commercial close, 24–25 correspondence and office routing (safe earlier lane), 26–27 portfolio/reporting. Expand the material-only personal queue against the accepted current-actor/action contract rather than creating duplicate inboxes.

Escalate only real business decisions:
- Site/QS: entry identity and review grain, out-of-plan work, measurement release/correction, unit scales and certified discrepancies.
- Stores: partial delivery, approved variance, transfer/return/reversal policy, physical stock vs allowances.
- Finance: contract direction and revision, rounding/VAT/retention/advance rules, recognition vs verified evidence vs allocation, corrections and cutoff.
- Product/operations: approved launch workload, user/device policy, retention and recovery scenario, physical phone acceptance and operating budget.

Use clearly labeled synthetic defaults for independent tests where safe. Do not silently make irreversible production policy choices. Preserve the existing finance and stock fixtures in #26/#31. No production acceptance by an AI implementation or reviewer alone.

## 9. Return package (for PM review)

Return only actual outputs from work completed. Provide a concise `OWNER-SUMMARY.md` first; detailed appendices may be separate Markdown/JSON files. The following is a proposed package, not a request to fabricate evidence:

- `OWNER-SUMMARY.md`: decision per gate (PASS / FAIL / BLOCKED / NOT RUN), top risks, named owners, branch/head/test merge, proposed next action, no score inflation.
- `HANDOFF.md`: verified local tooling and claims, exact base/head/tree, changed paths/contracts, dependencies, commands/results and links, unresolved questions, reviewer identity and scope. If work is documentation only, say so.
- `CORRECTNESS-REPORT.md`: negative fixture output, passing tests, replay and compatibility evidence, independent exact-head review (or explicit outstanding status).
- `CAPACITY-BASELINE.md` + machine-readable benchmark results: actual environment and dataset, offered/achieved rates, percentile/error/lock/pool/CPU metrics, profile evidence and ranked optimizations. Distinguish hypotheses, observed findings and unrun gates.
- `ADR-DIARY-QUANTITY.md`, `ADR-RUNTIME-IDENTITY.md`: options, recommended choice, rejected alternatives, invariants, migration/failure/rollback design, owner decisions needed.
- `WORKFLOW-REGISTER.md`: fixed denominator, per-row exact evidence and acceptance state, dependencies and next claim. No new score from this directive.

### Stop rules

Stop the affected lane on access/integrity failures, inconsistent financial outcomes, unresolved branch ownership, missing authorization, unreviewed shared-contract conflicts, or a failing required gate. Preserve evidence and state. Other verified non-overlapping design or harness work may proceed. If agent tooling is blocked, report the actual blocker; do not impersonate an independent reviewer, invent subagent output, or promise future background work. No production deployment or merge. The next PM decision should be based on the returned evidence and explicit owner acceptance where needed.
