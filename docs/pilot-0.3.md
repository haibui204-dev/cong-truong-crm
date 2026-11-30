# Pilot 0.3 · Project task assignment

Open **Công việc dự án** from the selected project in the PostgreSQL browser pilot. A manager assigns a task with an assignee, due date, scope and acceptance criteria. The assignee updates its status. The manager can reopen completed work. Each event records the actor, timestamp, previous and new status, and version. Task lists, eligible assignees and event histories have bounded continuation. Members can read tasks in their project. Updates require current manager or assignee authority.

Use the existing [synthetic setup and owner-run upgrade](postgres-runtime-roles.md). Migration 004 adds tasks and immutable events. Stop the previous loopback processes before applying the migration and grants, then start the matching build. The previous runtime validates an exact schema inventory. A mixed-version rollout needs a separate compatibility design.

Against the [30-workflow register](feature-audit-and-delivery-plan-2026-11-30.md), the PostgreSQL browser scenarios for task assignment (1), the material work queue (2) and material purchase approval (3) represent 3/30, or 10.0%, when the suites pass on this candidate. The purchase queue covers material requests only. Production business acceptance and physical-device validation are tracked separately.

The browser suite covers assignment, completion, reopening and audit at desktop and mobile viewport sizes. The HTTP suite checks current membership, scope, replay and competing writes. The clean-cluster rehearsal restores a populated task, its status history and retry receipts alongside the purchase workflow.
