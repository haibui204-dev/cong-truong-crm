# PostgreSQL logical recovery rehearsal · synthetic only

This isolated recovery gate uses synthetic fixtures in disposable PostgreSQL clusters. It covers the [restricted PostgreSQL pilot](postgres-runtime-roles.md), [private attachments](pilot-0.5.md), [work breakdown and BoQ](pilot-0.6.md), and [construction scheduling](pilot-0.7.md).

The [recovery workflow](../.github/workflows/postgres-recovery.yml) initializes two PostgreSQL 17 service containers and verifies they are distinct clusters before making fixtures. The source gets a synthetic material proposal with a return, revised exact-VND estimate and approval, a technical dossier with a text attachment and a PNG on successive revisions, two BoQ baselines with a revised quantity, and a construction schedule with baseline and revised dates. With fixture writes paused, the test dumps one schema and copies its private object directory to a separate snapshot. Temporary snapshots are private and removed automatically. The test creates further dossier, BoQ and schedule records after the snapshot and verifies their absence from the recovery point.

The destination uses a newly initialized database and a separate private object root. A new local migration owner and restricted app login are provisioned independently. The restore uses one PostgreSQL transaction and assigns database objects to the new owner. The test copies the object snapshot into the destination root, checks the file inventory, permissions and SHA-256 digests, rebuilds runtime grants, invalidates restored sessions and reapplies known post-backup access changes before serving requests. Recovery depends on an authoritative record of access changes independent of the backup.

## Acceptance evidence

- Exact migration records, checksums and domain state, including both VND revisions, dossier attachment metadata, audit actors and timestamps, original command fingerprints and receipts.
- Restricted runtime identity and ownership of the restored membership helper. Direct runtime history modification remains denied.
- Replay of all four original command keys returns exactly the original receipts, with no extra revision, event, request or command.
- Old cookies fail and the disabled account cannot sign in. A manager who can still sign in loses access to the restored dossier and linked files after a reconciled membership revocation.
- A fresh authorized session downloads the original text and PNG from separate dossier revisions through the WSGI application. Each payload matches the source bytes. Requests for a missing object or an object with same-length corruption return a generic 503 with no file bytes.
- Authorized readers reopen the two restored BoQ baselines, including their original hierarchy, item IDs, quantities, rates and exact VND totals. The import manager replays each key and retrieves the original receipt. Revoked and cross-project access is denied. The third baseline and its receipt are absent.
- Authorized readers can compare both restored schedule versions with the original dates, dependencies, and pinned BoQ item. The remaining schedule manager replays the original command keys and retrieves the same receipts. Revoked and cross-project access is denied. The third schedule revision and its receipt are absent.
- The dossier and attachment created after the snapshot are absent. The recorded dump and restore durations describe the synthetic database fixture.

The rehearsal covers a quiesced logical snapshot of PostgreSQL and local private files. Production recovery requires separate evidence for point-in-time recovery, retained object versions and keys, access and ledger reconciliation, failover, and recovery time and data-loss objectives. See the [production capacity plan](production-capacity-plan.md#7-recovery-change-safety-and-operational-ownership) for those gates.

References: [PostgreSQL 17 pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html) · [PostgreSQL 17 pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html).
