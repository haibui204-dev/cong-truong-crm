# Pilot 0.8 · Daily field diary

Open **Nhật ký hiện trường** from the selected project in the PostgreSQL browser pilot. A project member records one work day per Vietnam business date against a scheduled, BoQ-linked work item. A project manager who is not the author reviews, approves, and reopens the approved day. Every save and decision is an immutable revision; reopening keeps the earlier content and its decision.

## Walkthrough

1. Sign in as `manager-a`, select **Công trường A · Mẫu**, publish a BoQ and a schedule with a task linked to a BoQ line. [Sample BoQ](pilot-0.6.md#walkthrough) · [Schedule](pilot-0.7.md#walkthrough)
2. Sign in as `site-a` and open **Nhật ký hiện trường**. Choose **Ghi ngày mới**, pick the scheduled task, enter the crew and the work done, choose the weather, and add labor and materials. The **Ngày làm việc** uses the Vietnam calendar date and must fall inside the pinned task window.
3. Choose **Lưu bản nháp**, confirm **Nháp**, then choose **Trình duyệt**. The editor locks while the day is **Đã trình**.
4. Sign in as `manager-a`, open the same day, enter a review note, and choose **Duyệt ngày**. The day becomes **Đã duyệt**. Enter a reason and choose **Mở lại để bổ sung** to reopen it.
5. Sign in as `site-a` again, edit the reopened day, save, and submit. The day becomes revision 2. Use **Xem bản sửa** with `1` to read the original content, original pins, and the decision that bound to revision 1.

## Diary contract

- One project day per `diary_date` in `Asia/Ho_Chi_Minh`. The day is pinned to one task from a specific published schedule revision and to that task's BoQ item and BoQ version. Later schedule or BoQ revisions do not change existing days; corrections reuse the original pins. The diary date must stay inside the pinned task window.
- A day holds a crew name, the work done, weather (`sunny`, `cloudy`, `rain`, `storm`), an optional temperature between −10 and 60 °C, an optional conditions note, up to 10 labor rows (unique trade, 1–500 workers, 0.5–24 hours with at most two decimals) and up to 20 material rows (unique name/unit, positive quantity up to three decimal places). Group BoQ rows, milestones and unlinked schedule rows are rejected.
- Lifecycle: `draft → submitted → approved → reopened`. Only the day's author saves and submits. Only a manager who is not the author approves or reopens. A submitted or approved day rejects content saves. An approved day must be reopened before correction. Every save creates a new immutable revision; approve and reopen decisions bind to the revision they were made on.
- The API is scoped to `/api/workspaces/{workspace}/projects/{project}/diary`. Members list up to 100 days per page (default 50) and read a day with `GET /{YYYY-MM-DD}`, optionally `?revision=N`. Managers use `POST` on the collection with `action: save|submit|approve|reopen`. Save sends `key`, `diary_date`, `base_revision` (0 for the first draft), `schedule_item_id`, `crew`, `work_done`, `weather`, `temperature_c`, `conditions_note`, `labor` and `materials`. Submit, approve and reopen send `key`, `diary_date` and `revision`; approve may send `note`, reopen requires `reason`. A manager can read the original receipt with `GET /commands/{key}`.
- A stale base revision, a revision that no longer matches the reviewed content, or a reused key with different input returns 409. After an interrupted response, use **Thử lại lần gửi** to reuse the original command key. All reads recheck current membership, account state and project scope.
- PostgreSQL seals the history: revisions, labor, materials and events reject updates and deletes; a deferred check rejects an incomplete revision, changed pins or a day that does not match its event history.

## Upgrade a populated synthetic preview

Stop the Pilot 0.7 preview and retain its private object directory. Apply migration `009_daily_field_diary.sql` with the existing non-superuser owner, then refresh grants with the existing runtime role. [Role setup and migration prerequisites](postgres-runtime-roles.md#fresh-local-setup)

```sh
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_my_preview
```

For a fresh schema, `foundation.seed_browser` applies migrations through 009 and prints the synthetic logins. Keep the Pilot 0.6+ BoQ and Pilot 0.7 schedule data; diary days use their existing IDs without rewriting them. To return to Pilot 0.7, restore a matching isolated pre-upgrade database snapshot with the earlier code and grants.

## Verification

Run the diary API and browser test modules with a disposable PostgreSQL 17 database, restricted runtime fixtures and Playwright Chromium. [Test setup and commands](../tests/README.md)

The exact-head verification and coverage score belong to the engineering handoff and the draft PR. Mobile layouts were exercised at 390×844 in Chromium; this is not a physical-device test or business-owner acceptance.
