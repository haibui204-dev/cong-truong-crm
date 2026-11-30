# PostgreSQL logical recovery rehearsal · synthetic only

This adds an isolated recovery gate to the [restricted PostgreSQL pilot](postgres-runtime-roles.md) and the [production capacity plan](production-capacity-plan.md). It does not change the running application, accept data imports, or provide a production restore command.

The [recovery workflow](../.github/workflows/postgres-recovery.yml) initializes two PostgreSQL 17 service containers and verifies they are distinct clusters before making fixtures. The source gets a synthetic material proposal with a return, revised exact-VND estimate and approval. One schema is backed up to a private, automatically removed local file. No archives, credentials, rows or tokens are uploaded as CI artifacts. The test then commits a change after the backup, and proves that change is not in the restored snapshot.

The destination starts with no copy of the schema. A new local migration owner and restricted app login are provisioned independently; the archive doesn't supply roles or runtime ACLs. The restore uses one PostgreSQL transaction, restores objects under the new owner and keeps the destination isolated. Before any application request goes to it, the test rebuilds the intended permissions, invalidates restored sessions and reapplies a known post-backup access revocation. In a real incident, reconcile revocations against an authoritative record independent of the backup. Do not simply accept the restored access state.

## Acceptance evidence

- Exact migration records/checksums and domain state, including both VND revisions, audit actors and timestamps, original command fingerprints and receipts.
- Restricted runtime identity and ownership of the restored membership helper. Direct runtime history modification remains denied.
- Replay of all four original command keys returns exactly the original receipts, with no extra revision, event, request or command.
- Old cookies fail, the reconciled disabled account cannot log in, and a fresh authorized request can read the recovered dossier through the WSGI app entry point.
- A write made after the archive point is absent. Archive dump/restore durations describe only the tiny synthetic fixture.

This is logical restore, not physical backup, WAL replay, PITR, failover, production RPO/RTO, attachment recovery or financial-ledger reconciliation. There is no new deployment. Keep jobs or external side effects disabled on real restores until access, job deduplication, exact balances and private object contents have been reconciled against authoritative records. An operator must separately qualify those gates.

References: [PostgreSQL 17 pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html) · [PostgreSQL 17 pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html).
