# Handoff — Slice A (PostgreSQL foundation + tasks/dossiers/files)

Date: 2026-12-10
Branch: `feat/sliceA-foundation-tasks` (PR #33, base `main` @ `0682560`)
Head: `a632d04a6910c5335abda5dc58381ece3501520b`
CI: GREEN / CLEAN — `material-requests` pass 3m14s, `restore-clean-cluster` pass 31s
Diff: 45 files, +11012, 0 deletions, no `site/` changes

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
- Tests: 10 Postgres suites + `postgres_fixture.py`, `test_pilot_assets` (pilot TOCTOU /
  session revocation / populated revoke), `node --test tests/model.test.js` 6/6.
- CI workflows: `postgres-foundation.yml`, `postgres-recovery.yml` (both green).

## Not done (remaining ~40%)

- BoQ / scheduling / diary (`007–009` originally; PRs #23–#25), supply/labor, commercial close.
- Docs directive PR #32.

## Open gate item

Last valid gate (`cx/gpt-6.2-sol-medium` + omniroute) blocked on:
- material/task **reads** rechecking session after membership wait.

That fix is now pushed in `a632d04` (`browser_app.py` passes `token_hash` into
`tasks.read` / `list_requests` / `detail`; `_session` before `_membership` and again after
the wait; +171 lines of HTTP regressions). CI is green on it. It has **not** been through a
valid gate run yet.

## Next steps

1. Re-dispatch `reviewer-fallback` on `a632d04` (requires `omniroute/cx/gpt-6.2-sol-medium`;
   quota resets were a recurring blocker — do not substitute `reviewer`/`reviewer-fast`).
2. On valid `GATE: … → PASS`, merge PR #33 (user authorization still required).
3. Follow-up slices: PRs #23–#25 (BoQ, scheduling, diary), #32 docs.

## Local state notes

- `site/app.js`, `site/index.html`, `site/styles.css` have uncommitted modifications
  (pre-existing, deliberately left out of the PR).
- Untracked `__pycache__/` dirs in `foundation/`, `pilot/`, `tests/`.
- `fix/pr20-task-guards` and `fix/pr22-project-quota` remain local/unpushed by design.
