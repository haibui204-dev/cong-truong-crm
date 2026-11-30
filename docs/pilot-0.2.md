# Pilot 0.2 · PostgreSQL contractor workflow coverage

This candidate runs on loopback with synthetic accounts, data and PostgreSQL 17. Use the [restricted-runtime setup](postgres-runtime-roles.md) to provision the schema and the [browser guide](material-browser-pilot.md) for the purchase flow. Start each application process with its own port and the same schema, runtime identity and cursor key. The launcher accepts `--pool-size 1` through `4`, default 2. Count connections across every active process, including rolling replacements, alongside workers and the operational reserve.

## Score and scope

Use the [30-workflow register](feature-audit-and-delivery-plan-2026-11-30.md). Two passing PostgreSQL browser scenarios qualify for 2/30 (6.7%) under the register's acceptance examples. Business acceptance requires separate owner sign-off and the applicable physical-device gate. SQLite journeys, partial work and infrastructure receive no additional PostgreSQL feature credit.

| Row | Role and outcome | Coverage boundary |
|---|---|---|
| 2 · Personal work queue | In the selected project, choose **Việc của tôi**. An author opens a returned purchase request, resubmits and sees it leave their queue. A manager's actionable set is submitted requests from other authors. | Material requests only. Other document families, due-date aggregation and a cross-project inbox remain future work. |
| 3 · Material request approval | An author submits, a manager returns, the author revises and a manager approves. Current access and retry receipts apply across listeners. | Internal approval only. Purchase orders, receipt of materials and financial recognition have separate workflows. |

## Operating evidence

The launcher limits pool checkout to 500 ms and four waiting requests per process. Each new physical connection validates the restricted role. Requests still recheck session and project access. PostgreSQL applies a 2 s lock timeout, 5 s statement timeout and 6 s transaction timeout. Configure the service-level end-to-end deadline separately before hosted use.

The process test runs two independent launchers with one pooled connection each. Four synthetic readers execute 64 HTTP requests, with latency and throughput written to CI. Holding a project membership lock occupies one process's connection. A second request receives 503 while the other process still serves the shared session. Terminating the blocked process and retrying the same intent on the surviving process must leave exactly one request, event and receipt.

The history fixture traverses 22 immutable events, returns to the original revision, then revokes access and checks that continuation is denied. Mobile viewport evidence is from Chromium. Physical-device usability, a sustained multi-project workload, coordinated file recovery and production acceptance require separate evidence.
