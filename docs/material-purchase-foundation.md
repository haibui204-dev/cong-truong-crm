# WP01/WP02 · PROD-03/04: Đề xuất mua vật tư

**Status:** synthetic PostgreSQL domain and migration milestone, not the complete online vertical slice. This is additive to the SQLite pilot. It neither replaces the pilot nor changes the hosted trial. Starting branch: `dev/production-foundation`, base `ebcf6bccd3a661be86d52551b57669fd096428d9`. See the [engineering directive](engineering-directive.md), [product scope](product-scope.md) and [capacity plan](production-capacity-plan.md).

## Scope and roles

This slice requests **supplier purchase**, not a warehouse issue or stock reservation. For example, a site needs 100 units and the warehouse verifies 60 available. A separate process may request release of 60 from stock; a buyer may submit a request for the remaining 40 if that balance is confirmed. This service does not calculate that balance or issue, reserve, or purchase stock. Approval is internal only: it creates no order, supplier debt, journal entry, or payment. The project process owner must confirm warehouse and purchasing responsibilities before staffed UAT.

A project is explicitly owned by one workspace; membership is keyed by workspace, project, and account. An active project member may submit and read their own records; a current project manager may also read submitted/returned/approved records in that project. No cross-project or cross-workspace visibility. A manager cannot decide on a request they authored. The service receives a trusted account identity from its caller; an HTTP adapter must derive identity from the session, never accept it as author or actor in a request body.

| Command | Required actor | Before → after | Immutable revision |
|---|---|---|---|
| Submit | Project member or manager | New → submitted | New revision 1 |
| Return | Manager other than author | Submitted → returned | Preserve current revision; reason required |
| Resubmit | Author with current membership | Returned → submitted | Append next revision; preserve old content and decision |
| Approve | Manager other than author | Submitted → approved | Preserve current revision; reason required |

Approved is terminal here. No saved durable drafts, rejection, cancellation, delegation, history endpoint, or import from SQLite in this milestone. Retain the pilot until parity decisions are approved. For a future browser flow, keep drafts local until submit and require review of any parity differences before rollout.

## Transaction contract

- The service uses an idle explicit autocommit connection, starts its own transaction and uses Read Committed for writes. Current membership is share-locked; existing commands also lock the scoped aggregate. Concurrent role changes and decisions have a database order. Versions bind commands to the state the caller saw; a different command against a stale version returns conflict.
- The caller supplies a UUID idempotency key for each user intent. Its identity scope is workspace/project/account. A duplicate with the same canonical input returns its original receipt only after current authorization; a changed input under the same key returns conflict when the target is authorized. Create, revision, decision event and successful key commit together. A failed command leaves no successful key. No keys are expired or recycled by this milestone.
- Money is a positive exact integer in VND, capped at the largest integer exactly representable by JavaScript. Estimates have no ledger meaning. Each event records actor, old/new state, version, revision, policy version and database timestamp. Triggers prevent row updates/deletes on snapshots and events; they are not protection against the database owner or privileged DDL.
- Bounded repository list defaults to 50 rows, maximum 100. The UUID keyset is an internal position, not a grant and not a public cursor. HTTP must wrap it as an opaque cursor bound to identity, route and page parameters, and recheck permissions on every use. No totals/offset/full-list endpoints. Explicit connect/admission settings, structured timeout-to-HTTP errors, and public pagination semantics belong to the API/runtime work.
- Forward-only checksummed migrations apply under a schema advisory lock. Use a dedicated schema and migration owner. Service-role grants, membership writer contract, backup/restore, actual populated upgrade to a later revision, and least-privilege verification are release gates; rerunning migration 001 on a populated test schema is not an upgrade rehearsal.

## Verify

With Python 3.12+ and a **disposable, local/synthetic** PostgreSQL database that permits creating a schema:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r foundation/requirements.txt
CRM_TEST_DSN='<disposable PostgreSQL DSN>' .venv/bin/python -B -m unittest discover -s tests -p test_postgres_material_requests.py -v
```

The suite creates/drops only uniquely named fixture schemas. CI uses a disposable PostgreSQL 17 service. It checks independent connections for conflicting decisions and duplicate submit, stale revisions, return/resubmit, permissions including revoked continuation and replay, exact VND, immutable snapshots, migration checksum, and all-or-nothing rollback. It is neither capacity nor production security certification.

**Next slice:** minimal server-side session/identity adapter and Vietnamese browser flow against this service, with independent replica, known-current session revocation, and populated migration evidence. Keep scope synthetic and existing drafts separate. No production or hosting authorization is implied.
