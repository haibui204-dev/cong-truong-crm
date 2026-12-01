# C59-CRM-001 · Plan reconciliation and next-increment decision

1 December 2026 · reconciliation of the 30 November audit and delivery plan
against the actual candidates and their executed evidence.

**Scope.** Read-only verification of the repository, GitHub CI and review state,
plus the locally runnable suites. No merge, deployment, rebase, branch checkout
change or PostgreSQL provisioning. No owner approval is inferred anywhere in
this document. Anything not actually executed is marked **NOT RUN**.

## 1. Candidates

| Ref | Identity | State in this workspace | Evidence used |
| --- | --- | --- | --- |
| **A · checkout** | Branch `feat/postgres-work-breakdown-boq-20261201` at `184aff6996a2eccdfff4fb52e6011550c19fc52d`, plus this documentation commit | Checked out; working tree clean before the documentation commit | Local suites (this host) + PR #22 CI |
| **B · remote tip** | `df3332d981ef8982acb54de0fc8d45046ad81d43` (PR #23; implementation `a3846e93f3aa681b4de701b5ee57674c6120394c`, documentation `df3332d…`) | **Not checked out.** Fetched read-only under the single-writer rule; `git status` remains `[behind 2]` | PR #23 CI only; no local execution |
| **Wave 0 stack** | `53dce912b5e7a780d3bc240c73b522de08ef13ae` (#15) → `3205a181524527629a82881a784255063199424f` (#16) → `fa32728eb2d2459a7771805ebc6e0bf551a94fef` (#17) | Ancestors of both candidates | Ancestry commands + historical CI |

Both candidates share base `53dce912…`. Candidate B supersedes candidate A on
the remote branch but has **not** been merged, pulled or verified in this
checkout. The 1 December handoff on candidate B is a claim by its author; its
CI identity is verified below, its business acceptance is not.

## 2. Status summary

| Area | Status | Basis |
| --- | --- | --- |
| Wave 0 ancestry (#15 → #16 → #17) | **PASS** | `git merge-base --is-ancestor` on all three SHAs |
| Wave 0 same-revision integration (pilot + PostgreSQL + recovery) | **PASS at two revisions** | PR #22 tested merge `4f84e45…`; PR #23 tested merge `96ea86d…` |
| Wave 0 #16 → #17 review sequence | **NOT RUN** | PRs #16 and #17 are open drafts with 0 reviews and no review decision |
| Wave 0 acceptance fixture and owner sign-off | **NOT RUN** | Owner decision; no fixture frozen, no sign-off recorded |
| Wave 1 rows 1, 3, 4, 5 | **PASS (automated)** | PostgreSQL suites on both tested merges; business acceptance still NOT RUN |
| Wave 1 row 2 personal work queue | **PARTIAL** | Per-module `view=mine` queues tested; consolidated inbox not ported |
| Wave 1 rows 24–25 correspondence / travel | **PILOT-ONLY** | SQLite pilot tests pass; no PostgreSQL route or module |
| Row 6 work breakdown and BoQ | **PASS (automated) on candidate B only** | 13 BoQ tests on tested merge `96ea86d…`; absent from candidate A |
| Wave 2 entry gate (owner-defined identifiers, units, decimals, rounding, effective dates, authority) | **NOT RUN** | Implementation conventions exist on candidate B; no owner decision recorded |
| Runtime gate — executable two-process behaviour | **PASS (automated)** | Admission, process loss, lost-response replay, pool bound, printed synthetic p95/p99 |
| Runtime gate — capacity measurement and owner-approved volume/dataset | **NOT RUN** | No approved volume, no 60-min peak / 5-min burst / 4-hour soak |
| Accessible history beyond the newest 20 events | **PASS (automated, tested paths)** | Dossier history 22 revisions across pages with revocation; material pages; BoQ cursors on candidate B |
| Wave 2 rows 7–10 | **NOT RUN** | Not implemented on either candidate |
| Wave 3 rows 11–17 | **NOT RUN** | No PostgreSQL implementation; audit records pilot partials only |
| Wave 4 rows 18–23, 26–27 | **NOT RUN** | No PostgreSQL implementation |
| Reserve rows 28–30 | **NOT RUN** | Not started |
| Production business acceptance | **0/30 · NOT RUN** | No named-role completion or owner sign-off recorded |

## 3. Wave 0 reconciliation

| Item | Plan claim (30 Nov) | Actual evidence | Status |
| --- | --- | --- | --- |
| #15 ancestry | Candidate includes #13–14 | `git merge-base --is-ancestor 53dce912 HEAD` → true; also `3aede1e4` (#14) true | **PASS** |
| #16 → #17 sequencing | Restricted runtime role, then clean-cluster restore, through review | #16 head `3205a181`: pilot run [46275345660](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46275345660), PostgreSQL run [46275345627](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46275345627). #17 head `fa32728e`: recovery run [46391001894](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46391001894). Both PRs are open drafts with **0 reviews**, `reviewDecision` empty. | **NOT RUN (review)**; CI exists per head |
| Same-revision jobs on one candidate | Pilot, PostgreSQL foundation and clean-cluster recovery on the selected candidate | PR #22: base `53dce912`, head `184aff6`, tested merge `4f84e4586b5fa10c96c904cc84248483cdb89e62`; [pilot](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46589221364), [PostgreSQL](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46589221270), [recovery](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46589221352) all success. PR #23: head `df3332d`, tested merge `96ea86daf825f84ebe21c4236051421adbbe894c`; [pilot](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46636570655), [PostgreSQL](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46636570659), [recovery](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46636570496) all success. | **PASS** at both tested merges |
| Inventory agreed / frozen with owners | Freeze the 30-row register with the owner and site, stores and finance leads | Register published in `docs/feature-audit-and-delivery-plan-2026-11-30.md`; no dated owner freeze or sign-off recorded | **NOT RUN** |
| Single acceptance fixture | Publish one fixture; QA retains independent expected results | Field/payment fixture exists only as a proposal inside the audit; no owner-frozen fixture | **NOT RUN** |
| Pool/deadline ownership | Confirm the owner of outstanding pool/deadline work | No recorded owner assignment | **NOT RUN** |

## 4. Register reconciliation — all 30 workflows

Status legend: **PASS** = executed automated tests on a named revision;
**PARTIAL** = some acceptance elements executed, others missing;
**PILOT-ONLY** = evidence exists only in the SQLite pilot; **NOT RUN** = no
executed evidence on the relevant revision. Business acceptance is **NOT RUN
(0/30)** for every row and is not repeated per row.

### Wave 1 — common workflows (7/30 target: rows 1–5, 24–25)

| ID | Workflow | Candidate state | Executed evidence | Status |
| ---: | --- | --- | --- | --- |
| 1 | Task assignment | PostgreSQL tasks port (`7184712`, `7e42438`), present on both candidates | `test_assign_update_and_reopen_task_in_browser`, `test_task_access_replay_and_competing_status_changes` in PR #22/#23 PostgreSQL runs | **PASS (automated)** |
| 2 | Personal work queue | Per-module `view=mine` queues for materials, dossiers and tasks in PostgreSQL; pilot `/api/inbox` not ported; no consolidated inbox route in `foundation/browser_app.py` | `test_project_personal_queue_and_older_history`, `test_current_authority_and_personal_queue`, material `view=mine` browser flow | **PARTIAL** |
| 3 | Material request approval | PostgreSQL purchase workflow (#13–14) on both candidates | 10 `test_postgres_material_requests` cases: return/resubmit/approve snapshots, replay after lost response, revocation, competing writes, exact VND | **PASS (automated)** |
| 4 | Technical dossier review | PostgreSQL dossier port (`a82d381`) | 7 `test_postgres_dossiers` cases: version decisions, history pages, revocation, browser desktop/mobile | **PASS (automated)** |
| 5 | Project files and photos | PostgreSQL private-file port (`b63b409`) | 9 `test_postgres_project_files` cases: original bytes, access changes, duplicate/competing writes, store limits, revocation ordering, browser upload/download | **PASS (automated)** |
| 24 | Operational correspondence | SQLite pilot only; no PostgreSQL correspondence route or module (grep of `foundation/` returns nothing) | Pilot `test_correspondence_and_personal_inbox` passes in local run (inside the 25-test suite) | **PILOT-ONLY**; PostgreSQL NOT RUN |
| 25 | Office requests and routing | SQLite pilot only; no PostgreSQL travel module | Pilot `test_travel_is_nonfinancial_and_private` passes locally | **PILOT-ONLY**; PostgreSQL NOT RUN |

### Wave 2 — site execution (12/30 target: rows 6–10)

| ID | Workflow | Candidate state | Executed evidence | Status |
| ---: | --- | --- | --- | --- |
| 6 | Work breakdown and BoQ | **Candidate B only**: `foundation/boq.py`, migration `007_work_breakdown_boq.sql`, `boq.html`/`boq.js`, `test_postgres_boq.py` (13 cases), recovery extension. Absent from candidate A (`184aff6`). | PR #23 PostgreSQL run: `Ran 13 tests … OK` (BoQ preview/row errors/exact totals/concurrency/replay/migration/browser) on tested merge `96ea86d…`; recovery run restores BoQ versions and receipts | **PASS (automated, candidate B)**; Wave 2 entry gate **NOT RUN** (see §5) |
| 7 | Construction schedule | Not implemented on either candidate | — | **NOT RUN** |
| 8 | Daily field diary | Not implemented | — | **NOT RUN** |
| 9 | Installed quantities | Not implemented | — | **NOT RUN** |
| 10 | Progress and delay warnings | Pilot #9 due filters only; no PostgreSQL implementation | — | **PILOT-ONLY / NOT RUN** |

### Wave 3 — supply and labour (19/30 target: rows 11–17)

| ID | Workflow | Candidate state | Status |
| ---: | --- | --- | --- |
| 11 | Project counterparties | Pilot supplier selection only; no PostgreSQL module | **NOT RUN** |
| 12 | Owner and subcontract agreements | Pilot internal reviews only; no PostgreSQL module | **NOT RUN** |
| 13 | Material allowances | No implementation | **NOT RUN** |
| 14 | Purchase orders | Material requests exist, but no purchase-order issue/outstanding-delivery workflow | **NOT RUN** |
| 15 | Deliveries and receipts | No implementation | **NOT RUN** |
| 16 | Site stock | No implementation | **NOT RUN** |
| 17 | Site attendance | No implementation | **NOT RUN** |

### Wave 4 — commercial close and reporting (27/30 target: rows 18–23, 26–27)

| ID | Workflow | Candidate state | Status |
| ---: | --- | --- | --- |
| 18 | Measured acceptance | Pilot dossier links only; certification not implemented | **NOT RUN** |
| 19 | Payment claim | Pilot return lifecycle only; PostgreSQL payment claim not ported | **NOT RUN** |
| 20 | Advance and settlement | Pilot internal review only | **NOT RUN** |
| 21 | Payables and reconciliation | Pilot one-obligation vouchers only | **NOT RUN** |
| 22 | Project budget and actual cost | No implementation | **NOT RUN** |
| 23 | Cash flow and receivables | Pilot payable data only | **NOT RUN** |
| 26 | Portfolio insight and alerts | Pilot personal counters only | **NOT RUN** |
| 27 | Quantity and payment reports | No implementation | **NOT RUN** |

### Reserve

| ID | Workflow | Status |
| ---: | --- | --- |
| 28 | Fleet and equipment | **NOT RUN** |
| 29 | RFx sourcing | **NOT RUN** |
| 30 | Assisted field notes | **NOT RUN** |

**Counting note.** The candidate B handoff counts rows 1–6 as **6/30 (20%)**
synthetic coverage. This reconciliation confirms automated behaviour for rows
1, 3, 4, 5 and 6, and treats row 2 as **PARTIAL** because the consolidated
inbox is not ported. Either way production business acceptance is **0/30**.

## 5. Systems gates

### 5.1 Integration gate — **PASS** at the named revisions, **NOT RUN** for any new head

The plan requires base, head and tested merge SHA plus pilot, PostgreSQL
foundation and clean-cluster recovery jobs on that same revision.

| Candidate | Base | Head | Tested merge | Three jobs |
| --- | --- | --- | --- | --- |
| A (PR #22) | `53dce912` | `184aff6` | `4f84e4586b5fa10c96c904cc84248483cdb89e62` | success (links in §3) |
| B (PR #23) | `53dce912` | `df3332d` | `96ea86daf825f84ebe21c4236051421adbbe894c` | success (links in §3) |

Each run log checks out the merge commit shown above. The documentation commit
created by this card changes the head, so the gate must be repeated for any
revision that includes it; that run is **NOT RUN** (no push, no PR).

### 5.2 Runtime gate before porting more modules — **PARTIAL / capacity NOT RUN**

Executed on both tested merges (CI, `test_postgres_processes.py`):

- Two independently launched application processes on one schema; bounded pool
  (`--pool-size 1`); no more than two runtime sessions observed.
- Admission rejects with `503` while the pool/lock is saturated; the second
  process stays available.
- One process killed mid-request; the survivor completes the replay; retry
  returns the original `201` receipt and exactly one business row per table.
- Lost-response replay and membership revocation covered by the material and
  file suites.
- Synthetic loopback measurements printed (not a capacity claim):
  PR #22 — `n=64 clients=4 rate=491.0/s p95=14.82ms p99=21.32ms`,
  post-failure `p95=2.71ms`; PR #23 — `rate=790.9/s p95=11.91ms p99=15.27ms`,
  post-failure `p95=1.32ms`.

Not executed: owner-approved launch volume and dataset, 60-minute peak,
five-minute threefold burst, four-hour soak, error-rate/lock-wait recording
under skew, operations-reserve budget. **Capacity gate NOT RUN.**

### 5.3 Accessible history — **PASS** for the tested paths

- `test_postgres_dossiers.test_history_pages_preserve_correlated_decisions_and_current_access`:
  22 revisions, newest-20 page plus older page, a new revision inserted between
  reads, revocation between pages, browser desktop/mobile continuation.
- `test_postgres_material_requests.test_page_bound_and_revoked_continuation`:
  52 requests across two bounded pages; revoked continuation rejected.
- Candidate B adds BoQ version/row cursors that stay scoped after a new import
  (13 BoQ cases).
Synthetic, loopback-only; not a capacity or production claim.

### 5.4 Before Wave 2 — **NOT RUN**

The gate requires the quantity surveyor, finance lead and field owner to define
project, counterparty, contract, BoQ-line and revision identifiers, units,
decimal scale, rounding, effective dates and authority to certify or adjust
quantities, with an independent QA expected-results fixture.

Candidate B implements technical conventions (code format, unit allow-list,
9-digit/3-decimal quantities, half-up whole-VND rounding, version lineage,
manager import authority) and documents them in `docs/pilot-0.6.md`. Those are
**implementation choices, not recorded owner decisions**. Effective dates,
counterparty/contract identifiers and certify/adjust authority are absent. The
field/payment fixture (100 m³ → 20 + 15 → correct to 12 → certify 30 @
VND 1,000,000/m³; obligation/payment matrix) is **NOT RUN**.

### 5.5 Before live pilot admission — **NOT RUN**

Production identity/TLS/session revocation, populated mixed-version upgrade and
forward repair, isolated service restore, physical-device field pass,
RPO ≤ 5 min / RTO ≤ 60 min proposals and owner sign-off: none executed or
approved here.

## 6. PostgreSQL-blocked list (this host)

No PostgreSQL 17 is available on this native Windows host: `psql`, `pg_ctl`,
`postgres` and `docker` are all absent from `PATH`; no WSL PostgreSQL is
provisioned. The following are therefore **NOT RUN locally**:

```sh
python3 -B -m unittest discover -s tests -p test_postgres_material_requests.py -v
python3 -B -m unittest discover -s tests -p test_postgres_runtime_roles.py -v
python3 -B -m unittest discover -s tests -p test_postgres_browser_app.py -v
python3 -B -m unittest discover -s tests -p test_postgres_dossiers.py -v
python3 -B -m unittest discover -s tests -p test_postgres_project_files.py -v
python3 -B -m unittest discover -s tests -p test_postgres_processes.py -v
python3 -B -m unittest discover -s tests -p test_postgres_boq.py -v          # candidate B only
python3 -B -m unittest discover -s tests -p test_postgres_recovery.py -v     # needs two clusters
```

Substitute evidence is the CI listed in §3 and §5 — Ubuntu 24.04, Python 3.12.3,
PostgreSQL 17.12, Chrome Headless Shell 159.0.8154.6 — at the exact tested
merge SHAs. Historical CI at other heads is not same-revision proof.

## 7. Owner decisions pending (no approval inferred)

1. Freeze/sign off the 30-workflow register and its denominator.
2. Publish the single acceptance fixture; record named-role business acceptance
   per row (currently 0/30).
3. Wave 2 domain decisions: identifiers, units, decimal scale, rounding,
   effective dates, certify/adjust authority (QS, finance and field owners).
   Candidate B's BoQ conventions need explicit ratification or correction.
4. Approve launch volume/dataset and thresholds before runtime measurement;
   record peak/burst/soak and operations-reserve results.
5. Physical-device field pass over a representative network.
6. RPO ≤ 5 min / RTO ≤ 60 min proposals and recovery acceptance.
7. Review sequencing for PRs #16, #17, #22 and #23; merge and release
   authorization. All four are open drafts with 0 reviews.
8. Confirm whether the next increment is row 7 (construction scheduling, as the
   1 December handoff proposes) or the remaining Wave 1 ports (rows 24–25, as
   the 30 November wave order proposes). This card does not assume either.

## 8. Next increment decision

**No additional module was ported by this card.** The prerequisites for adding
a module are not established:

- the audit runtime gate requires capacity measurement on an owner-approved
  volume/dataset, which is **NOT RUN**;
- the Wave 2 entry gate requires owner-defined identifiers, units, decimals,
  rounding, effective dates and authority, which are **NOT RUN**;
- the #16 → #17 review sequence is **NOT RUN** (0 reviews);
- business acceptance is **0/30**.

Candidate B already contains a row 6 BoQ import. It is recorded here as
**superseding remote evidence**, not as a satisfied gate: it was implemented
before the Wave 2 owner decisions were recorded, it is not checked out or
locally verified in this workspace, and PR #23 has 0 reviews and no business
acceptance. Porting further modules here would contradict the audit gate rather
than advance it.

**Recommended follow-up.** Rebase or cherry-pick the documentation commit from
this card onto `df3332d`, run the three CI workflows on the resulting head, and
obtain independent review of PR #23 before any further port. Then close the
owner decisions in §7.

## 9. Candidate, rollback and limitations

- **Base revision:** `184aff6996a2eccdfff4fb52e6011550c19fc52d`.
- **Candidate:** this documentation-only commit on branch
  `feat/postgres-work-breakdown-boq-20261201` (exact SHA recorded in the task
  handoff). Files added: `docs/plan-reconciliation.md`,
  `docs/evidence/c59-crm-001-2026-12-01.md`. No application, test, migration,
  configuration or permission file changed.
- **Remote tip observed:** `df3332d981ef8982acb54de0fc8d45046ad81d43` (PR #23),
  fetched but not merged or checked out; the checkout stays at `184aff6` for
  this card.
- **Rollback:** revert the documentation commit (`git revert <candidate>`); if
  it is never shared, delete the commit or the two added files. No reset of
  pre-existing work, no force-push, no remote branch change.
- **Limitations:** native Windows cannot run the PostgreSQL or recovery suites
  and fails the POSIX `0600` backup-permission assertion (documented in
  `tests/README.md`); local browser runs are simulated viewports on Chrome
  158.0.8127.37, not a physical device; CI evidence is Ubuntu 24.04 synthetic
  data; candidate B was not executed locally; no owner acceptance, merge,
  deployment or release is claimed.

## 10. Evidence index

Exact commands, outputs, CI identities and environment facts are retained in
[`docs/evidence/c59-crm-001-2026-12-01.md`](evidence/c59-crm-001-2026-12-01.md).
