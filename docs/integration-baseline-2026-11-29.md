# Shared integration candidate · 29 November 2026

This handoff establishes `integration/production-foundation-20261129` as the shared candidate for new dependent Fastcons rebuild work. It starts from reviewed PR #14 head `3aede1e424da3c4287bbed8f4f884dbecf5828ab`, then adds these integration instructions and CI base coverage. The integration draft PR targets `dev/production-foundation`; existing draft PRs keep their heads and bases.

The candidate is synthetic development work. It does not establish production readiness, deploy a service, accept real data or merge the existing stack.

## Pinned source stack

These are the verified source heads at this handoff. Refresh remote state before editing; a branch name alone is not immutable evidence.

| Draft PR | Head branch | Source head SHA | Existing base |
| --- | --- | --- | --- |
| [#9](https://github.com/haibui204-dev/cong-truong-crm/pull/9) | `audit/ui-bugs-20261129` | `2a0ede584728801191cbf301b8c2287a9e20be9e` | `sprint/08-10-commercial-review` |
| [#11](https://github.com/haibui204-dev/cong-truong-crm/pull/11) | `perf/bounded-module-reads-20261129` | `cec978260d034eca720de22bce5063159fcbf8d9` | `audit/ui-bugs-20261129` |
| [#12](https://github.com/haibui204-dev/cong-truong-crm/pull/12) | `dev/production-foundation` | `ebcf6bccd3a661be86d52551b57669fd096428d9` | `perf/bounded-module-reads-20261129` |
| [#13](https://github.com/haibui204-dev/cong-truong-crm/pull/13) | `feat/postgres-material-purchases` | `df3364183671029aae145f8de70acdaf777957b6` | `dev/production-foundation` |
| [#14](https://github.com/haibui204-dev/cong-truong-crm/pull/14) | `feat/postgres-material-browser` | `3aede1e424da3c4287bbed8f4f884dbecf5828ab` | `feat/postgres-material-purchases` |

The integration branch contains these changes through ancestry. `dev/production-foundation` is also the head of open PR #12, so advancing it directly would enlarge that PR. A successor candidate keeps the existing review boundaries intact. `main` remains the earlier M0 at `0682560492fdc25398945ac1ae67953a578d7450` at this handoff.

## What is integrated

- Existing Python/SQLite pilot, audit fixes and bounded module reads.
- Engineering and parallel-development instructions from PR #12.
- PostgreSQL material-request domain, immutable revisions/history, scoped authorization, idempotency and independent-connection race tests from PR #13.
- Loopback HTTP/browser material workflow from PR #14, including preserved user input after stale-version conflicts and retained retry keys after committed writes followed by failed refreshes.

The browser source at `3aede1e424da3c4287bbed8f4f884dbecf5828ab` passed [PostgreSQL CI run 46271265817](https://github.com/haibui204-dev/cong-truong-crm/actions/runs/46271265817). That run tested merge commit `94d0752a5002fb999e5cbdbc87fea098557aceac` against base `df3364183671029aae145f8de70acdaf777957b6`: 10 domain tests and 9 HTTP/browser tests on Ubuntu 24.04, Python 3.12.3 and PostgreSQL 17.12, with Chrome Headless Shell 159.0.8154.6. The recovery coverage includes 14 scenarios across five added browser test methods; the core workflow runs at 1440×900 and 390×844. These are simulated viewports, not physical-device evidence.

This historical pass is a source prerequisite. The new integration PR must also pass both workflows on its actual merge candidate; its PR description records the final head, base, tested merge SHA and run links without making this file self-referential.

## Integration gates and handoff

1. Fetch the integration branch and record `git rev-parse HEAD` before starting a task. Compare it with the integration PR's latest head and accepted CI evidence.
2. Start one feature branch per claimed task and target a draft PR to `integration/production-foundation-20261129`. Do not retarget existing drafts or push unrelated work to their branches.
3. Require **CRM pilot QA** for the shared candidate: server/read/payment regressions, JavaScript regressions, full pilot browser journeys and UI recovery on desktop/mobile viewports.
4. Require **CRM PostgreSQL foundation** for PostgreSQL changes: domain/concurrency/migration tests plus the HTTP/browser and recovery suite on real PostgreSQL and Chromium. Its path filters include the relevant foundation, test and workflow files.
5. Record actual OS/runtime/browser, exact base/head and tested merge SHA, commands/counts and remaining limits in each handoff. A new commit requires a fresh applicable CI result.

Both workflows accept the integration branch as a PR base. The legacy workflow remains active for every PR targeting it; PostgreSQL checks run for the relevant paths. See [test instructions](../tests/README.md), the [PostgreSQL domain contract](material-purchase-foundation.md) and the [browser sandbox](material-browser-pilot.md) for reproducible commands.

## Next approved slice

The next draft PR separates migration/provisioning credentials from the PostgreSQL application runtime. Acceptance requires positive material workflows under an actual restricted login, denied protected writes and schema changes, preserved membership-revocation ordering, and fresh/populated migration evidence. It must not weaken authorization locks to obtain a green permission test.

Connection pools and total deadlines, independent operating-system processes, timed restore/reconciliation and the financial evidence/allocation contract remain later work. Green sandbox checks establish only the tested boundaries.
