"""Row 18: QS measured acceptance and immutable certification over released work.

The certified ledger is deliberately separate from physical installed quantities:
an allocation reserves capacity on one party basis
``(workspace, project, measurement, party_type, party_id, direction, uom)`` and a
certificate is an immutable accepted snapshot of an allocation version, the exact
released measurement version, the contract-line revision, party, unit, direction,
quantity, decision, actor/time and evidence. Claims and payments are out of scope.

Correction semantics follow ADR-28 §4/A28-05: releasing any measurement version
holds every affected basis in the same transaction (migration 016 trigger), so no
new allocation or certificate can consume stale capacity while accepted
certificates and prior links stay untouched. An explicit QS remap retires the
predecessor active link and activates its successor atomically, clears the hold
only when active allocations fit the released source, and records any accepted
excess as an open exception rather than negative headroom.
"""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .material_requests import MaterialError, _membership, _session, _short

MAX_BODY = 64 * 1024
MAX_VERSION = 2**31 - 1
MAX_EVIDENCE = 20
PARTY_TYPES = ("owner", "subcontract")
UNITS = ("m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls")
QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?")
ZERO = Decimal("0")
CEILING = Decimal("999999999.999")


def _expect(record, fields, message):
    if not isinstance(record, dict) or set(record) != fields:
        raise MaterialError(400, message)


def _uuid(value):
    if not isinstance(value, str):
        raise MaterialError(400, "Invalid identifier")
    try:
        return UUID(value)
    except (ValueError, AttributeError) as error:
        raise MaterialError(400, "Invalid identifier") from error


def _quantity(value, *, positive, message="Invalid certified quantity"):
    if not isinstance(value, str) or not QUANTITY.fullmatch(value):
        raise MaterialError(400, message)
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, message) from error
    if parsed > CEILING or (parsed <= 0 if positive else parsed < 0):
        raise MaterialError(400, message)
    return parsed


def _version(value, message="Invalid expected version"):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise MaterialError(400, message)
    return value


def _evidence(value):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_EVIDENCE:
        raise MaterialError(400, "Evidence references are required")
    if any(not isinstance(item, str) for item in value):
        raise MaterialError(400, "Invalid evidence references")
    return [_short(item, 300) for item in value]


def _parse_allocate(record):
    _expect(record, {"action", "key", "measurement_id", "party_type", "party_id", "agreement_id",
                     "line_id", "quantity", "note"}, "Invalid allocation fields")
    party_type = record["party_type"]
    if party_type not in PARTY_TYPES:
        raise MaterialError(400, "Invalid party type")
    note = record["note"]
    return {"measurement_id": _uuid(record["measurement_id"]), "party_type": party_type,
            "party_id": _uuid(record["party_id"]), "agreement_id": _uuid(record["agreement_id"]),
            "line_id": _uuid(record["line_id"]),
            "quantity": _quantity(record["quantity"], positive=True, message="Invalid allocation quantity"),
            "note": None if note is None else _short(note, 1000)}


def _parse_remap(record):
    _expect(record, {"action", "key", "allocation_id", "expected_version", "quantity", "reason"},
            "Invalid remap fields")
    return {"allocation_id": _uuid(record["allocation_id"]),
            "expected_version": _version(record["expected_version"]),
            "quantity": _quantity(record["quantity"], positive=True, message="Invalid allocation quantity"),
            "reason": _short(record["reason"], 1000)}


def _parse_certify(record):
    _expect(record, {"action", "key", "allocation_id", "allocation_version", "quantity",
                     "evidence", "note"}, "Invalid certificate fields")
    note = record["note"]
    return {"allocation_id": _uuid(record["allocation_id"]),
            "allocation_version": _version(record["allocation_version"], "Invalid allocation version"),
            "quantity": _quantity(record["quantity"], positive=True),
            "evidence": _evidence(record["evidence"]),
            "note": None if note is None else _short(note, 1000)}


def _authorize(db, scope, *, manager=False, session_hash=None):
    if session_hash is not None:
        _session(db, scope, session_hash)
    role = _membership(db, scope)
    if session_hash is not None:
        _session(db, scope, session_hash)
    if not db.execute("SELECT 1 FROM sandbox_credentials WHERE account_id=%s AND enabled",
                      (scope.actor,)).fetchone():
        raise MaterialError(401, "Account disabled")
    if manager and role != "manager":
        raise MaterialError(403, "Manager required")
    return role


def _receipt(db, scope, key):
    return db.execute("""SELECT action, fingerprint, result FROM certification_commands
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _save_receipt(db, scope, project, action, key, fingerprint, result):
    db.execute("""INSERT INTO certification_commands
        (workspace_id, project_id, actor_id, command_key, action, fingerprint, result)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (*project, scope.actor, key, action, fingerprint, Jsonb(result)))


def _basis_key(measurement_id, party_type, party_id, direction, uom):
    return (measurement_id, party_type, party_id, direction, uom)


def _basis_columns(key):
    return key


def _lock_basis(db, scope, project, key, created_by):
    """Serialize one capacity basis and create its durable ledger row.

    The advisory lock makes a first competitor wait before the row exists; the
    row lock then covers every existing writer. Both are transaction-scoped.
    """
    token = "/".join(str(part) for part in (*project, *key))
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/certification/' || %s, 4713))""", (token,))
    db.execute("""INSERT INTO certification_bases (workspace_id, project_id, measurement_id,
        party_type, party_id, direction, uom, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
               (*project, *key, created_by))
    return db.execute(f"""SELECT measurement_id, party_type, party_id, direction, uom, held,
            hold_reason, held_source_version
        FROM certification_bases
        WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
          AND party_id=%s AND direction=%s AND uom=%s FOR UPDATE""",
                      (*project, *key)).fetchone()


def _aggregate(db, project, key):
    row = db.execute("""SELECT
            COALESCE(sum(a.quantity) FILTER (WHERE a.state = 'active'), 0)::text AS allocated,
            (SELECT COALESCE(sum(c.quantity), 0)::text FROM certification_certificates c
             WHERE c.workspace_id=%s AND c.project_id=%s AND c.measurement_id=%s
               AND c.party_type=%s AND c.party_id=%s AND c.direction=%s AND c.uom=%s) AS certified
        FROM certification_allocations a
        WHERE a.workspace_id=%s AND a.project_id=%s AND a.measurement_id=%s
          AND a.party_type=%s AND a.party_id=%s AND a.direction=%s AND a.uom=%s""",
                      (*project, *key, *project, *key)).fetchone()
    return Decimal(row["allocated"]), Decimal(row["certified"])


def _latest_released(db, project, measurement, *, lock=False):
    suffix = " FOR SHARE" if lock else ""
    return db.execute(f"""SELECT id, version, state, quantity::text AS quantity, boq_version,
            boq_item_id, unit, direction FROM quantity_measurements
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND state='released'{suffix}""",
                      (*project, measurement)).fetchone()


def _party(db, project, party_id, party_type):
    row = db.execute("""SELECT role, name FROM project_counterparties p
        JOIN counterparty_organizations o
          ON (o.workspace_id, o.id) = (p.workspace_id, p.organization_id)
        WHERE p.workspace_id=%s AND p.project_id=%s AND p.id=%s""",
                     (*project, party_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown counterparty")
    if party_type == "owner" and row["role"] != "client":
        raise MaterialError(409, "Owner basis requires a client counterparty")
    if party_type == "subcontract" and row["role"] not in ("supplier", "subcontractor"):
        raise MaterialError(409, "Subcontract basis requires a supplier or subcontractor")
    return row


def _contract(db, project, agreement_id, line_id, contract_version=None):
    agreement = db.execute("""SELECT id, counterparty_id, kind FROM agreements
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                           (*project, agreement_id)).fetchone()
    if agreement is None:
        raise MaterialError(404, "Unknown agreement")
    if not db.execute("""SELECT 1 FROM agreement_lines WHERE workspace_id=%s AND project_id=%s
            AND agreement_id=%s AND id=%s""",
                      (*project, agreement_id, line_id)).fetchone():
        raise MaterialError(404, "Unknown agreement line")
    if contract_version is None:
        contract_version = db.execute("""SELECT max(version) AS version FROM agreement_line_versions
            WHERE workspace_id=%s AND project_id=%s AND agreement_id=%s AND line_id=%s""",
                                      (*project, agreement_id, line_id)).fetchone()["version"]
    line = db.execute("""SELECT version, boq_version, boq_item_id, unit FROM agreement_line_versions
        WHERE workspace_id=%s AND project_id=%s AND agreement_id=%s AND line_id=%s AND version=%s""",
                      (*project, agreement_id, line_id, contract_version)).fetchone()
    if line is None:
        raise MaterialError(404, "Unknown agreement line version")
    return agreement, line


def _allocate(db, scope, project, data, key, fingerprint):
    released = _latest_released(db, project, data["measurement_id"])
    if released is None:
        raise MaterialError(409, "Allocation needs a released measurement")
    party = _party(db, project, data["party_id"], data["party_type"])
    agreement, line = _contract(db, project, data["agreement_id"], data["line_id"])
    if agreement["counterparty_id"] != data["party_id"]:
        raise MaterialError(409, "Allocation party is not the agreement counterparty")
    if agreement["kind"] != data["party_type"]:
        raise MaterialError(409, "Agreement kind does not match the allocation party")
    if (line["boq_version"], line["boq_item_id"], line["unit"]) \
            != (released["boq_version"], released["boq_item_id"], released["unit"]):
        raise MaterialError(409, "Allocation line does not pin the measurement BoQ line and unit")
    basis = _basis_key(released["id"], data["party_type"], data["party_id"],
                       released["direction"], released["unit"])
    locked = _lock_basis(db, scope, project, basis, scope.actor)
    if locked["held"]:
        raise MaterialError(409, "Basis is held pending QS remap")
    allocated, certified = _aggregate(db, project, basis)
    source = Decimal(released["quantity"])
    if allocated + data["quantity"] > source:
        raise MaterialError(409, "Allocation exceeds the released source quantity")
    allocation = uuid4()
    db.execute("""INSERT INTO certification_allocations (workspace_id, project_id, id, version,
        measurement_id, measurement_version, party_type, party_id, direction, uom, agreement_id,
        line_id, contract_version, quantity, state, actor_id)
        VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
               (*project, allocation, released["id"], released["version"], data["party_type"],
                data["party_id"], released["direction"], released["unit"], data["agreement_id"],
                data["line_id"], line["version"], str(data["quantity"]), scope.actor))
    result = {"action": "allocate", "allocation_id": str(allocation), "allocation_version": 1,
              "measurement_id": str(released["id"]), "measurement_version": released["version"],
              "party_type": data["party_type"], "party_id": str(data["party_id"]),
              "party_name": party["name"], "direction": released["direction"],
              "uom": released["unit"], "quantity": format(data["quantity"], ".3f"),
              "state": "active", "headroom": format(max(ZERO, allocated + data["quantity"] - certified), ".3f")}
    _save_receipt(db, scope, project, "allocate", key, fingerprint, result)
    return result


def _remap(db, scope, project, data, key, fingerprint):
    head = db.execute("""SELECT id, version, measurement_id, party_type, party_id, direction, uom,
            agreement_id, line_id, contract_version, state
        FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1""",
                      (*project, data["allocation_id"])).fetchone()
    if head is None:
        raise MaterialError(404, "Unknown allocation")
    basis = (head["measurement_id"], head["party_type"], head["party_id"], head["direction"],
             head["uom"])
    # Lock order is always capacity basis, then allocation link: certification and
    # remap cannot deadlock on the same allocation.
    locked = _lock_basis(db, scope, project, basis, scope.actor)
    head = db.execute("""SELECT id, version, measurement_id, party_type, party_id, direction, uom,
            agreement_id, line_id, contract_version, state
        FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1 FOR UPDATE""",
                      (*project, data["allocation_id"])).fetchone()
    if head["version"] != data["expected_version"]:
        raise MaterialError(409, "Allocation changed; reload before retry")
    if head["state"] != "active":
        raise MaterialError(409, "Allocation is already retired")
    released = _latest_released(db, project, head["measurement_id"])
    if released is None:
        raise MaterialError(409, "Measurement has no released source")
    allocated, certified = _aggregate(db, project, basis)
    # The predecessor is the only active link for this identity; its quantity is
    # replaced by the successor, so the successor alone must fit the source.
    source = Decimal(released["quantity"])
    if data["quantity"] > source:
        raise MaterialError(409, "Remap exceeds the released source quantity")
    db.execute("""UPDATE certification_allocations SET state='retired', retired_at=clock_timestamp()
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s AND state='active'""",
               (*project, head["id"], head["version"]))
    version = head["version"] + 1
    db.execute("""INSERT INTO certification_allocations (workspace_id, project_id, id, version,
        measurement_id, measurement_version, party_type, party_id, direction, uom, agreement_id,
        line_id, contract_version, quantity, state, supersedes_version, reason, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s,%s)""",
               (*project, head["id"], version, head["measurement_id"], released["version"],
                head["party_type"], head["party_id"], head["direction"], head["uom"],
                head["agreement_id"], head["line_id"], head["contract_version"],
                str(data["quantity"]), head["version"], data["reason"], scope.actor))
    active = Decimal(db.execute("""SELECT COALESCE(sum(quantity), 0)::text AS q
        FROM certification_allocations WHERE workspace_id=%s AND project_id=%s
          AND measurement_id=%s AND party_type=%s AND party_id=%s AND direction=%s AND uom=%s
          AND state='active'""", (*project, *basis)).fetchone()["q"])
    exception = None
    if certified > active:
        exception = certified - active
        db.execute("""INSERT INTO certification_exceptions (workspace_id, project_id, id,
            measurement_id, party_type, party_id, direction, uom, allocation_id,
            accepted_quantity, eligible_quantity, state, reason, actor_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'open',%s,%s)
            ON CONFLICT DO NOTHING""",
                   (*project, uuid4(), *basis, head["id"], str(certified), str(active),
                    "Accepted certificates exceed the remapped allocation; QS resolution required",
                    scope.actor))
    if active <= source:
        db.execute("""UPDATE certification_bases SET held=false, hold_reason=NULL,
            held_source_version=NULL, held_at=NULL
            WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
              AND party_id=%s AND direction=%s AND uom=%s""", (*project, *basis))
    result = {"action": "remap", "allocation_id": str(head["id"]), "allocation_version": version,
              "measurement_id": str(head["measurement_id"]), "measurement_version": released["version"],
              "party_type": head["party_type"], "party_id": str(head["party_id"]),
              "direction": head["direction"], "uom": head["uom"],
              "quantity": format(data["quantity"], ".3f"), "state": "active",
              "active_allocated": format(active, ".3f"),
              "accepted_certified": format(certified, ".3f"),
              "headroom": format(max(ZERO, active - certified), ".3f"),
              "exception": None if exception is None else format(exception, ".3f"),
              "held": False}
    _save_receipt(db, scope, project, "remap", key, fingerprint, result)
    return result


def _certify(db, scope, project, data, key, fingerprint):
    head = db.execute("""SELECT id, version, measurement_id, measurement_version, party_type,
            party_id, direction, uom, agreement_id, line_id, contract_version, quantity::text AS quantity,
            state FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s""",
                      (*project, data["allocation_id"], data["allocation_version"])).fetchone()
    if head is None:
        raise MaterialError(404, "Unknown allocation version")
    basis = (head["measurement_id"], head["party_type"], head["party_id"], head["direction"],
             head["uom"])
    locked = _lock_basis(db, scope, project, basis, scope.actor)
    head = db.execute("""SELECT id, version, measurement_id, measurement_version, party_type,
            party_id, direction, uom, agreement_id, line_id, contract_version, quantity::text AS quantity,
            state FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s FOR UPDATE""",
                      (*project, data["allocation_id"], data["allocation_version"])).fetchone()
    if head is None or head["state"] != "active":
        raise MaterialError(409, "Allocation is not active; reload before retry")
    if locked["held"]:
        raise MaterialError(409, "Basis is held pending QS remap; certification is unavailable")
    released = _latest_released(db, project, head["measurement_id"])
    if released is None or released["version"] != head["measurement_version"]:
        raise MaterialError(409, "Allocation does not pin the latest released measurement")
    allocated, certified = _aggregate(db, project, basis)
    available = max(ZERO, allocated - certified)
    if data["quantity"] > available:
        raise MaterialError(409, "Certificate exceeds the remaining eligible allocation")
    certificate = uuid4()
    db.execute("""INSERT INTO certification_certificates (workspace_id, project_id, id,
        allocation_id, allocation_version, measurement_id, measurement_version, agreement_id,
        line_id, contract_version, party_type, party_id, direction, uom, quantity, decision,
        actor_id, evidence, note, command_key, fingerprint)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'accepted',%s,%s,%s,%s,%s)""",
               (*project, certificate, head["id"], head["version"], head["measurement_id"],
                head["measurement_version"], head["agreement_id"], head["line_id"],
                head["contract_version"], head["party_type"], head["party_id"], head["direction"],
                head["uom"], str(data["quantity"]), scope.actor, data["evidence"], data["note"],
                key, fingerprint))
    result = {"action": "certify", "certificate_id": str(certificate),
              "allocation_id": str(head["id"]), "allocation_version": head["version"],
              "measurement_id": str(head["measurement_id"]),
              "measurement_version": head["measurement_version"],
              "agreement_id": str(head["agreement_id"]), "line_id": str(head["line_id"]),
              "contract_version": head["contract_version"], "party_type": head["party_type"],
              "party_id": str(head["party_id"]), "direction": head["direction"], "uom": head["uom"],
              "quantity": format(data["quantity"], ".3f"), "decision": "accepted",
              "headroom": format(max(ZERO, available - data["quantity"]), ".3f")}
    _save_receipt(db, scope, project, "certify", key, fingerprint, result)
    return result


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid certification command")
    action = record.get("action")
    if action == "allocate":
        data = _parse_allocate(record)
    elif action == "remap":
        data = _parse_remap(record)
    elif action == "certify":
        data = _parse_certify(record)
    else:
        raise MaterialError(400, "Unknown certification action")
    key = _uuid(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()

    project = (scope.workspace, scope.project)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        _authorize(db, scope, manager=True, session_hash=session_hash)
        db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
            current_schema() || '/certification-command/' || %s, 4714))""",
                   (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
        if session_hash is not None:
            _session(db, scope, session_hash)
        if receipt := _receipt(db, scope, key):
            if receipt.pop("fingerprint") != fingerprint:
                raise MaterialError(409, "Certification command key reused")
            return receipt
        if action == "allocate":
            return _allocate(db, scope, project, data, key, fingerprint)
        if action == "remap":
            return _remap(db, scope, project, data, key, fingerprint)
        return _certify(db, scope, project, data, key, fingerprint)


def _format(value):
    return format(Decimal(value), ".3f")


def read(db, scope, *, measurement_id, session_hash=None):
    if not isinstance(measurement_id, UUID):
        measurement_id = _uuid(measurement_id)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        released = _latest_released(db, project, measurement_id)
        if released is None:
            raise MaterialError(404, "Unknown released measurement")
        bases = db.execute("""SELECT b.measurement_id, b.party_type, b.party_id, b.direction, b.uom,
                b.held, b.hold_reason, b.held_source_version,
                COALESCE(o.name, 'Đối tác cũ') AS party_name
            FROM certification_bases b
            LEFT JOIN project_counterparties p
              ON (p.workspace_id, p.project_id, p.id) = (b.workspace_id, b.project_id, b.party_id)
            LEFT JOIN counterparty_organizations o
              ON (o.workspace_id, o.id) = (p.workspace_id, p.organization_id)
            WHERE b.workspace_id=%s AND b.project_id=%s AND b.measurement_id=%s
            ORDER BY b.party_type, b.party_id, b.direction, b.uom""",
                           (*project, measurement_id)).fetchall()
        source = Decimal(released["quantity"])
        items = []
        for basis in bases:
            key = (basis["measurement_id"], basis["party_type"], basis["party_id"],
                   basis["direction"], basis["uom"])
            allocated, certified = _aggregate(db, project, key)
            allocations = db.execute("""SELECT id, version, measurement_version, party_type,
                    party_id, direction, uom, agreement_id, line_id, contract_version,
                    quantity::text AS quantity, state, supersedes_version, reason, created_at,
                    retired_at FROM certification_allocations
                WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
                  AND party_id=%s AND direction=%s AND uom=%s
                ORDER BY id, version""", (*project, *key)).fetchall()
            certificates = db.execute("""SELECT id, allocation_id, allocation_version,
                    measurement_version, agreement_id, line_id, contract_version, party_type,
                    party_id, direction, uom, quantity::text AS quantity, decision, actor_id,
                    decided_at, evidence, note
                FROM certification_certificates
                WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
                  AND party_id=%s AND direction=%s AND uom=%s
                ORDER BY decided_at, id""", (*project, *key)).fetchall()
            exceptions = db.execute("""SELECT id, accepted_quantity::text AS accepted_quantity,
                    eligible_quantity::text AS eligible_quantity, excess::text AS excess,
                    state, reason, created_at
                FROM certification_exceptions
                WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
                  AND party_id=%s AND direction=%s AND uom=%s ORDER BY created_at""",
                                 (*project, *key)).fetchall()
            for row in allocations:
                row["quantity"] = _format(row["quantity"])
            for row in certificates:
                row["quantity"] = _format(row["quantity"])
            for row in exceptions:
                row.update(accepted_quantity=_format(row["accepted_quantity"]),
                           eligible_quantity=_format(row["eligible_quantity"]),
                           excess=_format(row["excess"]))
            discrepancy = source - certified
            items.append({
                "measurement_id": str(basis["measurement_id"]),
                "party_type": basis["party_type"], "party_id": str(basis["party_id"]),
                "party_name": basis["party_name"], "direction": basis["direction"],
                "uom": basis["uom"], "held": basis["held"],
                "hold_reason": basis["hold_reason"],
                "held_source_version": basis["held_source_version"],
                "released_quantity": _format(source),
                "active_allocated": _format(allocated),
                "accepted_certified": _format(certified),
                "unallocated": None if basis["held"] else _format(max(ZERO, source - allocated)),
                "headroom": _format(ZERO if basis["held"] else max(ZERO, allocated - certified)),
                "physical_vs_certified": _format(discrepancy),
                "allocations": allocations, "certificates": certificates,
                "exceptions": exceptions,
            })
        return {"role": role, "project_name": project_name,
                "measurement_id": str(measurement_id), "released_version": released["version"],
                "released_quantity": _format(source), "boq_version": released["boq_version"],
                "boq_item_id": str(released["boq_item_id"]), "uom": released["unit"],
                "basis": items}


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, _uuid(key))
        if receipt is None:
            raise MaterialError(404, "Unknown certification command")
        receipt.pop("fingerprint")
        return receipt
