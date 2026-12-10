# Handoff — Slice A (PostgreSQL foundation + tasks/dossiers/files)

Date: 2026-12-10
Branch: `feat/sliceA-foundation-tasks` (PR #33, base `main` @ `0682560`)
Code head: `a632d04a6910c5335abda5dc58381ece3501520b` (runtime and test target)
Docs head: `72a4bbd` plus the 2026-12-10 docs review commits (documentation only)
CI: GREEN / CLEAN on `a632d04`, `72a4bbd` and docs head `b7e7ce0` — `material-requests`
pass 3m20s, `restore-clean-cluster` pass 31s. The workflow path filter evaluates the
full PR diff, so a docs-only push still re-runs both jobs.
Diff through `a632d04`: 45 files, +11012, 0 deletions, no `site/` changes.

## What is done (≈60% of plan)

- Migrations `001–007`: material requests, browser sessions, runtime membership lock,
  project tasks, task no-op receipts, technical dossiers, project files.
- Features: `tasks.py`, `dossiers.py`, `project_files.py`, `material_requests.py`,
  `runtime_roles.py`, `browser_app.py` (WSGI), `pilot/server.py` (legacy SQLite, API-only).
- Security hardening verified through repeated gate rounds:
  body-first parsing, in-txn session lock (`FOR SHARE OF s`), post-lock expiry recheck,
  receipt-reservation recheck, download session-before-membership, account-bound
  navigation/reads/logout, roster clearing on demotion, soft-revoke (`members.active`)
  preserving history, `EXPECTED_COLUMNS` 006→007 guard, frozen 006 fingerprints.
- Tests: 9 Postgres suites + `postgres_fixture.py`, `test_pilot_assets` (pilot TOCTOU /
  session revocation / populated revoke), `node --test tests/model.test.js` 6/6.
- CI workflows: `postgres-foundation.yml`, `postgres-recovery.yml` (both green).

## Not done (remaining ~40%)

- BoQ / scheduling / diary (PRs #23–#25), supply/labor, commercial close.
  **Integration warning:** #23–#25 were cut from `main` before Slice A. They use a
  different migration layout (`005` dossiers, `006` project files, `007` BoQ, `008`
  schedule, `009` diary) and contain none of the session-recheck fixes added here.
  Do not merge the current heads. Rebuild each on top of the merged Slice A, renumber
  the new migrations after `007`, and reapply the session/membership hardening and
  `EXPECTED_COLUMNS` contract.
- Docs directive PR #32 targets the old Pilot 0.8 / #25 baseline and the
  `integration/production-foundation-20261129` branch; it also links several documents
  that are not on `main`. Rewrite or close it after the Slice A direction is confirmed.
- Draft PRs #20–#22 remain open. Their functional scope (tasks, dossiers, project files)
  is reimplemented in #33 with the later session-recheck fixes; close them after #33 lands
  or keep them as history.

## Open gate item

Last valid gate (`cx/gpt-6.2-sol-medium` + omniroute) blocked on:
- material/task **reads** rechecking session after membership wait.

That fix is in `a632d04` (`browser_app.py` passes `token_hash` into
`tasks.read` / `list_requests` / `detail`; `_session` before `_membership` and again after
the wait; +171 lines of HTTP regressions). CI is green on it. It has **not** been through a
valid gate run yet.

## Docs review (2026-12-10)

- Added `docs/postgres-setup.md`: current setup for migrations 001–007, separate
  migration/runtime roles, seed/upgrade/run commands, object-root limits and test commands.
- `tests/README.md` now documents the Postgres suites and the runtime-role fixture, with
  the anchor used by the pilot guides; the former content is kept under “M0 cũ”.
- `README.md` now points to the PostgreSQL setup guide and pilot walkthroughs, so the
  developer preview is discoverable separately from the M0 browser demo.
- Ported the 2026-11-30 30-workflow register into `docs/` and marked it as the historical
  baseline, so the 4/30 and 5/30 claims in the pilot guides resolve.
- Fixed broken links and anchors in `architecture-and-delivery.md`, `pilot-0.4.md` and
  `pilot-0.5.md`; a local-link check now returns zero missing files or anchors.
- Moved the uncommitted `site/` accessibility edits to PR #34
  (`fix/site-a11y-20261210`): skip link, live result count, focusable errors. Verified in
  Chromium against a loopback static server; `node --check` and `node --test` pass.

## Next steps

1. Re-dispatch `reviewer-fallback` on `a632d04` (requires `omniroute/cx/gpt-6.2-sol-medium`;
   quota resets were a recurring blocker — do not substitute `reviewer`/`reviewer-fast`).
2. On valid `GATE: … → PASS`, merge PR #33 (user authorization still required).
3. Review and merge PR #34 (site accessibility) separately; it is independent of the
   PostgreSQL foundation and has no migration or CI-workflow changes.
4. Follow-up slices: PRs #23–#25 (BoQ, scheduling, diary) need a rebuild on the merged
   Slice A base before any merge; their current heads use the old migration numbering
   and predate the session-recheck fixes. Then decide #32 (rewrite or close), and the
   #20–#22 closure.

## Local state notes

- No uncommitted `site/` changes remain; only untracked `__pycache__/` directories.
- `fix/pr20-task-guards` and `fix/pr22-project-quota` remain local/unpushed. Their
  functional scope is superseded by #33; verify before deleting the branches.
