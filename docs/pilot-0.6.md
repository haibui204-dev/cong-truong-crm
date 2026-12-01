# Pilot 0.6 · Work breakdown and bill of quantities

Open **Cơ cấu công việc & BoQ** from the selected project in the PostgreSQL browser pilot. Project managers can validate and import a complete bill of quantities (BoQ) as a new project baseline. Project members can open the current baseline and revisit earlier versions.

## Walkthrough

1. Sign in as `manager-a`, select synthetic Project A and open **Cơ cấu công việc & BoQ**. Paste the example below into **Nhập phiên bản mới**.
2. Set the quantity on the final row to `25.5001` and choose **Kiểm tra dữ liệu**. The error should identify data row 3. The preview leaves the project's version history unchanged.
3. Restore `25.5` and choose **Kiểm tra dữ liệu** again. Confirm three rows and **103,185,026 VND**, then choose **Nhập phiên bản**. Open version 1 and compare its row count and total with the preview. The second priced row contributes **3,060,026 VND** after rounding.
4. Change the second quantity to `26`, preview and import again. Open version 2, then reopen version 1 and confirm it still shows `25.5` and the original total. Sign in as `site-a` to read both versions. Sign in as `site-b` to confirm Project A remains inaccessible.

```csv
code,parent_code,name,unit,quantity,rate_vnd
KET-CAU,,Kết cấu,,,
BE-TONG,KET-CAU,Bê tông,m3,100.125,1000000
VAN-KHUON,KET-CAU,Ván khuôn,m2,25.5,120001
```

## Import contract

- Paste up to 200 rows using the six columns above. The HTTP request is limited to 256 KiB. A code uses 1–32 uppercase ASCII letters, digits, dots, underscores or hyphens and starts with a letter or digit. Each code is unique in the import. Names contain 1–150 characters after trimming.
- Leave `parent_code` empty for root rows. A parent must be a group in the same import. Hierarchies allow up to 16 levels including the root. For a group, leave `unit`, `quantity` and `rate_vnd` empty. Include at least one priced row. Supported units are `m`, `m2`, `m3`, `kg`, `t`, `cai`, `bo`, `cong` and `ls`.
- Use a positive quantity with at most nine whole digits and three fractional digits. Use a decimal point and omit thousands separators. Enter rates as whole, nonnegative VND with at most 15 digits. Each quantity times rate is rounded half-up to whole VND. The baseline total sums the rounded amounts for every priced row. The API returns exact decimal strings.
- Import publishes a complete new project baseline. Earlier versions retain their rows, parent relationships and rates. A code keeps its item identifier, unit and group or priced-item classification across versions of the same project. The first import expects version `0`. When another manager publishes first, reload and compare the current baseline before previewing again.
- Submitting the same import with the same command key returns the original receipt after a current manager access check. The browser preserves the command key for retry after an interrupted response. The committed baseline records the actor, time, input fingerprint, command key, preceding version, row count and exact total. Each stored row retains its ordinal in the source data. The browser parses the pasted CSV into structured rows.

The API is scoped to `/api/workspaces/{workspace}/projects/{project}/boq`. A project member can list version summaries and open paginated rows of a selected version. Pages default to 50 and allow up to 100 rows. A project manager uses `POST /preview` with `base_version` and `rows` to check the current version, row errors and exact total. The preview makes no writes. A `POST` on the collection adds the command `key` and validates again before committing. A manager can look up their original receipt with `GET /imports/{key}`.

## Stop, upgrade and restart a synthetic preview

Use PostgreSQL 17, Python 3.12 or later and the [disposable database setup](postgres-runtime-roles.md#fresh-local-setup). Stop preview processes that use the populated Pilot 0.5 schema and retain the private object directory. From the repository root on the Pilot 0.6 revision, set `CRM_MIGRATION_DSN` to the existing non-superuser schema owner's DSN and `CRM_RUNTIME_ROLE` to the existing restricted login.

```sh
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_my_preview
```

Migration `007_work_breakdown_boq.sql` adds the BoQ tables and runtime grants. The upgrade preserves earlier material requests, dossiers, attachments and command receipts. Keep the configured private object directory and restart every preview process with the Pilot 0.6 code and the [restricted runtime configuration](pilot-0.5.md#stop-upgrade-and-restart-a-synthetic-preview). For a fresh schema, `foundation.seed_browser` applies migrations 001–007 and prints synthetic login credentials. To return to Pilot 0.5, stop the preview and restore an isolated pre-upgrade snapshot with its matching code and grants.

## Verification and score

Use the [test guide](../tests/README.md#postgresql-và-tài-khoản-runtime-riêng) to set up the disposable PostgreSQL fixture and Chromium. The BoQ suite covers the no-write preview, row errors, exact totals, current access, competing imports and replay, and the populated 006-to-007 upgrade. Desktop and mobile viewport tests follow preview, import, retry and history in the browser. The [isolated recovery rehearsal](postgres-recovery-rehearsal.md) exercises restored version history and receipt behavior alongside the prior workflows.

```sh
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_boq.py -v
```

The draft PR records the exact base, head and tested merge with legacy pilot QA, PostgreSQL foundation and clean-cluster recovery results. Passing the combined gate gives synthetic PostgreSQL evidence for rows 1–6 of the [30-workflow register](feature-audit-and-delivery-plan-2026-11-30.md), or **6/30 (20%)**. Production business acceptance is **0/30**. Field acceptance requires a physical-device pass and business-owner sign-off.
