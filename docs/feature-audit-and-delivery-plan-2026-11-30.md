# FastCons rebuild · implementation audit and delivery plan

30 November 2026 · PM decision record · https://github.com/haibui204-dev/cong-truong-crm

> Historical baseline. This record captures the 30-workflow register and the evidence available on 30 November 2026. Later pilot documents record incremental synthetic evidence (for example [Pilot 0.4](pilot-0.4.md) and [Pilot 0.5](pilot-0.5.md)); production business acceptance remains 0/30.

**Decision.** Continue development from the reviewed integration candidate. The highest-value missing loop is a site engineer posting installed work against a bill of quantities (BoQ), a supervisor certifying it, and a project manager seeing the resulting progress, stock and payment position. The pilot already has approval workflows worth porting. Creating more standalone approval screens will leave that loop incomplete.

## What the evidence establishes

I reviewed the metadata, descriptions and returned changes for all 17 PRs, checked Actions runs for each head, inspected the default README, integration pilot schema, product scope and audit documents, and checked the clean-restore contract. Evidence comes from GitHub and recorded CI. No fresh test run, physical-device test, live deployment inspection or authenticated vendor-tenant walkthrough was performed.

* **Default branch.** `main` at `06825604` contains the browser-storage M0 with a role switcher.
* **Shared candidate.** #15 at `53dce912` includes the broader loopback Python/SQLite pilot and a separate PostgreSQL purchase workflow. Both suites passed on its tested merge. #16 and #17 are stacked follow-ups. Only #10 has merged, into #9’s audit branch. Sixteen drafts remain open. The open-issue query returned no issues. The separate structural-snapshot branch adds a template, script, test and documentation.
* **Delivery confidence.** A small PostgreSQL restore passed on #17. The tested scope was one synthetic material-request schema. Real-device UX, production identity, sustained multiuser capacity, coordinated database/file recovery and production recovery objectives still need evidence. Do not use fixture restore duration as a service target.

## All pull requests

Base shows the PR dependency. CI links are the PR-triggered runs returned for the audited head. A later cumulative pass belongs to that later head.

| PR | Base | State | Head | Delivered scope | Recorded CI |
|---|---|---|---|---|---|
| [#1](https://github.com/haibui204-dev/cong-truong-crm/pull/1) | main | Draft | `39ab4280` | Project membership, assigned tasks, status, audit and concurrent edits. | No head run returned |
| [#2](https://github.com/haibui204-dev/cong-truong-crm/pull/2) | sprint/01-project-access | Draft | `b2c8a9f6` | Material proposals, immutable submissions and return/resubmit/approve. | No head run returned |
| [#3](https://github.com/haibui204-dev/cong-truong-crm/pull/3) | sprint/02-material-proposals | Draft | `c45a8019` | Record obligations and reconcile partial payments against synthetic vouchers. | No head run returned |
| [#4](https://github.com/haibui204-dev/cong-truong-crm/pull/4) | sprint/03-finance-reconciliation | Draft | `6d621a19` | Personal inbox, incoming correspondence and travel requests. | No head run returned |
| [#5](https://github.com/haibui204-dev/cong-truong-crm/pull/5) | sprint/04-office-inbox | Draft | `bac76b17` | SQLite recovery and isolated template import. Browser step failed on this head. | [pilot QA failure](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46137315188) |
| [#6](https://github.com/haibui204-dev/cong-truong-crm/pull/6) | sprint/05-pilot-validation | Draft | `20489faa` | Role-based technical and financial review of payment cases. Later browser journey passed. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46137638873) |
| [#7](https://github.com/haibui204-dev/cong-truong-crm/pull/7) | sprint/06-payment-workflow | Draft | `c69645f2` | Drawings, inspections, acceptance and handover dossiers with revision history. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46138484128) |
| [#8](https://github.com/haibui204-dev/cong-truong-crm/pull/8) | sprint/07-technical-dossiers | Draft | `941d2d48` | Internal contracts, advances and settlement dossiers tied to approved evidence. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46211265541) |
| [#9](https://github.com/haibui204-dev/cong-truong-crm/pull/9) | sprint/08-10-commercial-review | Draft | `2a0ede58` | Vietnamese inbox, module navigation, retained input and session/project correctness. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46245906681) |
| [#10](https://github.com/haibui204-dev/cong-truong-crm/pull/10) | audit/ui-bugs-20261129 | Merged | `cf14af60` | Request handling and backend audit. Merged into #9’s branch. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46229820725) |
| [#11](https://github.com/haibui204-dev/cong-truong-crm/pull/11) | audit/ui-bugs-20261129 | Draft | `cec97826` | Active-module reads, keyset pages and deferred detail. Synthetic workload evidence. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46247982004) |
| [#12](https://github.com/haibui204-dev/cong-truong-crm/pull/12) | perf/bounded-module-reads-20261129 | Draft | `ebcf6bcc` | Engineering directive and cross-platform contribution rules. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46250687909) |
| [#13](https://github.com/haibui204-dev/cong-truong-crm/pull/13) | dev/production-foundation | Draft | `df336418` | PostgreSQL purchase domain, migration, exact VND, permissions and command replay. | [PostgreSQL foundation success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46263696968), [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46263696942) |
| [#14](https://github.com/haibui204-dev/cong-truong-crm/pull/14) | feat/postgres-material-purchases | Draft | `3aede1e4` | Browser purchase journey, shared sessions and recovery after uncertain saves. | [PostgreSQL foundation success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46271265817) |
| [#15](https://github.com/haibui204-dev/cong-truong-crm/pull/15) | dev/production-foundation | Draft | `53dce912` | Shared integration candidate containing #13–14. No new business workflow. | [PostgreSQL foundation success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46274698297), [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46274698295) |
| [#16](https://github.com/haibui204-dev/cong-truong-crm/pull/16) | integration/production-foundation-20261129 | Draft | `3205a181` | Restricted database runtime role and populated-schema upgrade. | [pilot QA success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46275345660), [PostgreSQL foundation success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46275345627) |
| [#17](https://github.com/haibui204-dev/cong-truong-crm/pull/17) | feat/postgres-runtime-roles | Draft | `fa32728e` | Two-cluster logical restore of synthetic purchase data and session revocations. | [PostgreSQL recovery rehearsal success](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46391001894) |

## The 90% target

The vendor advertises construction, HRM, CRM, finance and eOffice across multiple offerings. This proposed denominator is **30 contractor workflows**, equally weighted, derived from public vendor material and the rebuild’s product scope. It measures task-level functional equivalence for a contractor. The complete licensed vendor suite has no verified percentage here. Payroll, sales pipeline, statutory accounting, e-invoice issuance and bank execution sit outside the current directive. If full-suite parity is required, inventory those modules with the owner, add their workflows and recalculate the denominator before committing to a date. No private tenant data is needed for that decision.

**Baseline.** One of 30 scenarios has direct target-stack browser evidence (3.3%, synthetic). Four more have comparable SQLite pilot journeys. 13 have partial implementations and 12 have no evidenced equivalent. Zero of 30 has recorded production acceptance. No credit is added for PR count, partial work, repeated implementations, infrastructure or screenshots.

**Acceptance.** Freeze the register with the project owner and site, stores and finance leads. Each accepted row requires the named role to complete the outcome on the same integrated PostgreSQL candidate, with a retained fixture, expected result, commit, test run and business owner sign-off. Check project access, failed or repeated writes and correction history wherever applicable. Field rows require a physical mobile-device pass. An unresolved critical data, access or recovery defect blocks release irrespective of score. Proposed threshold is **27/30**, with rows 1–27 required. Keep the three reserve rows visible at zero until delivered. Changes to scope require a dated denominator change.

| ID | Workflow | Current evidence | Acceptance example | Wave |
|---:|---|---|---|---|
| 1 | Task assignment | Pilot #1 | Assign to a project member, update status and reopen the audited result. | 1 |
| 2 | Personal work queue | Pilot #4/#9 | Open a due or returned item, act, and see the queue update. | 1 |
| 3 | Material request approval | PG #13–14 | Submit, return with reason, revise and approve. Retry once with the same outcome. | 1 |
| 4 | Technical dossier review | Pilot #7 | Approve a drawing revision and retrieve its recorded decision. | 1 |
| 5 | Project files and photos | Partial #7–8 references | Attach a private file to a revision, revoke access and restore the linked file. | 1 |
| 6 | Work breakdown and BoQ | Gap | Import units, quantities and rates with row-level error reporting and a versioned baseline. | 2 |
| 7 | Construction schedule | Partial #1 deadlines | Display dependencies and milestones in Gantt and compare a revision with baseline. | 2 |
| 8 | Daily field diary | Gap | Record work, labor, materials and conditions on mobile and reopen the approved day. | 2 |
| 9 | Installed quantities | Gap | Post daily quantities against BoQ lines and reconcile cumulative quantities after a correction. | 2 |
| 10 | Progress and delay warnings | Partial #9 due filters | Compare planned and actual progress by work item and flag a delayed milestone. | 2 |
| 11 | Project counterparties | Partial #3 supplier selection | Maintain project-specific supplier, subcontractor and client contacts and retrieve related contracts. | 3 |
| 12 | Owner and subcontract agreements | Partial #8 internal reviews | Record awarded quantities and rates on both sides, revise terms and retain previous values. | 3 |
| 13 | Material allowances | Gap | Calculate allowed use for installed quantities and flag consumption above the limit. | 3 |
| 14 | Purchase orders | Partial #2/#14 requests | Issue an approved quantity and price to a supplier and show outstanding delivery. | 3 |
| 15 | Deliveries and receipts | Gap | Record two partial deliveries against an order and reconcile the remaining balance. | 3 |
| 16 | Site stock | Gap | Post receipt, issue, transfer and reversal. Opening plus movements equals closing by site. | 3 |
| 17 | Site attendance | Gap | Record crew attendance against project/date and resolve a duplicate or correction. | 3 |
| 18 | Measured acceptance | Partial #7/#8 dossier links | Certify a quantity by contract and period and reconcile previously accepted quantities. | 4 |
| 19 | Payment claim | Partial #6 return lifecycle | Return, amend and approve a claim against accepted work with a distinct revision. | 4 |
| 20 | Advance and settlement | Partial #8 internal review | Apply an advance to a settlement and show outstanding recovery without double application. | 4 |
| 21 | Payables and reconciliation | Partial #3 one-obligation vouchers | Allocate partial and shared payment evidence and reproduce the exact remaining VND balance. | 4 |
| 22 | Project budget and actual cost | Gap | Roll up costs by work item and explain variance against approved budget. | 4 |
| 23 | Cash flow and receivables | Partial #3 payable data | Reconcile expected and recorded receipts/disbursements by period and counterparty. | 4 |
| 24 | Operational correspondence | Pilot #4 | Assign a dated incoming document and locate its handling status in the recipient queue. | 1 |
| 25 | Office requests and routing | Partial #4/#6 | Return and resubmit a travel request and retain who reviewed which version. | 1 |
| 26 | Portfolio insight and alerts | Partial #9 personal counters | Aggregate authorized projects and drill a delay, stock exception or cost variance to source. | 4 |
| 27 | Quantity and payment reports | Gap | Export period quantities, acceptance and payments and reproduce every total from source rows. | 4 |
| 28 | Fleet and equipment | Gap | Assign a vehicle or machine to a site and reconcile its usage log. | Reserve |
| 29 | RFx sourcing | Gap | Issue a request for quotation, compare responses and retain the selection. | Reserve |
| 30 | Assisted field notes | Gap | Turn a field note into a reviewable draft and publish only after user confirmation. | Reserve |

## Delivery sequence and accountability

| Wave | Accountable role and dependency | Proposed increment | Cumulative acceptance target |
|---|---|---|---|
| 0 · Baseline | PM + integration lead, immediately | Agree the inventory, publish a single acceptance fixture, confirm #15 ancestry and sequence #16 then #17 through review. Run pilot, PostgreSQL and recovery workflows together on the selected candidate. Confirm the owner of outstanding pool/deadline work. | 0/30 release-accepted; one named candidate and test record |
| 1 · Common workflows | Platform lead + office workflow lead, after baseline | Deliver project identity and lifecycle, bounded connections/deadlines, private file storage, permission-aware reads and audit. Port tasks, inbox, technical review, correspondence and travel corrections. Retain the verified purchase-request workflow. | 7/30 · rows 1–5, 24–25 |
| 2 · Site execution | Construction product lead + field engineer, after project/access and attachment contracts | Deliver a versioned BoQ, schedule, daily diary, quantities and delay reporting. Start with one work item, one crew and two reporting days before adding bulk operations. | 12/30 · add 6–10 |
| 3 · Supply and labor | Procurement lead + storekeeper, after BoQ IDs and units stabilize | Establish counterparties and contract quantities, allowances, purchasing, split receipts, stock movements and attendance. Test correction, reversal and duplicate delivery. | 19/30 · add 11–17 |
| 4 · Commercial close and reporting | Quantity surveyor + finance lead, after measured quantities, contracts and receipts | Deliver measured acceptance, returned claim/resubmit, advance recovery, many-to-many voucher allocation, budget/cash reports, portfolio insights and exports. Freeze report calculations with finance. | 27/30 · add 18–23, 26–27 |
| Release | QA lead + operations + business owners | Run the combined contractor journey, capacity test using agreed project/record/concurrent-user volumes, migration and isolated restore including files. Record latency, error rate, pool use and agreed recovery objectives. Resolve critical findings and secure owner acceptance. | Release decision on one identified build |

## Approved systems engineering gates

**Integration.** The integration lead must record the base, head and tested merge SHA and obtain successful pilot, PostgreSQL foundation and clean-cluster recovery jobs on that same revision. Repeat after either input changes.

**Runtime before porting more modules.** Prove bounded database pools, admission, checkout and transaction deadlines on the purchase workflow across two independently managed application processes. Include API, workers, rolling overlap and the operations reserve in the connection budget. Exercise a lost response, retry, revocation and one process loss. Record achieved throughput, error rate, connection and lock waits, and ordinary-route p95/p99 under skew. Approve launch volume and dataset before measuring. The directive proposes a 60-minute peak, five-minute threefold burst, four-hour soak and quiet-project p95 degradation of at most 20% within its route objective.

**Accessible history.** Before reusing purchase detail for technical or financial dossiers, provide bounded authorized access beyond the newest 20 events. Verify complete ordered retrieval, stable page boundaries and revocation between pages.

**Before Wave 2.** The quantity surveyor, finance lead and field owner define project, counterparty, contract, BoQ-line and revision identifiers, units, decimal scale, rounding, effective dates and authority to certify or adjust quantities. Full contract screens remain scheduled for Wave 3. QA retains an independent expected-results fixture. Backend and field UI owners then build import and daily-entry flows against the agreed contracts.

**Field and payment acceptance fixture.** Begin with a synthetic 100 m³ baseline. Post 20 m³ and 15 m³, then correct the second entry to 12 m³. Both diary and progress must show 32 m³ and preserve the original revision. Certify 30 m³ at VND 1,000,000/m³, leaving 2 m³ uncertified. With zero tax, retention and advances, verify these distinct outcomes.

| Event | Recognized outstanding obligation |
|---|---:|
| Approve the VND 30 million claim | VND 0 |
| Recognize the VND 30 million obligation | VND 30 million |
| Record VND 10 million of verified, unallocated payment evidence | VND 30 million |
| Allocate that evidence to the obligation | VND 20 million |
| Retry the same allocation | VND 20 million |

Run a separate split-voucher fixture against two obligations with a competing allocation. Neither available evidence nor either obligation may be over-allocated. Correct installed work below 30 m³ after certification and again after payment in separate cases. Preserve original certificates and payment evidence, expose the discrepancy, and apply only an authorized adjustment. Scope every assertion to the project.

**Before live pilot admission.** Operations verifies production identity, TLS and session revocation, rehearses a populated mixed-version upgrade and forward repair, and restores the scoped service in isolation. Reconcile post-backup access changes from an independent durable source before accepting traffic. Restore files, keys and financial allocations as they enter scope. Measure elapsed time through an authorized user journey and last recoverable commit. The directive proposes RPO ≤5 minutes and RTO ≤60 minutes for an agreed failure scenario. Field QA verifies the journey on a physical device over a representative Vietnam network. Record product sign-off, supported workload and recovery results separately.

## Reference material

[Vendor help and suite scope](https://helpfastcons.fastwork.vn/) · [Quantity, contract, acceptance and export workflows](https://fastcons.fastwork.vn/quan-ly-khoi-luong/) · [Field progress](https://fastcons.fastwork.vn/quan-ly-tien-do/) · [Materials, purchase and subcontracting](https://signup.fastwork.vn/quan-ly-du-an-fastcons) · [Construction finance](https://fastwork.vn/quan-ly-tai-chinh-du-an/) · [Field attendance and office workflows](https://signup.fastwork.vn/fastcons-cham-cong-cong-trinh) · [Portfolio insight](https://fastcons.fastwork.vn/insight/).

[Integration source](https://github.com/haibui204-dev/cong-truong-crm/tree/53dce912b5e7a780d3bc240c73b522de08ef13ae) · [Product scope](https://github.com/haibui204-dev/cong-truong-crm/blob/53dce912b5e7a780d3bc240c73b522de08ef13ae/docs/product-scope.md) · [Engineering directive](https://github.com/haibui204-dev/cong-truong-crm/blob/53dce912b5e7a780d3bc240c73b522de08ef13ae/docs/engineering-directive.md) · [SQLite schema](https://github.com/haibui204-dev/cong-truong-crm/blob/53dce912b5e7a780d3bc240c73b522de08ef13ae/pilot/server.py) · [PostgreSQL browser contract](https://github.com/haibui204-dev/cong-truong-crm/blob/53dce912b5e7a780d3bc240c73b522de08ef13ae/docs/material-browser-pilot.md) · [Recovery evidence](https://github.com/haibui204-dev/cong-truong-crm/blob/fa32728eb2d2459a7771805ebc6e0bf551a94fef/docs/postgres-recovery-rehearsal.md).

