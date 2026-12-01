# FastCons engineering handoff · Pilot 0.7

Pilot 0.7 adds versioned construction scheduling for the synthetic PostgreSQL pilot. A project manager publishes a baseline with tasks, milestones, finish-to-start dependencies and optional links to items in a specific BoQ version. Later schedule revisions update dates. Members can compare a selected revision against the baseline in a Gantt chart. [Operator walkthrough and upgrade instructions](pilot-0.7.md)

## Resume development

| Item | Reference |
| --- | --- |
| Owner | FastCons integration |
| Shared integration target | `integration/production-foundation-20261129` at `53dce912b5e7a780d3bc240c73b522de08ef13ae` |
| Predecessor | [Pilot 0.6, PR #23](https://github.com/haibui204-dev/cong-truong-crm/pull/23) at [`df3332d981ef8982acb54de0fc8d45046ad81d43`](https://github.com/haibui204-dev/cong-truong-crm/commit/df3332d981ef8982acb54de0fc8d45046ad81d43) |
| Pilot 0.7 branch | `feat/postgres-construction-scheduling-20261201` |
| Schema change | `008_construction_schedule.sql` and restricted runtime grants. |

Fetch the branch and confirm its head against the draft PR. The cumulative PR targets the same shared integration branch as Pilot 0.6 so GitHub runs all three established workflows. Review the incremental change from PR #23 to isolate scheduling.

## Verification

Local Debian 13 validation used Python 3.12.14, PostgreSQL 17.12, and Chromium 156.0.8078.79 with Playwright 1.65.2. The nine foundation suites passed 77 tests, including 12 schedule tests. Coverage includes the populated 007-to-008 upgrade, two independent server processes competing to publish, an interrupted post and a stale retry, and the Gantt chart at 1440×900 and 390×844. The 390×844 viewport is simulated. Some local Waitress test threads reported a socket close during teardown after their assertions passed.

The clean-cluster rehearsal passed with two disposable PostgreSQL clusters and native tools over loopback. It confirmed restored schedules, BoQ links, permissions and replay receipts, and excluded the schedule revision published after the backup. The legacy pilot passed 36 Python tests, seven JavaScript tests and both Chromium browser suites. [Test guide](../tests/README.md) · [Recovery rehearsal](postgres-recovery-rehearsal.md)

Pilot 0.6 established 6/30 (20%) synthetic workflow coverage. Pilot 0.7 is the row 7 candidate. Add it to the verified count for **7/30 (23.3%)** after all three GitHub Actions jobs pass on the same tested merge. Production business acceptance remains **0/30**. [Workflow register](feature-audit-and-delivery-plan-2026-11-30.md)

## Next work

After the scheduling gate, the next register row is **row 8, daily field diary**. The site role records work, labor, materials and conditions on mobile and reopens the approved day. Preserve the project and work-item references needed by installed quantities. Field acceptance requires a physical-device pass and business-owner sign-off.
