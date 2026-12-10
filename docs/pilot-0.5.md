# Pilot 0.5 · Private project files and photos

Open **Hồ sơ kỹ thuật** in the PostgreSQL browser pilot. A project member can attach one synthetic file when submitting a dossier or submitting a new revision after a return. A dossier's history keeps each attachment with the revision that supplied it. The author and eligible project managers can retrieve a file while they have current access to the dossier.

## Walkthrough

1. Sign in as `site-a` in synthetic Project A and submit a dossier with **Tệp đính kèm (không bắt buộc)**. Choose a UTF-8 `.txt` or `.png` file up to 16 KiB. Keep the evidence description and the source file for comparison.
2. Sign in as `manager-a`, open the dossier from **Việc của tôi**, select **Tải xuống** on the revision and compare the download with the source. Return the dossier using **Trả bổ sung**.
3. Sign back in as `site-a` and use **Trình lại** to submit updated evidence with a different synthetic file. Sign in as `manager-a`, approve the new revision using **Duyệt hồ sơ**, and open **Tất cả hồ sơ** to compare the attachments and decisions for both revisions.
4. Sign in as `site-b` and try the Project A dossier and attachment links. The automated tests also revoke an existing member's access and repeat the download with the same session.

## Stop, upgrade and restart a synthetic preview

Use PostgreSQL 17 and Python 3.12 or later. Follow the [database and login setup](postgres-setup.md) for a disposable database, a non-superuser migration owner and a separate restricted runtime login. Run the commands from the repository root on the Pilot 0.5 revision.

For a populated Pilot 0.4 schema, stop all preview processes using the schema and keep its name. Install the dependencies from `foundation/browser-requirements.txt`. Set `CRM_MIGRATION_DSN` to the existing schema owner's DSN and `CRM_RUNTIME_ROLE` to the restricted login. Apply the migration and refresh runtime grants together.

```sh
.venv/bin/python -m foundation.runtime_roles --schema crm_sandbox_my_preview
```

Migration `007_project_files.sql` adds optional file metadata to dossier revisions. The command verifies the earlier migration checksums and applies the new migration and grants in one transaction. Earlier dossiers, revisions and command receipts remain accessible after upgrade. The runtime checks the grant set for its version. Use the same Pilot 0.5 code in every restarted process. To return to Pilot 0.4, keep the preview stopped and use an isolated pre-upgrade snapshot with its matching code and grants.

For a fresh preview, use `.venv/bin/python -m foundation.seed_browser --schema crm_sandbox_my_preview` with the migration owner and runtime role instead. Seeding applies migrations 001–007, configures runtime grants and prints one-time synthetic credentials.

Create a dedicated private object directory for the schema. Use an absolute path outside the checkout on a POSIX filesystem, owned by the account running the preview, with mode `0700`. Use the same object root in every preview process for that schema. Keep separate roots for different schemas. After the migration and grant refresh, set the private root and start the loopback preview with the restricted runtime DSN and cursor key from the database setup.

```sh
export CRM_SANDBOX_OBJECT_ROOT='<absolute path to the private directory>'
unset CRM_MIGRATION_DSN CRM_RUNTIME_ROLE
.venv/bin/python -m foundation.run_browser --schema crm_sandbox_my_preview --port 8765
```

Open `http://127.0.0.1:8765/` and sign in with the synthetic credentials.

## File limits and storage

Each submission may include one nonempty file up to 16 KiB. PNG uploads must be non-interlaced and at most 512×512. PostgreSQL stores the filename, media type, size, SHA-256 digest and file ID on the exact revision. The private directory stores the original bytes as UUID-named objects with mode `0600`: each project may hold up to 256 attachments, and the shared directory keeps a higher backstop so one full project cannot deny another project's uploads.

The file list and download endpoint check current session, workspace, project, dossier and revision access on each request. Downloads use attachment disposition and disable caching. A retry of the same accepted submission returns its receipt after rechecking access. A store failure before commit rolls back the submission. An interrupted commit can leave an unlinked object. With the preview stopped, compare the file IDs, sizes and digests in `technical_revisions` with the objects before quarantining unlinked files. A missing or changed linked object blocks its download.

Capture the database and object directory from the same stopped preview for a consistent synthetic snapshot. Restore into a separate database and object directory, verify linked bytes and reconcile access before starting the restored preview. Production storage requires its own controls for malware scanning, version retention, off-host backups and recovery.

## Verification and score

Use the disposable PostgreSQL fixture and the pinned Chromium setup in the [test guide](../tests/README.md#postgresql-và-tài-khoản-runtime-riêng). Run the attachment, populated upgrade and two-process loopback tests from the repository root.

```sh
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_project_files.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_runtime_roles.py -v
.venv/bin/python -B -m unittest discover -s tests -p test_postgres_processes.py -v
```

The [isolated recovery workflow](../.github/workflows/postgres-recovery.yml) and its [`test_postgres_recovery.py`](../tests/test_postgres_recovery.py) restore the attachment alongside its revision and verify access before serving it. The draft PR records the exact base, head and tested merge with the PostgreSQL foundation, clean-cluster recovery and pilot API-only smoke results.

Passing the combined gate gives synthetic PostgreSQL evidence for rows 1–5 of the [30-workflow register](feature-audit-and-delivery-plan-2026-11-30.md), or **5/30 (16.7%)**. Production business acceptance is **0/30**. The browser checks use Chromium desktop and mobile viewport sizes. Field acceptance requires a physical device and business-owner sign-off.
