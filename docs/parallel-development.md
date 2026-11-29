# Parallel development across operating systems

This guide coordinates full-stack development of `haibui204-dev/cong-truong-crm` from separate computers and operating systems. Git commits, reviewed contracts and reproducible test evidence are the shared interface. Each machine keeps its own runtime, dependencies, synthetic database and temporary output.

Read the repository [AGENTS.md](../AGENTS.md), [engineering directive](engineering-directive.md), [product scope](product-scope.md) and [production capacity plan](production-capacity-plan.md) before starting. The current synthetic-data and draft-PR boundaries remain active. Publishing these documents does not authorize production deployment, real-data import, external integration or merging.

## Shared starting point

The designated shared development candidate is **`integration/production-foundation-20261129`**, starting from reviewed PR #14 head **`3aede1e424da3c4287bbed8f4f884dbecf5828ab`**. It contains the dependent PR #11–14 stack, including the browser recovery fixes. The [integration baseline](integration-baseline-2026-11-29.md) records the pinned source heads, existing branch relationships and acceptance checks.

The previous shared branch, `dev/production-foundation`, was created from PR #11 head `cec978260d034eca720de22bce5063159fcbf8d9` and remains the head of draft PR #12. Its branch and the existing draft PR bases are preserved. New dependent work starts from the integration candidate; publishing that candidate does not merge the stack or release it.

Start feature branches from the latest agreed commit on the shared development branch and target feature draft PRs back to that branch until the integration owner explicitly publishes a replacement baseline. Record both branch and exact starting SHA. Do not start from `main` merely because Git selects it by default: it currently contains the earlier M0 prototype.

The integration owner records dependency changes, candidate SHAs and accepted test evidence. Any later merge or baseline consolidation follows the project owner's authorization and repository rules. A change of baseline requires fetching it, comparing dependencies and rerunning affected checks; silently retargeting a PR is insufficient.

## Machine and branch isolation

- Use a separate clone on every machine or OS. Share committed source through GitHub; do not synchronize a live working directory through a shared folder or consumer file-sync service.
- Give each task one accountable owner and one branch, for example `work/<owner>/<short-task>`. Keep unrelated changes in separate PRs.
- Never push concurrently to the same branch from different machines. To transfer work, the current owner commits and pushes, records the head SHA and relinquishes the task; the next owner fetches and verifies that SHA before editing.
- Git worktrees can separate branches on the same machine. Each worktree still needs an isolated runtime and database. A worktree is not a way to share an active checkout across operating systems.
- Never share `.venv`, dependency caches, SQLite databases, runtime lock files or running server state between operating systems. Committed dependency lockfiles remain shared source. Create a fresh synthetic database for each task/test run using the documented instructions; retain old fixtures separately when investigating an upgrade.
- Keep credentials, databases, user documents, generated caches and local configuration out of commits. Do not globally normalize line endings or rename files solely by case as an incidental change. Review the diff for OS-generated noise.
- Use exact filename/import casing and portable path APIs. Do not create case-only duplicate paths, Windows-reserved filenames, hardcoded developer paths or OS separators in stored identifiers.
- Use the repository's documented runtime versions and setup commands. A developer's preferred local environment does not silently become the project standard.

## Clone and start a task

Run these Git commands in your chosen environment after authenticating to the private repository using your normal GitHub credentials. For Windows with WSL2, run them inside the Linux environment and keep the checkout under its Linux filesystem, such as `/home/<user>/src`, rather than `/mnt/c`. [Microsoft filesystem guidance](https://learn.microsoft.com/en-us/windows/wsl/filesystems)

```sh
git clone --branch integration/production-foundation-20261129 https://github.com/haibui204-dev/cong-truong-crm.git
cd cong-truong-crm
git fetch origin
git rev-parse HEAD
git switch -c work/your-name/prod03-runtime
```

Replace the example owner/task branch with your claimed task. Record the printed starting SHA and compare it with the latest integration PR handoff. After a reviewable commit, push your task branch with `git push -u origin HEAD` and open a **draft** PR with base `integration/production-foundation-20261129`. The integration owner handles authorized changes to the shared branch; contributors do not push unrelated work directly to it.

## Runtime and platform status

The current pilot requires Python 3.12 and Node with its built-in test runner; core tests do not require `npm install`. Browser tests use the repository's existing `playwright==1.65.2` pin and its matching Chromium. Current CI records actual Python/SQLite/Node versions but does not yet pin every runtime patch or Node major. A production toolchain pin is a separate reviewed change with verification.

| Environment | Current status | Development route |
| --- | --- | --- |
| Ubuntu 24.04 | Existing full functional/browser CI environment | Use the POSIX commands below and the PR's exact CI evidence. |
| Windows with WSL2 | Recommended Linux development route; no separate host-specific verification claimed | Keep source, venv, databases and temporary files on the WSL Linux filesystem. |
| Native macOS | Commands provided; execution not verified by current CI | Use a separate Python 3.12 environment, record versions/results, and keep Ubuntu CI as the integration gate. |
| Native Windows PowerShell | Local exploration is possible; full-suite compatibility is unresolved | Use WSL2 for the full current suite; do not claim native parity from partial checks. |

The native-Windows blocker is concrete: the [backup test](../tests/test_pilot_server.py) asserts POSIX private mode `0600`, while [backup creation](../pilot/backup.py) relies on POSIX mode bits. Native Windows needs an equivalent ACL-aware implementation and test. Do not remove or skip the privacy assertion to produce a green result. Python documents the platform limits of mode-based permission APIs. [Python OS documentation](https://docs.python.org/3.12/library/os.html#os.chmod)

The bounded-read and data-growth probes use `SIGALRM`; see [performance diagnostics](../tests/performance/README.md). They are POSIX commands and are not native-Windows acceptance checks.

## Linux macOS and WSL setup

From the repository root, install Python 3.12 and Node using your approved local toolchain, then create an environment for this checkout. Invoke the venv interpreter directly; activation is optional. Virtual environments must be recreated at a new path or on another OS. [Python venv documentation](https://docs.python.org/3.12/library/venv.html)

```sh
python3.12 -m venv .venv
export PYTHONUTF8=1
.venv/bin/python --version
.venv/bin/python -c "import sqlite3; print('SQLite', sqlite3.sqlite_version)"
node --version
```

Start a new synthetic database in a private temporary directory:

```sh
crm_sandbox="$(mktemp -d)"
.venv/bin/python -B pilot/server.py --database "$crm_sandbox/crm.sqlite" --port 8090
```

Open `http://127.0.0.1:8090/`. Generated credentials are local test credentials; do not commit or publish them. Use a different port for another server on the same host. Stop with Ctrl+C. Do not reuse an incompatible old database to substitute for a fresh initialization test.

Run checks one at a time and stop to investigate any failure:

```sh
.venv/bin/python -B tests/test_pilot_server.py -v
.venv/bin/python -B tests/test_pilot_reads.py -v
.venv/bin/python -B tests/test_payment_flow.py -v
node --test tests/model.test.js tests/pilot_planning.test.js
node --check pilot/ui.js
```

The explicit JavaScript filenames avoid shell-glob differences. Set `PYTHONUTF8=1` in the environment so child processes inherit UTF-8 behavior. These tests create their own isolated temporary databases.

For browser checks, install the pinned test package in this venv and its browser:

```sh
.venv/bin/python -m pip install playwright==1.65.2
.venv/bin/python -m playwright install chromium --only-shell
.venv/bin/python -B tests/pilot_browser.py
.venv/bin/python -B tests/pilot_ui_regressions.py
```

On Ubuntu/WSL where browser OS libraries are missing, use `.venv/bin/python -m playwright install --with-deps chromium --only-shell` with the necessary local package-install permissions. That dependency-install option can modify the local OS; it is not needed on every environment. Browser results are Chromium evidence, including simulated mobile viewports, not Safari or physical-device certification.

## Native PowerShell exploration

For the current full QA path, enter WSL2 and follow the POSIX instructions. If investigating native Windows behavior, use a **separate native Windows clone** and the following setup. These commands are not a claim of full native Windows support.

```powershell
py -3.12 -m venv .venv
$env:PYTHONUTF8 = "1"
$crmPython = Join-Path (Get-Location) ".venv\Scripts\python.exe"
& $crmPython --version
node --version
$crmSandbox = & $crmPython -c "import tempfile; print(tempfile.mkdtemp(prefix='fastcons-'))"
& $crmPython -B pilot/server.py --database (Join-Path $crmSandbox "crm.sqlite") --port 8090
```

Calling the interpreter directly avoids changing PowerShell execution policy to activate a venv. Stop the server before reusing that terminal. Targeted exploratory checks can use `& $crmPython -B tests/test_payment_flow.py -v`, the explicit Node commands above, or the relevant test file. Check `$LASTEXITCODE` after each native command; a failed command must not be treated as a completed gate. `$ErrorActionPreference` alone does not guarantee native-command failure propagation across all PowerShell versions.

The full `tests/test_pilot_server.py` suite includes the unresolved POSIX-permission assertion. Browser packages can be installed using `& $crmPython -m pip install playwright==1.65.2` and `& $crmPython -m playwright install chromium --only-shell`, but no native browser pass is claimed here. Keep native findings separate from WSL/Linux CI evidence.

## Repository hygiene and integration checks

`.gitattributes` defines LF for source text, binary preservation, and CRLF for native `.bat`/`.cmd` files. `.editorconfig` defines UTF-8 and editor conventions while preserving Markdown hard-break whitespace. Do not run repository-wide renormalization as an incidental feature change. Use a deliberate intermediate name for a required case-only rename and review imports/links on a case-sensitive filesystem.

The ignore rules cover `.venv`, dependency folders, SQLite files/sidecars, `.env` configuration, named local runtime data and OS metadata. Safe `.env.example` or `.env.*.example` files may be committed only with dummy values. Ignore rules are not a secret scanner and do not untrack an already tracked file. Inspect the staged diff before every push.

The full Ubuntu pilot QA workflow accepts PR bases `main`, `sprint/**`, `audit/**`, `perf/**`, `dev/production-foundation` and `integration/production-foundation-20261129`. PostgreSQL foundation QA also accepts the new integration base and remains limited to relevant source/test/workflow paths. The integration candidate receives both legacy pilot and PostgreSQL checks; subsequent PostgreSQL changes against it receive both too. This does not add native macOS/Windows jobs or turn a future `main` PR into production authorization.

Use [the PR template](../.github/pull_request_template.md), [test instructions](../tests/README.md) and the handoff fields below. Documentation-only changes use proportionate content/link/format validation; operational gates apply to the corresponding behavior changes.

## Claim work before overlapping edits

Open a short draft PR once there is a reviewable initial commit. Until then, record the task claim in the agreed issue or coordination record. Include owner, objective, base SHA, expected files, API/schema contracts, dependencies and acceptance evidence. A draft PR should identify what is incomplete rather than imply readiness.

Check active claims before editing shared areas. In the current pilot, `pilot/server.py`, `pilot/ui.js`, `pilot/ui.css`, schema definitions and `.github/workflows/pilot-qa.yml` are common collision points. The integration owner assigns one active editor for an overlapping change or sequences dependent PRs. Other contributors can prepare tests, isolated modules or documentation against the agreed contract.

Serialize API contract changes, shared schema/migration changes and edits to the same handler or shared UI section. Agree identifiers, scope, request/response shapes, errors, money representation, version checks and retry behavior before frontend/backend work diverges. When migrations are introduced, one owner allocates migration order and resolves competing schema changes; never renumber already applied migrations independently.

Keep PRs small enough to review as one business outcome. Avoid unrelated formatting, mass renames or broad refactors in a feature PR. Resolve conflicts by understanding both changes and rerunning affected tests. Do not force-push or replace another contributor's work. Merge dependency updates into the task branch when authorized by the workflow; record the resulting candidate SHA.

## Full-stack workstreams

These streams reuse the existing backlog; they are ownership lanes, not new ticket codes. One person may cover several lanes. Each task still has one accountable owner.

| Stream | Existing packages | Shared contract and evidence |
| --- | --- | --- |
| Product and domain contracts | WP01–WP02; PROD-03–04 | Transition tables, role/action matrix, revision policy, financial definitions and correction semantics precede dependent implementation. |
| Frontend and mobile workflows | WP03–WP04, WP06; PROD-02–03 | Bounded module reads, usable forms, stale-response protection and uncertain-write recovery consume agreed API contracts. AI outputs remain reviewed drafts. |
| Backend and transactional data | WP02, WP04–WP05; PROD-03–04, PROD-07 | Runtime migration, authorization, exact money, evidence/allocations, concurrency, idempotency and outbox preserve domain invariants. |
| Private documents | WP02, WP04, WP07; PROD-08 | Scope, metadata, quarantine, authorized retrieval and coordinated recovery agree with identity and storage owners. |
| Platform and observability | WP07; PROD-05–06, PROD-09 | Bounded pools/admission, deployment contracts, telemetry and recovery remain synthetic until operational scope is authorized. |
| QA and controlled rollout | WP05, WP07; PROD-10–11 | Independent parity, race, reconciliation, device, load and restore evidence gates enrollment. A green sandbox suite alone does not permit launch. |
| Growth and planning | WP03–WP05, WP07; PROD-12 | New planning/reporting capabilities and infrastructure changes follow measured demand and the established operating envelope. |

Backend and frontend can progress in parallel after their contracts stabilize. Platform and QA can prepare isolated infrastructure and acceptance harnesses concurrently. Financial writers, schema changes and authorization policy require coordinated integration; parallel ownership must not create competing sources of truth.

## Evidence and handoff

Report the actual OS, runtime, browser and commands used. A successful Linux CI run does not establish native Windows/macOS support; a mobile viewport does not establish physical iPhone/Safari support. Classify each relevant environment as verified, not run or blocked. Explain platform-specific failures without weakening invariant tests or turning skipped checks into passes.

Keep local test results tied to the tested commit and any uncommitted changes. Record CI links and the candidate SHA. When a dependency changes, rerun the tests whose behavior it can affect. Preserve synthetic fixtures and reproduction commands so another OS can investigate the same problem with its own database.

Use this template in a task issue, draft PR or handoff:

```text
Task and accountable owner:
Objective and explicit exclusions:
Task branch / PR:
Shared base branch and exact base SHA:
Current head SHA / uncommitted changes:
Touched files and shared-file claim:
API, schema, workflow or permission contract changes:
Dependencies and required integration order:
OS/version, architecture and runtime versions:
Browser/device or viewport, when relevant:
Synthetic fixture/setup and commands run:
Results, CI links and exact tested SHA:
Not run, blocked or platform-specific findings:
Known limitations and next action:
Next owner and transfer acknowledgment:
```

Before handoff, ensure the remote branch contains the intended commits and that the receiver can reproduce the setup without copying your environment or database. The integration owner assembles the candidate and checks the applicable end-to-end evidence. Future developers should be able to identify what changed, why it is safe and what remains unverified from the PR alone.
