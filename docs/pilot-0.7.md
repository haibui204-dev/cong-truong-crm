# Pilot 0.7 · Construction scheduling

Open **Tiến độ thi công** from the selected project in the PostgreSQL browser pilot. Project managers publish the baseline and revise dates. Project members can view the Gantt chart and reopen earlier versions while they have project access.

## Walkthrough

1. Sign in as `manager-a` and select **Công trường A · Mẫu**. Publish the sample BoQ if the project has none. [Sample BoQ and import steps](pilot-0.6.md#walkthrough)
2. Open **Tiến độ thi công**. In **Lập kế hoạch gốc**, fill the first row and choose **Thêm công việc hoặc mốc** to add the other two. Enter predecessor row numbers in **Dòng phụ thuộc trước**. Use the current BoQ code and name to select the optional link.

   | Row | Name | Type | BoQ line | Predecessor | Start | Finish |
   | --- | --- | --- | --- | --- | --- | --- |
   | 1 | Lắp ván khuôn | Công việc | `VAN-KHUON` | | 2026-12-01 | 2026-12-03 |
   | 2 | Đổ bê tông | Công việc | `BE-TONG` | 1 | 2026-12-03 | 2026-12-05 |
   | 3 | Mốc hoàn tất đổ | Mốc | | 2 | 2026-12-05 | 2026-12-05 |

3. Choose **Lưu tiến độ**. Version 1 is the baseline. The Gantt chart uses a shared date range for the selected version and the baseline. Look for the diamond marking the milestone and the predecessor names listed below each dependent item. The baseline and selected dates match.
4. In **Điều chỉnh ngày tiến độ**, move row 2 to 2026-12-04 through 2026-12-06 and row 3 to 2026-12-06. Save and confirm version 2. The chart shows the revised bars beside the baseline, with a one-day start and finish shift on rows 2 and 3.
5. Enter `1` in **Phiên bản cần xem** and choose **Xem phiên bản** to confirm the original dates and dependencies. Use **Tải bản mới nhất** to return to version 2. Sign in as `site-a` to read both versions. Sign in as `site-b` to verify Project A stays inaccessible.

## Schedule contract

- A baseline contains up to 100 rows. Each is a task or milestone with a title of 1–150 characters and calendar start and finish dates. A milestone uses the same start and finish day. Each row can name up to 10 predecessors. Finish-to-start allows the next task to start on its predecessor's finish day. The graph rejects cycles, duplicate edges and self-dependencies.
- The baseline records the specific published BoQ version used for planning. A linked schedule row stores the stable BoQ item ID from that version. The browser offers priced rows from the current BoQ. The API accepts items, including groups, from any published version of the same project. Later BoQ imports leave the pinned version and links intact. Each schedule revision supplies dates for all original rows. It preserves the row identities, titles, milestones and dependencies. Date shifts are signed calendar days relative to version 1.
- The API is scoped to `/api/workspaces/{workspace}/projects/{project}/schedule`. Project members use `GET` on the collection for the latest revision or `GET /{revision}` for a historical revision. Each response includes the current and selected versions, the pinned BoQ version and the bounded set of schedule rows with original and selected dates. The optional `X-CRM-Account` header binds a request to the browser's expected account.
- Managers use `POST` on the collection. A baseline command sends a UUID `key`, `base_revision: 0`, `boq_version` and `items`. Each item sends a UUID `id`, `title`, `kind`, a nullable `boq_item_id`, `predecessor_ids`, `start_on` and `finish_on`. Later commands send `key`, `base_revision` and the `id`, `start_on` and `finish_on` for each item. Dates use `YYYY-MM-DD`. The body limit is 256 KiB.
- A successful save returns the committed revision, pinned BoQ version, actor and time. A stale base revision or a key reused with different inputs returns 409. Reload the latest version and review the dates before saving again. After an interrupted response, use **Thử lại lần gửi** to reuse the original command key. A manager can retrieve the original receipt with `GET /commands/{key}`. Both paths recheck current access.

## Upgrade a populated synthetic preview

Stop the Pilot 0.6 preview and retain its private object directory. Use the existing non-superuser owner as `CRM_MIGRATION_DSN` and the existing separate runtime login as `CRM_RUNTIME_ROLE`. Apply the migration and update grants from the Pilot 0.7 checkout. [Role setup and migration prerequisites](postgres-runtime-roles.md#fresh-local-setup)

```sh
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_my_preview
```

Migration `008_construction_schedule.sql` adds the schedule baseline, revision history, dependencies and command records. Restart the preview with the Pilot 0.7 code, restricted runtime login and existing private object directory. For a fresh schema, `foundation.seed_browser` applies migrations through 008 and prints the synthetic logins. To return to Pilot 0.6, restore a matching isolated pre-upgrade database and object snapshot with the earlier code and grants.

## Verification

Run the schedule API and browser test modules using a disposable PostgreSQL 17 database, restricted runtime fixtures and Playwright Chromium. Repeat the clean-cluster rehearsal for restored schedule revisions, BoQ links and access. [Test setup and commands](../tests/README.md) · [Recovery procedure](postgres-recovery-rehearsal.md)

The exact-head verification and coverage score belong to the engineering handoff and the draft PR. [Pilot 0.7 handoff](handoff-pilot-0.7.md)
