# Pilot 0.8 handoff · Daily field diary

## Task and ownership

- Register row 8, daily field diary, Pilot 0.8 rebuild. Kanban task `t_a04aac0f`.
- Implementer: `c59-worker-a`. Independent reviewer: `c59-review`. Acceptance: `c59-lead` / project owner.
- Base: `integration/production-foundation-20261129` @ `53dce912b5e7a780d3bc240c73b522de08ef13ae`.
- Verified cumulative parent: `5e8a3c6553b2889f7ae87e86c4bb2892029a2a8f` (Pilot 0.7, PR #24), tree `71d0ff30e2c9df8d67cd92e7fcf0c1f573603efa`.
- Candidate branch: `feat/pilot-0.8-daily-diary`, created from the verified head. After the owner's 2026-12-02 publication authorization it is pushed and draft PR [#25](https://github.com/haibui204-dev/cong-truong-crm/pull/25) targets `integration/production-foundation-20261129`; no merge or deploy. The exact head and tree are recorded on the Kanban card and PR.

## Purpose and fixture

One scheduled, BoQ-linked task is recorded for two Vietnam business dates (`2026-12-02`, `2026-12-03`) by one crew. Each day stores work done, labor, materials and site conditions. The author saves and submits; a manager who is not the author approves; the manager can reopen an approved day; the author corrects it as revision 2 while revision 1 and its approval decision stay readable. Synthetic data only.

## Changed files

- `foundation/migrations/009_daily_field_diary.sql` (new) — five tables, immutability triggers, transition trigger, deferred completeness/pin trigger. Migrations 001–008 are unchanged.
- `foundation/diary.py` (new) — bounded commands, idempotent receipts, Vietnam business date, pinned schedule/BoQ resolution, list/detail reads and history.
- `foundation/browser_app.py` — `/diary` assets and `/api/.../diary` routing, list cursor, day detail, receipt endpoint, account binding.
- `foundation/runtime_roles.py` — read/insert/update grants and the exact table contract for the five diary tables.
- `foundation/static/diary.html`, `foundation/static/diary.js`, `foundation/static/style.css`, `foundation/static/index.html`, `foundation/static/app.js` — mobile-first Vietnamese diary page and project navigation.
- `tests/test_postgres_diary.py` (new) — 12 API/domain tests including upgrade from populated 008, a labor-hours decimal round-trip through a correction, and a two-project scoping test.
- `tests/test_postgres_diary_browser.py` (new) — 3 Chromium journeys at 1440×900 and 390×844.
- `.github/workflows/postgres-foundation.yml` — runs both new suites.
- `tests/README.md`, `docs/pilot-0.8.md` (new) — commands and workflow contract.
- `tests/test_postgres_boq.py`, `tests/test_postgres_schedule.py` — updated migration-head assertions for 009.
- `tests/test_postgres_recovery.py` — diary history is created, dumped, restored, re-authorized and checked for immutability; late diary writes must be absent.

## Contracts and invariants

- `diary_days` has one row per project and Vietnam business date, with `draft → submitted → approved → reopened`. Only the author saves/submits; only a non-author manager approves/reopens.
- Each save inserts an immutable `diary_revisions` row with labor and material children. `approve`/`reopen` events bind to the revision they decided. Reopening never rewrites revision 1.
- A day pins `schedule_revision`, `schedule_item_id`, `boq_version` and `boq_item_id` on revision 1. Corrections must keep those pins; the date must stay inside the pinned task window. Later schedule/BoQ revisions do not drift existing days.
- Commands are idempotent per `(actor, command_key)`. A key reused with different input, a stale `base_revision`, or a stale review revision returns 409. Receipts are readable through `GET /diary/commands/{key}` by their actor only.
- Bounds: body 64 KiB; 10 labor rows; 20 material rows; crew 100; work done 2000; note 500; temperature −10…60; hours 0.5…24; material quantity > 0 with at most three decimals; list page 50 default and 100 maximum.
- PostgreSQL rejects updates/deletes on revisions, labor, materials and events, deletes of days, day updates without a matching event, incomplete revisions, changed pins and day/history divergence. Runtime roles have no DELETE and no mutable-column UPDATE beyond `diary_days(state, version, revision)`.

## Environment actually used

- Native Windows 10 (19045), MSYS bash; documented in `AGENTS.md` as not the full-QA OS.
- Python 3.12.10 in an isolated venv at `D:/fastcons-work/venv-c07`.
- PostgreSQL 17.7, disposable cluster at `127.0.0.1:55432`, database `crm_test`; no real data.
- Node 24.19.0; Playwright 1.65.2 with Chromium headless shell; psycopg 3.3.4; waitress 3.0.2.

## Verification evidence

Run from the candidate checkout with `CRM_TEST_ADMIN_DSN=postgresql://crm_admin@127.0.0.1:55432/crm_test`:

| Suite | Result |
| --- | --- |
| `test_postgres_material_requests.py` | 10 tests OK |
| `test_postgres_runtime_roles.py` | 12 tests OK |
| `test_postgres_browser_app.py` | 12 tests OK |
| `test_postgres_dossiers.py` | 7 tests OK |
| `test_postgres_project_files.py` | 9 errors — rejects non-POSIX object directories on native Windows |
| `test_postgres_processes.py` | 2 run, 1 failure — loopback launcher exits on the same documented object-directory requirement |
| `test_postgres_boq.py` | 13 run; 1 error from the same POSIX object directory and 1 pre-existing mobile Chromium assertion that also failed before this change |
| `test_postgres_schedule.py` | 8 tests OK |
| `test_postgres_schedule_browser.py` | 4 tests OK |
| `test_postgres_diary.py` | 12 tests OK |
| `test_postgres_diary_browser.py` | 3 tests OK |
| Legacy `test_pilot_server.py` | 25 run, 1 failure — native-Windows backup file mode 0666 vs POSIX 0600 |
| Legacy `test_pilot_reads.py` | 8 tests OK |
| Legacy `test_payment_flow.py` | 3 tests OK |
| `node --test tests/model.test.js tests/pilot_planning.test.js` | 7 pass |
| `node --check pilot/ui.js` | OK |

Restore rehearsal: `pg_dump --format=custom --schema=<synthetic>` then `pg_restore --single-transaction --no-owner --no-acl --role=<owner>` into a second disposable database. Restored diary read returned `approved`, revision 1, BoQ `MONG`, material `20.000`, three history events; refreshed grants passed `validate_runtime`; an owner rewrite of `diary_events` was rejected with `CheckViolation`.

Migration checks: 009 applied cleanly as a non-superuser owner in a fresh schema; `test_postgres_diary.py::DiaryUpgradeTests` applies 001–008 with material and BoQ/schedule history, then 009, and confirms the old snapshots and receipts are unchanged.

## Findings and repairs during implementation

- Initial material validation accepted a zero quantity and produced a 500 instead of 400; added a positive minimum and explicit weather validation.
- The detail endpoint originally omitted `diary_date`; fixed so the UI can label the selected day.
- The UI pre-filled a blank labor row with worker/hour defaults and treated a default material unit as content; both produced avoidable 400s. Rows now require a trade or material name.
- The historical-revision view re-showed the editor; controls now require `selected_revision === revision`.
- Existing BoQ and schedule upgrade tests asserted the old migration head; updated to include 009.

## Review round 1 findings and repairs

- `HOURS` in `foundation/diary.py` allowed one decimal only in the `0.x` branch, so a day saved with `0.5` hours read back from PostgreSQL as `"0.50"` and could not be re-saved as a correction. The branch now accepts `0.5`–`0.99` with one or two decimals (`0\.(?:[5-9][0-9]?)`), matching the migration check `hours >= 0.5 AND scale(hours) <= 2` and the documented 0.5–24 range. Boundary probe: `0.5`, `0.50`, `0.75`, `0.9`, `0.99`, `1.75`, `23.99`, `24`, `24.0` accepted; `0.4`, `0.49`, `0.05`, `0.500`, `24.01`, `8.123` rejected.
- Added `test_labor_hours_decimals_round_trip_through_corrections`: saves `0.5`, `0.50` and `0.75`, reads each revision back and re-saves the returned `numeric(5,2)` value as the next revision, then confirms `0.4`, `0.49` and `24.01` are rejected without creating a revision.
- Added `test_cross_project_work_items_and_days_stay_scoped`: one account is a member of two projects; project A's `schedule_item_id` is rejected by project B (400, nothing written), project A's BoQ item cannot be pinned by a project B schedule baseline (400), project B's item is rejected by project A, both projects can list and read the same date with their own crew/BoQ, and no revision stores the other project's work item.
- Restored the original formatting of the `DELETE FROM boq_work_items` entry in `tests/test_postgres_recovery.py`; no content change.

## CI, publication and blockers

Owner publication authorization was recorded on 2026-12-02. Draft PR [#25](https://github.com/haibui204-dev/cong-truong-crm/pull/25) targets `integration/production-foundation-20261129`; no merge, deploy or real data. The task worktree is `D:/fastcons-work/candidate-07`.

The first Ubuntu run on `fc6d08d` passed `pilot-qa` and `postgres-foundation` but failed `postgres-recovery`: the diary assertions added to `tests/test_postgres_recovery.py` unpacked five `request(...)` results as two values while the helper returns `(status, body, headers)`. After that repair the suite exposed a second test-only defect: an actor-scoped receipt probe used the source app's manager cookie against the restored app and received `401` instead of the expected `404`; it now uses the restored manager session. No assertion content, application code or other recovery step changed. These failures were not observable on native Windows because the recovery suite needs Docker and two service containers.

Known limitations: the recovery suite cannot execute on this host because it requires Docker and two service containers; the local dump/restore rehearsal above covers the same diary path. Three foundation suites and the legacy backup assertion require the POSIX environment that `AGENTS.md` assigns to Ubuntu/WSL2; they were not weakened or skipped.

## Next action

Verify 3/3 Ubuntu CI on the repaired head (`pilot-qa`, `postgres-foundation`, `postgres-recovery`), then request an independent re-review of the recovery-test repair. After 3/3 CI succeeds on the same tested merge, record remote synthetic coverage as 8/30 (26.7%). No merge or deploy without a separate owner decision.
