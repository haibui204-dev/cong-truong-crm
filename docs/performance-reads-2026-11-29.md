# PROD-02: bounded reads and active-module loading

Date: 29 November 2026 (Asia/Ho_Chi_Minh).

This work follows the approved [backend audit](backend-production-audit-2026-11-29.md) and [production capacity plan](production-capacity-plan.md). PR #10 was merged into the existing audit integration branch at `2a0ede584728801191cbf301b8c2287a9e20be9e`. That merge did not advance `main` or deploy the application.

## Problem and scope

The prior manager refresh requested 14 resources and constructed every module even while displaying only one. At 5,000 synthetic records per main module, it returned 17,764,611 uncompressed JSON bytes and executed 30,043 SELECT statements. Lists expanded histories and repeated role/event queries per record.

This package bounds collection responses and removes that all-module refresh. It retains the local Python/SQLite sandbox and existing financial/workflow rules. The production runtime, PostgreSQL migration, account operations and global resource admission remain separate packages in the approved plan.

## Read contract

Collection responses use the following envelope:

```json
{
  "items": [],
  "next_cursor": null,
  "limit": 50
}
```

The default page size is 50 and the maximum is 100. A client explicitly requests the next page with `cursor`; it does not automatically download every page. Cursors bind the authenticated identity, route, page limit and filters. Each request rechecks current access. Malformed or mismatched cursors/parameters receive a controlled 400. A cursor is a position in an authorized live view, not an access grant or a financial snapshot.

The sandbox signing key is ephemeral. Restarting it invalidates old cursors; the UI must return to the first page. Production replicas will require a deliberate shared key/rotation policy and a versioned API compatibility strategy.

Searchable option lists and ordinary collections use bounded `q` search where supported. Inbox additionally accepts `due=all|overdue|today|week|undated`; filtering happens before pagination. Its `summary` describes all authorized actionable rows, and `matched` describes the filtered result rather than the visible page. `business_date` identifies the Vietnam date used for deadline classification.

| Resource | Bounded work |
|---|---|
| Tasks, proposals, office records, audit and intake | Authorized collection page |
| Technical, payment and commercial lists | Current record/action summary; no expanded historical collections |
| Dossier detail/history | Initial bounded history plus continuation cursor; additional history fetched on demand |
| Commercial events | Separate bounded event continuation |
| Finance | Obligation page with paid/balance calculated from all allocations |
| Finance recognition options | Separate `/finance/eligible` page |
| Finance voucher history | Separate `/finance/{id}/payments` page |
| Members, suppliers and accepted technical options | Authorized search/page controls for dependent forms |

The collection envelope replaces the prior raw arrays in this synthetic pilot. Frontend and backend changes are delivered together; restart the sandbox and reload open browser tabs when changing revisions. Archived full-list measurements remain evidence for their pinned baseline, not for this API revision.

## User interactions and correctness

Navigation requests the active module's data and its necessary dependencies. Templates do not need business-data reads. History and dependent options load when requested. Pagination replaces the visible page, so repeated navigation does not accumulate the whole dataset in the DOM.

Opening an inbox item must retrieve that specific authorized record even if it is beyond a collection's first page. It must not scan every intervening page. Drafts remain scoped to project, record and version; project/session changes clear private state. Obsolete GET responses must not overwrite a newer module/project, and mutation requests must not be aborted merely because navigation changes.

Authorization and separation of duties continue to consider all relevant events. Truncating a displayed history must never make a previous reviewer eligible to approve again. Settlement validation uses an exact authorized technical-record lookup; an accepted record remains valid even if it is outside the first option page.

Each obligation's paid amount and available balance include all valid allocations, independently of the voucher page being displayed. The change does not introduce project-wide money aggregates or floating-point conversions. It preserves the distinction between workflow approval, recognized obligations and recorded payments.

Live cursor pagination can reflect intervening edits. Changing due dates or states can move rows between pages; deterministic ordering does not create snapshot consistency. Financial reconciliation/export snapshot contracts remain part of the production plan.

## Navigation recovery review

The review added deferred-request regressions for three user-visible failures: a completed save reopening an older proposal after another was selected; a failed save losing its pending draft after navigation; and an inaccessible pinned record preventing its otherwise authorized list from loading. The fixes preserve the latest selection, retain unconfirmed draft values until a write succeeds, and recover the list when a selected record is no longer available. A confirmed write clears only its own pending draft in the same project/session epoch. Session/project changes still clear private draft state.

## Measurement and verification

The bounded-read probe reuses the original deterministic 100/1,000/5,000-record fixtures. It records first-page response rows, uncompressed bytes, SQL SELECT counts and three serial loopback timing samples after a traced warm-up. Its finite fixture and runtime bounds are documented in [tests/performance](../tests/performance/README.md).

The [recorded result](benchmarks/2026-11-29-bounded-reads.json) fingerprints the Python API modules that ran. All sampled query counts remained unchanged across the three scales; integrity, foreign keys and full-allocation obligation balances passed.

At 5,000 records per main module:

| Read path | Historical full-list SELECTs | Current first-page SELECTs | Historical full-list bytes | Current first-page bytes | Current rows |
|---|---:|---:|---:|---:|---:|
| Manager inbox | 10,003 | 3 | 2,060,780 | 9,698 | 50 |
| Tasks | 3 | 3 | 1,970,000 | 19,961 | 50 |
| Payment cases | 10,003 | 4 | 2,182,786 | 14,885 | 50 |
| Technical cases | 5,003 | 3 | 5,395,286 | 33,273 | 50 |
| Commercial cases, manager | 5,002 | 4 | 1,896,467 | 25,087 | 50 |
| Commercial cases, author | 15,004 | 4 | 6,804,898 | 30,130 | 50 |

The old manager commercial list contained 1,666 visible records because the fixture spans three commercial kinds; the author's list contained all 5,000 own records. The new pages retain those visibility rules and make remaining records reachable through search and continuation.

First pages and the historical full-list baseline intentionally return different amounts of data. A stable SQL statement count does not mean the database examines a constant number of rows: counts, search and inbox summaries still need query-plan and data-growth review. These diagnostics do not establish supported concurrent-user counts, production throughput or browser response-time guarantees.

That distinction is visible in this run: the inbox's median loopback time still grew with the authorized dataset, reaching about 48 ms at the largest fixture, while response size stayed below 10 KB. The plan's later inbox/read-model or indexing work must be driven by realistic workload and cardinality; the small shared-host measurement is not a latency guarantee. Ordinary sampled pages were below the proposed 100 KB budget, but this change enforces row/input limits rather than a universal serialized-byte ceiling.

Functional verification covers the revised page contract, traversal, filters, cursor scope, option visibility, historical permissions, finance balances and query counts, together with existing workflow/browser regression suites.

Review also reproduced a valid Unicode cursor edge: 150-character emoji sort values could exceed the token decoder's size limit when JSON escaped each character. Compact UTF-8 cursor serialization fixes it, with an integration regression traversing the affected supplier pages. This retains signatures and scope checks.

## Verification evidence

The initial review candidate `f38fdf3a1cc7877ccf9be93a1c827716c612d9a8` passed [GitHub Actions run 46247502993](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46247502993):

| Gate | Observed result |
|---|---|
| Existing server, authorization and recovery suite | 25 tests passed |
| Bounded reads, histories, options, cursors and finance | 8 tests passed |
| Payment workflow policy | 3 tests passed |
| JavaScript logic and date handling | 7 tests passed; UI syntax check passed |
| Complete business browser workflow | Passed at 1440×900 and 390×844 |
| Focused UI recovery and page navigation | Passed at both viewports, including delayed success/failure and unavailable pinned records |

Browser execution used Chromium `159.0.8154.6` with isolated generated fixtures. The workflow saved synthetic screenshots for visual review. This is desktop Chromium and mobile viewport coverage; physical-device and Safari validation remain outside this evidence.

Screenshot review found that native mobile selects clipped the final characters of long supplier and approval labels. The review refinement adds a wrapping full selected-value summary to remote option controls, so the selected identity remains readable after changing the search. Its focused assertion and the full suites run again on the final review candidate. The current candidate's exact commit, final CI run and review status are recorded in [PR #11](https://github.com/haibui204-dev/cong-truong-crm/pull/11); no production capacity is inferred from these correctness checks.
