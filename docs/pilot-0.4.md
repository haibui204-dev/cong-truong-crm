# Pilot 0.4 · Technical dossier review

Open **Hồ sơ kỹ thuật** in the selected project of the PostgreSQL browser pilot. In the synthetic Project A, sign in as `site-a` and submit a drawing with a title, deadline, scope, a `MAU-` reference and a description of the evidence. The form also supports field inspection, acceptance and handover dossiers under the same review policy.

Sign in as `manager-a`, open the submitted dossier from **Việc của tôi**, and choose **Trả bổ sung** with a reason. Sign back in as `site-a`, open the returned item from the same queue, and choose **Trình lại** with an updated reference, scope and evidence. Sign in again as `manager-a`, choose **Duyệt hồ sơ** with a reason, then find the approved dossier in **Tất cả hồ sơ** and compare both revisions and their decisions in the history. Try the same project link while signed in as `site-b` to verify project isolation.

## Review policy 1

Current project membership determines access. Project members read their own dossiers and project managers can read all dossiers in their project. The dossier work queue shows returned items to their authors and submitted items to managers eligible to decide them. The title, category and due date are set at initial submission.

| Action | State before | Authorized actor | Required information | State after and history |
| --- | --- | --- | --- | --- |
| Submit | New | Project member | Title, category, due date, reference, scope and evidence description | Submitted, with revision 1 and a submission event |
| Return | Submitted | A project manager who did not author the dossier | Current version and a reason | Returned, with the decision saved against the submitted revision |
| Resubmit | Returned | Author with current project membership | Current version, reference, scope and evidence description | Submitted, with a new revision and a resubmission event |
| Approve | Submitted | A project manager who did not author the dossier | Current version and a reason | Approved, with the decision saved against the submitted revision |

The immutable history records the actor, timestamp, revision, version, policy and decision reason when applicable. Earlier revisions and decisions remain available through authorized continuation. A stale version produces a conflict and prompts the browser to load current state before preparing another submission. A retry of the same intent uses the original operation key and rechecks current access before returning its saved result. The browser keeps a pending intent in the open page until confirmation, sign-out or navigation.

## Local setup and upgrade

Use PostgreSQL 17 and Python 3.12 or later. Follow the [database, login and environment setup](postgres-setup.md) to provision a disposable database, install dependencies and set `CRM_MIGRATION_DSN`, `CRM_RUNTIME_DSN`, `CRM_RUNTIME_ROLE` and `CRM_SANDBOX_CURSOR_KEY`. Run the following commands from the repository root on the Pilot 0.4 revision.

For a new schema, run `.venv/bin/python -m foundation.seed_browser --schema crm_sandbox_my_preview`. On this branch, seeding applies migrations 001–007 (including the later task, receipt and project-file tables) and configures runtime grants in one transaction. Keep the printed synthetic credentials for the walkthrough.

For an existing Pilot 0.3 schema, stop every preview process and use its schema name in the following command. Connect with the existing non-superuser schema owner through `CRM_MIGRATION_DSN` and set `CRM_RUNTIME_ROLE` to the separate restricted login for that schema.

```sh
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_my_preview
```

The command checks existing migration checksums, applies `006_technical_dossiers.sql` and refreshes the grants atomically. Migration 006 adds dossier, revision, event and command receipt storage. Once seeding or upgrade succeeds, clear the owner settings and start Pilot 0.4 with the same schema name, restricted runtime DSN and preview cursor key.

```sh
unset CRM_MIGRATION_DSN CRM_RUNTIME_ROLE
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_my_preview --port 8765
```

Open `http://127.0.0.1:8765/` and sign in with the synthetic credentials. Use the matching Pilot 0.4 build for every preview process. Each process validates the schema inventory and grants when opening a connection.

Evidence in this pilot is a synthetic reference and a short text description. Private file access and linked object recovery are tracked under row 5 of the workflow register. Technical decisions are internal review records with no financial effects.

## Verification and score

The [test guide](../tests/README.md) records the PostgreSQL, HTTP and browser commands. The candidate gate requires the PostgreSQL foundation and clean-cluster recovery workflows to pass on the same tested merge; the foundation workflow also runs the pilot API-only smoke. The dossier checks cover return, resubmission and approval, versioned history, current access, conflicting writes and safe replay. The recovery rehearsal includes populated dossier revisions, decisions and command receipts. Browser checks use Chromium at desktop and mobile viewport sizes.

Against the [30-workflow register](feature-audit-and-delivery-plan-2026-11-30.md), passing this gate establishes synthetic PostgreSQL evidence for task assignment (1), the project-scoped material work queue (2), material request approval (3) and technical dossier review (4), or **4/30 (13.3%)**. The register records **0/30** with production business acceptance. Business-owner sign-off and physical-device field testing remain separate gates.
