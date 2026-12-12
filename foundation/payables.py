"""Row 21: payable recognition, verified payment evidence and exact allocation.

An approved claim revision is recognized into exactly one immutable payable
(distinct from approval and idempotent per claim identity). Verified payment
evidence is recorded as unallocated integer VND; recording it never moves any
payable balance. Explicit allocation consumes evidence against obligations of
the same counterparty - partial and shared allocations are append-only rows,
so the exact remaining balance is ``amount + adjustments - allocations`` and
never a float. Corrections after payment are authorized manager adjustments
with a mandatory reason; no row is ever rewritten. Exact command replay returns
the stored receipt unchanged.
"""
from hashlib import sha256
import json
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .material_requests import MaterialError
from .claims import (_authorize, _day, _expect, _lock, _receipt, _save_receipt,
                     _short, _timestamp, _uuid, _vnd)

MAX_BODY = 64 * 1024
PARTY_TYPES = ("owner", "subcontract")


def _position(db, project, payable_id):
    return db.execute("""SELECT p.id, p.claim_id, p.claim_revision, p.party_type, p.party_id,
            p.amount_vnd, p.recognized_by, p.recognized_at,
            COALESCE((SELECT sum(a.delta_vnd) FROM payable_adjustments a
                      WHERE a.workspace_id=p.workspace_id AND a.project_id=p.project_id
                        AND a.payable_id=p.id), 0)::bigint AS adjustment_vnd,
            COALESCE((SELECT sum(x.amount_vnd) FROM payable_allocations x
                      WHERE x.workspace_id=p.workspace_id AND x.project_id=p.project_id
                        AND x.payable_id=p.id), 0)::bigint AS allocated_vnd
        FROM payables p
        WHERE p.workspace_id=%s AND p.project_id=%s AND p.id=%s""",
                      (*project, payable_id)).fetchone()


def _payable(db, project, payable_id):
    row = _position(db, project, payable_id)
    if row is None:
        raise MaterialError(404, "Unknown payable")
    return _money_position(row)


def _money_position(row):
    adjustment = int(row["adjustment_vnd"])
    allocated = int(row["allocated_vnd"])
    adjusted = int(row["amount_vnd"]) + adjustment
    return {**row, "adjustment_vnd": adjustment, "allocated_vnd": allocated,
            "recognized_vnd": int(row["amount_vnd"]), "adjusted_vnd": adjusted,
            "remaining_vnd": adjusted - allocated}


def _evidence_position(db, project, evidence_id):
    row = db.execute("""SELECT e.id, e.counterparty_id, e.amount_vnd, e.paid_on, e.reference,
            e.note, e.verified_by, e.verified_at,
            COALESCE((SELECT sum(x.amount_vnd) FROM payable_allocations x
                      WHERE x.workspace_id=e.workspace_id AND x.project_id=e.project_id
                        AND x.evidence_id=e.id), 0)::bigint AS allocated_vnd
        FROM payment_evidence e
        WHERE e.workspace_id=%s AND e.project_id=%s AND e.id=%s""",
                      (*project, evidence_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown payment evidence")
    allocated = int(row["allocated_vnd"])
    return {**row, "allocated_vnd": allocated,
            "unallocated_vnd": int(row["amount_vnd"]) - allocated}


def _money(item):
    return {"payable_id": str(item["id"]), "claim_id": str(item["claim_id"]),
            "claim_revision": item["claim_revision"], "party_type": item["party_type"],
            "party_id": str(item["party_id"]), "recognized_vnd": item["recognized_vnd"],
            "adjustment_vnd": item["adjustment_vnd"], "adjusted_vnd": item["adjusted_vnd"],
            "allocated_vnd": item["allocated_vnd"], "remaining_vnd": item["remaining_vnd"],
            "recognized_by": str(item["recognized_by"]),
            "recognized_at": item["recognized_at"].isoformat()}


def _recognize(db, scope, project, data, key, fingerprint):
    _lock(db, "claim", f"{project[0]}/{project[1]}/{data['claim_id']}")
    claim = db.execute("""SELECT party_type, party_id FROM payment_claims
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                       (*project, data["claim_id"])).fetchone()
    if claim is None:
        raise MaterialError(404, "Unknown claim")
    row = db.execute("""SELECT r.revision, r.amount_vnd,
            (SELECT d.action FROM claim_decisions d
             WHERE d.workspace_id=r.workspace_id AND d.project_id=r.project_id
               AND d.claim_id=r.claim_id AND d.revision=r.revision
             ORDER BY d.seq DESC LIMIT 1) AS action,
            (SELECT max(x.revision) FROM claim_revisions x
             WHERE x.workspace_id=r.workspace_id AND x.project_id=r.project_id
               AND x.claim_id=r.claim_id) AS latest
        FROM claim_revisions r
        WHERE r.workspace_id=%s AND r.project_id=%s AND r.claim_id=%s AND r.revision=%s""",
                     (*project, data["claim_id"], data["revision"])).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown claim revision")
    # Claim approval alone is not an obligation: only the latest revision that
    # carries an immutable approved decision can be recognized.
    if row["latest"] != data["revision"] or row["action"] != "approve":
        raise MaterialError(409, "Only an approved claim revision can be recognized")
    if db.execute("""SELECT 1 FROM payables WHERE workspace_id=%s AND project_id=%s
            AND claim_id=%s""", (*project, data["claim_id"])).fetchone():
        raise MaterialError(409, "Claim was already recognized as a payable")
    payable_id = uuid4()
    db.execute("""INSERT INTO payables (workspace_id, project_id, id, claim_id,
        claim_revision, party_type, party_id, amount_vnd, recognized_by, recognized_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,COALESCE(%s::timestamptz, clock_timestamp()))""",
               (*project, payable_id, data["claim_id"], data["revision"],
                claim["party_type"], claim["party_id"], row["amount_vnd"], scope.actor,
                data.get("recognized_at")))
    result = {"action": "recognize",
              **_money(_payable(db, project, payable_id))}
    _save_receipt(db, scope, project, "recognize", key, fingerprint, result)
    return result


def _evidence(db, scope, project, data, key, fingerprint):
    if db.execute("""SELECT 1 FROM project_counterparties
            WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                  (*project, data["counterparty_id"])).fetchone() is None:
        raise MaterialError(404, "Unknown counterparty")
    evidence_id = uuid4()
    row = db.execute("""INSERT INTO payment_evidence (workspace_id, project_id, id,
        counterparty_id, amount_vnd, paid_on, reference, note, verified_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING verified_at""",
                     (*project, evidence_id, data["counterparty_id"], data["amount"],
                      data["paid_on"], data["reference"], data["note"],
                      scope.actor)).fetchone()
    result = {"action": "evidence", "evidence_id": str(evidence_id),
              "counterparty_id": str(data["counterparty_id"]),
              "amount_vnd": data["amount"], "paid_on": data["paid_on"].isoformat(),
              "reference": data["reference"], "note": data["note"],
              "allocated_vnd": 0, "unallocated_vnd": data["amount"],
              "verified_by": str(scope.actor),
              "verified_at": row["verified_at"].isoformat()}
    _save_receipt(db, scope, project, "evidence", key, fingerprint, result)
    return result


def _allocate(db, scope, project, data, key, fingerprint):
    # Serialize on the evidence row and every target payable before reading any
    # consumed/remaining value: concurrent allocations can never over-consume.
    _lock(db, "payment-evidence", f"{project[0]}/{project[1]}/{data['evidence_id']}")
    for payable_id in sorted(str(item["payable_id"]) for item in data["allocations"]):
        _lock(db, "payable", f"{project[0]}/{project[1]}/{payable_id}")
    evidence = _evidence_position(db, project, data["evidence_id"])
    total = sum(item["amount"] for item in data["allocations"])
    if total > evidence["unallocated_vnd"]:
        raise MaterialError(409, "Allocation exceeds the unallocated payment evidence")
    items = []
    for item in data["allocations"]:
        payable = _payable(db, project, item["payable_id"])
        if payable["party_id"] != evidence["counterparty_id"]:
            raise MaterialError(409, "Payment evidence belongs to another party")
        if item["amount"] > payable["remaining_vnd"]:
            raise MaterialError(409, "Allocation exceeds the payable balance")
        allocation_id = uuid4()
        db.execute("""INSERT INTO payable_allocations (workspace_id, project_id, id,
            evidence_id, payable_id, amount_vnd, actor_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, allocation_id, data["evidence_id"], item["payable_id"],
                    item["amount"], scope.actor))
        after = _payable(db, project, item["payable_id"])
        items.append({"allocation_id": str(allocation_id),
                      "payable_id": str(item["payable_id"]),
                      "amount_vnd": item["amount"],
                      "payable_allocated_vnd": after["allocated_vnd"],
                      "payable_remaining_vnd": after["remaining_vnd"]})
    result = {"action": "allocate", "evidence_id": str(data["evidence_id"]),
              "counterparty_id": str(evidence["counterparty_id"]),
              "allocated_vnd": total,
              "unallocated_vnd": evidence["unallocated_vnd"] - total,
              "allocations": items}
    _save_receipt(db, scope, project, "allocate", key, fingerprint, result)
    return result


def _adjust(db, scope, project, data, key, fingerprint):
    _lock(db, "payable", f"{project[0]}/{project[1]}/{data['payable_id']}")
    payable = _payable(db, project, data["payable_id"])
    if payable["remaining_vnd"] + data["delta"] < 0:
        raise MaterialError(409, "Adjustment would make the payable balance negative")
    adjustment_id = uuid4()
    row = db.execute("""INSERT INTO payable_adjustments (workspace_id, project_id, id,
        payable_id, delta_vnd, reason, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING adjusted_at""",
                     (*project, adjustment_id, data["payable_id"], data["delta"],
                      data["reason"], scope.actor)).fetchone()
    after = _payable(db, project, data["payable_id"])
    result = {"action": "adjust", "adjustment_id": str(adjustment_id),
              "payable_id": str(data["payable_id"]), "delta_vnd": data["delta"],
              "reason": data["reason"], "actor_id": str(scope.actor),
              "adjusted_at": row["adjusted_at"].isoformat(),
              "recognized_vnd": after["recognized_vnd"],
              "adjustment_vnd": after["adjustment_vnd"],
              "adjusted_vnd": after["adjusted_vnd"],
              "allocated_vnd": after["allocated_vnd"],
              "remaining_vnd": after["remaining_vnd"]}
    _save_receipt(db, scope, project, "adjust", key, fingerprint, result)
    return result


def _parse_recognize(record):
    fields = {"action", "key", "claim_id", "revision"}
    # Optional explicit recognized_at (A4-adjacent): reports date recognized
    # obligations by it, so tests/imports may pin the business instant
    # instead of the database clock; omitted keeps clock_timestamp().
    if not isinstance(record, dict) or set(record) not in (fields, fields | {"recognized_at"}):
        raise MaterialError(400, "Invalid payable recognition fields")
    revision = record["revision"]
    if type(revision) is not int or revision < 1:
        raise MaterialError(400, "Invalid claim revision")
    return {"claim_id": _uuid(record["claim_id"], "Invalid claim"), "revision": revision,
            "recognized_at": _timestamp(record.get("recognized_at"),
                                        "Invalid recognition timestamp")}


def _parse_evidence(record):
    _expect(record, {"action", "key", "counterparty_id", "amount_vnd", "paid_on",
                     "reference", "note"}, "Invalid payment evidence fields")
    note = record["note"]
    return {"counterparty_id": _uuid(record["counterparty_id"], "Invalid counterparty"),
            "amount": _vnd(record["amount_vnd"], "Invalid payment amount"),
            "paid_on": _day(record["paid_on"]),
            "reference": _short(record["reference"], 200),
            "note": None if note is None else _short(note, 1000)}


def _parse_allocate(record):
    _expect(record, {"action", "key", "evidence_id", "allocations"},
            "Invalid allocation fields")
    allocations = record["allocations"]
    if not isinstance(allocations, list) or not 1 <= len(allocations) <= 100:
        raise MaterialError(400, "Allocation targets are required")
    parsed = []
    seen = set()
    for item in allocations:
        _expect(item, {"payable_id", "amount_vnd"}, "Invalid allocation target")
        payable_id = _uuid(item["payable_id"], "Invalid payable")
        if payable_id in seen:
            raise MaterialError(400, "Duplicate allocation target")
        seen.add(payable_id)
        parsed.append({"payable_id": payable_id,
                       "amount": _vnd(item["amount_vnd"], "Invalid allocation amount")})
    return {"evidence_id": _uuid(record["evidence_id"], "Invalid payment evidence"),
            "allocations": parsed}


def _parse_adjust(record):
    _expect(record, {"action", "key", "payable_id", "delta_vnd", "reason"},
            "Invalid payable adjustment fields")
    delta = record["delta_vnd"]
    if type(delta) is not int or delta == 0 or abs(delta) > 999_999_999_999:
        raise MaterialError(400, "Invalid adjustment amount")
    return {"payable_id": _uuid(record["payable_id"], "Invalid payable"),
            "delta": delta, "reason": _short(record["reason"], 1000)}


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid payable command")
    action = record.get("action")
    if action == "recognize":
        data = _parse_recognize(record)
    elif action == "evidence":
        data = _parse_evidence(record)
    elif action == "allocate":
        data = _parse_allocate(record)
    elif action == "adjust":
        data = _parse_adjust(record)
    else:
        raise MaterialError(400, "Unknown payable action")
    key = _uuid(record["key"], "Invalid command key")
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _authorize(db, scope, manager=True, session_hash=session_hash)
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/commercial-command/' || %s, 4717))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                from .material_requests import _session
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if receipt.pop("fingerprint") != fingerprint:
                    raise MaterialError(409, "Commercial command key reused")
                return receipt["result"]
            if action == "recognize":
                return _recognize(db, scope, project, data, key, fingerprint)
            if action == "evidence":
                return _evidence(db, scope, project, data, key, fingerprint)
            if action == "allocate":
                return _allocate(db, scope, project, data, key, fingerprint)
            return _adjust(db, scope, project, data, key, fingerprint)
    except psycopg.errors.UniqueViolation as error:
        raise MaterialError(409, "Payment evidence or allocation already recorded") from error


def read(db, scope, payable_id, session_hash=None):
    if not isinstance(payable_id, UUID):
        payable_id = _uuid(payable_id, "Invalid payable")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        payable = _payable(db, project, payable_id)
        party = db.execute("""SELECT o.name FROM project_counterparties p
            JOIN counterparty_organizations o
              ON (o.workspace_id, o.id) = (p.workspace_id, p.organization_id)
            WHERE p.workspace_id=%s AND p.project_id=%s AND p.id=%s""",
                           (*project, payable["party_id"])).fetchone()
        allocations = db.execute("""SELECT x.id, x.evidence_id, x.amount_vnd, x.allocated_at,
                e.reference, e.paid_on
            FROM payable_allocations x
            JOIN payment_evidence e
              ON (e.workspace_id, e.project_id, e.id)
               = (x.workspace_id, x.project_id, x.evidence_id)
            WHERE x.workspace_id=%s AND x.project_id=%s AND x.payable_id=%s
            ORDER BY x.allocated_at, x.id""", (*project, payable_id)).fetchall()
        adjustments = db.execute("""SELECT id, delta_vnd, reason, actor_id, adjusted_at
            FROM payable_adjustments
            WHERE workspace_id=%s AND project_id=%s AND payable_id=%s
            ORDER BY adjusted_at, id""", (*project, payable_id)).fetchall()
        return {"role": role,
                **_money(payable),
                "reference": None,
                "party_name": party["name"] if party else None,
                "allocations": [{"allocation_id": str(row["id"]),
                                 "evidence_id": str(row["evidence_id"]),
                                 "amount_vnd": int(row["amount_vnd"]),
                                 "reference": row["reference"],
                                 "paid_on": row["paid_on"].isoformat(),
                                 "allocated_at": row["allocated_at"].isoformat()}
                                for row in allocations],
                "adjustments": [{"adjustment_id": str(row["id"]),
                                 "delta_vnd": int(row["delta_vnd"]),
                                 "reason": row["reason"],
                                 "actor_id": str(row["actor_id"]),
                                 "adjusted_at": row["adjusted_at"].isoformat()}
                                for row in adjustments]}


def list_payables(db, scope, *, party_type=None, party_id=None, session_hash=None):
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        where = "p.workspace_id=%s AND p.project_id=%s"
        params = list(project)
        if party_type is not None or party_id is not None:
            if party_type not in PARTY_TYPES or party_id is None:
                raise MaterialError(400, "Invalid party filter")
            party_id = _uuid(party_id, "Invalid party")
            where += " AND p.party_type=%s AND p.party_id=%s"
            params += [party_type, party_id]
        rows = db.execute(f"""SELECT p.id FROM payables p WHERE {where}
            ORDER BY p.recognized_at, p.id""", params).fetchall()
        payables = [{"party_name": None, **_money(_payable(db, project, row["id"]))}
                    for row in rows]
        evidence_where = "e.workspace_id=%s AND e.project_id=%s"
        evidence_params = list(project)
        if party_type is not None or party_id is not None:
            evidence_where += " AND e.counterparty_id=%s"
            evidence_params.append(party_id)
        evidence = db.execute(f"""SELECT e.id, e.counterparty_id, e.amount_vnd, e.paid_on,
                e.reference, e.note, e.verified_by, e.verified_at,
                COALESCE((SELECT sum(x.amount_vnd) FROM payable_allocations x
                          WHERE x.workspace_id=e.workspace_id AND x.project_id=e.project_id
                            AND x.evidence_id=e.id), 0)::bigint AS allocated_vnd
            FROM payment_evidence e WHERE {evidence_where}
            ORDER BY e.verified_at, e.id""", evidence_params).fetchall()
        return {"role": role, "payables": payables, "evidence": [{
            "evidence_id": str(row["id"]), "counterparty_id": str(row["counterparty_id"]),
            "amount_vnd": int(row["amount_vnd"]), "paid_on": row["paid_on"].isoformat(),
            "reference": row["reference"], "note": row["note"],
            "verified_by": str(row["verified_by"]),
            "verified_at": row["verified_at"].isoformat(),
            "allocated_vnd": int(row["allocated_vnd"]),
            "unallocated_vnd": int(row["amount_vnd"]) - int(row["allocated_vnd"])}
            for row in evidence]}


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, _uuid(key, "Invalid command key"))
        if receipt is None:
            raise MaterialError(404, "Unknown commercial command")
        return receipt["result"]
