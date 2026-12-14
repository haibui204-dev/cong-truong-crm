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
certificates and prior links stay untouched. Release and every basis-affecting
write share one measurement advisory lock, so a first allocation can never read
an older release and commit after a correction. An explicit QS remap retires the
predecessor active link and activates its successor atomically. The hold clears
only when every active link pins the current release and the combined active
allocation fits the released source; accepted debits above the active allocation
remain flagged exceptions (current shortfall plus preserved history) rather than
negative headroom.

OD-5 separation (production-decisions 2026-12-12 §1), enforced here in
transaction after authorization/locks and the receipt lookup, before writes:
the actor creating any allocation pinning a released measurement version
(allocate/remap/cross/split/merge) must differ by ``account_id`` from that
version's ``released_by``. A certifier must differ from that same releaser
and every actor who allocated the certified allocation identity. Denial is
403 with no state change and no receipt; distinct accounts stand in for
distinct people until Workstream C SSO person identity exists.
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
            # An explicit zero reconciliation is valid: it retires capacity while
            # preserving the accepted debit as a flagged exception.
            "quantity": _quantity(record["quantity"], positive=False,
                                  message="Invalid allocation quantity"),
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


def _parse_replace(record):
    _expect(record, {"action", "key", "predecessor_measurement_id", "successor_measurement_id",
                     "reason"}, "Invalid replacement fields")
    return {"predecessor_measurement_id": _uuid(record["predecessor_measurement_id"]),
            "successor_measurement_id": _uuid(record["successor_measurement_id"]),
            "reason": _short(record["reason"], 1000)}


def _parse_cross(record):
    _expect(record, {"action", "key", "allocation_id", "expected_version",
                     "successor_measurement_id", "successor_agreement_id", "successor_line_id",
                     "quantity", "debit", "reason"}, "Invalid successor mapping fields")
    debit = record["debit"]
    return {"allocation_id": _uuid(record["allocation_id"]),
            "expected_version": _version(record["expected_version"]),
            "successor_measurement_id": _uuid(record["successor_measurement_id"]),
            "successor_agreement_id": _uuid(record["successor_agreement_id"]),
            "successor_line_id": _uuid(record["successor_line_id"]),
            "quantity": _quantity(record["quantity"], positive=True,
                                  message="Invalid successor allocation quantity"),
            # A zero assignment is valid only when the predecessor carries no
            # accepted debit; every accepted quantity must be assigned or held.
            "debit": None if debit is None else _quantity(debit, positive=False,
                                                          message="Invalid successor debit quantity"),
            "reason": _short(record["reason"], 1000)}


def _parse_split(record):
    _expect(record, {"action", "key", "allocation_id", "expected_version", "shares", "reason"},
            "Invalid split fields")
    shares = record["shares"]
    if not isinstance(shares, list) or not 2 <= len(shares) <= 10:
        raise MaterialError(400, "Split needs explicit successor shares")
    parsed = []
    for share in shares:
        if not isinstance(share, dict) or set(share) != {"quantity", "debit"}:
            raise MaterialError(400, "Invalid split share")
        parsed.append({"quantity": _quantity(share["quantity"], positive=True,
                                             message="Invalid split quantity"),
                       "debit": _quantity(share["debit"], positive=False,
                                          message="Invalid split debit")})
    return {"allocation_id": _uuid(record["allocation_id"]),
            "expected_version": _version(record["expected_version"]),
            "shares": parsed, "reason": _short(record["reason"], 1000)}


def _parse_merge(record):
    _expect(record, {"action", "key", "allocations", "reason"}, "Invalid merge fields")
    allocations = record["allocations"]
    if not isinstance(allocations, list) or not 2 <= len(allocations) <= 10:
        raise MaterialError(400, "Merge needs explicit predecessor links")
    parsed = []
    for item in allocations:
        if not isinstance(item, dict) or set(item) != {"allocation_id", "expected_version"}:
            raise MaterialError(400, "Invalid merge link")
        parsed.append({"allocation_id": _uuid(item["allocation_id"]),
                       "expected_version": _version(item["expected_version"])})
    return {"allocations": parsed, "reason": _short(record["reason"], 1000)}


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


def _assert_distinct_actor(actor, forbidden, message):
    """OD-5 separation: ``actor`` must not be in ``forbidden`` (403, no writes).

    Identity is the pilot ``account_id`` only: distinct accounts stand in for
    distinct people until Workstream C SSO supplies one person identity per
    subject. The same person holding two accounts is therefore not detectable
    here, and no person column exists to compare; thresholds/delegation do
    not soften this check. Callers invoke this after authorization, the
    measurement/basis locks and the receipt lookup in ``change`` (an exact
    committed retry returns its original receipt first), and before the
    allocation/certificate writes of the action.
    """
    if actor in forbidden:
        raise MaterialError(403, message)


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


def lock_measurement(db, project, measurement_id):
    """One advisory lock shared with the measurement release path.

    ``quantities.change`` takes this lock around a release; allocation, remap
    and certification take it before reading the latest release and keep it
    until commit. A correction therefore cannot commit between a basis writer's
    release read and its commit, which previously let a first allocation keep
    stale capacity unheld (S5-001 review finding 1).
    """
    token = "/".join(str(part) for part in (*project, measurement_id))
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/certification-measurement/' || %s, 4712))""", (token,))


def _stale_links(db, project, basis, version):
    """Count active links that still pin an earlier released measurement version."""
    return db.execute("""SELECT count(*) AS n FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
          AND party_id=%s AND direction=%s AND uom=%s
          AND state='active' AND measurement_version <> %s""",
                      (*project, *basis, version)).fetchone()["n"]


def _settle_basis(db, scope, project, basis, version, source, active):
    """Keep the basis held until every link is current and the cap is satisfied."""
    stale = _stale_links(db, project, basis, version)
    unassigned = _held_debit(db, project, basis)
    if stale:
        held = True
        reason = f"released measurement version {version} awaits QS remap of {stale} stale link(s)"
    elif active > source:
        held = True
        reason = (f"active allocations exceed released quantity {format(source, '.3f')}"
                  f" at version {version}; QS remap required")
    elif unassigned > ZERO:
        held = True
        reason = (f"{format(unassigned, '.3f')} accepted debit share(s) await an explicit"
                  f" successor link; QS remap required")
    else:
        held = False
        reason = None
    if held:
        db.execute("""UPDATE certification_bases SET held=true, hold_reason=%s,
            held_source_version=%s, held_at=COALESCE(held_at, clock_timestamp())
            WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
              AND party_id=%s AND direction=%s AND uom=%s""",
                   (reason, version, *project, *basis))
    else:
        db.execute("""UPDATE certification_bases SET held=false, hold_reason=NULL,
            held_source_version=NULL, held_at=NULL
            WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
              AND party_id=%s AND direction=%s AND uom=%s""", (*project, *basis))
    return held, stale


def _reconcile_exception(db, scope, project, basis, allocation_id, certified, active):
    """Replace the current open exception with today's shortfall, keeping history.

    The prior open exception is closed (never rewritten) and the latest
    accepted-minus-eligible difference is recorded as the current exception, so
    repeated corrections report the current shortfall rather than a stale one.
    """
    db.execute("""UPDATE certification_exceptions SET state='resolved',
        resolved_at=clock_timestamp()
        WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
          AND party_id=%s AND direction=%s AND uom=%s AND state='open'""",
               (*project, *basis))
    if certified <= active:
        return None
    excess = certified - active
    db.execute("""INSERT INTO certification_exceptions (workspace_id, project_id, id,
        measurement_id, party_type, party_id, direction, uom, allocation_id,
        accepted_quantity, eligible_quantity, state, reason, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'open',%s,%s)
        ON CONFLICT DO NOTHING""",
               (*project, uuid4(), *basis, allocation_id, str(certified), str(active),
                "Accepted certificates exceed the remapped allocation; QS resolution required",
                scope.actor))
    return excess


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
            (SELECT COALESCE(sum(d.quantity), 0)::text FROM certification_debit_assignments d
             WHERE d.workspace_id=%s AND d.project_id=%s AND d.measurement_id=%s
               AND d.party_type=%s AND d.party_id=%s AND d.direction=%s AND d.uom=%s
               AND d.state='active') AS certified
        FROM certification_allocations a
        WHERE a.workspace_id=%s AND a.project_id=%s AND a.measurement_id=%s
          AND a.party_type=%s AND a.party_id=%s AND a.direction=%s AND a.uom=%s""",
                      (*project, *key, *project, *key)).fetchone()
    return Decimal(row["allocated"]), Decimal(row["certified"])


def _link_debit(db, project, allocation_id):
    """Accepted debit currently attributed to one allocation identity."""
    return Decimal(db.execute("""SELECT COALESCE(sum(quantity), 0)::text AS q
        FROM certification_debit_assignments
        WHERE workspace_id=%s AND project_id=%s AND allocation_id=%s AND state='active'""",
                              (*project, allocation_id)).fetchone()["q"])


def _held_debit(db, project, key):
    """Accepted debit with no valid explicit successor link on this basis."""
    return Decimal(db.execute("""SELECT COALESCE(sum(quantity), 0)::text AS q
        FROM certification_debit_assignments
        WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
          AND party_id=%s AND direction=%s AND uom=%s
          AND state='active' AND allocation_id IS NULL""",
                              (*project, *key)).fetchone()["q"])


def _measurement_head(db, project, measurement, *, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return db.execute(f"""SELECT id, version, state, quantity::text AS quantity, unit,
            direction, boq_version, boq_item_id, released_at FROM quantity_measurements
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1{suffix}""", (*project, measurement)).fetchone()


def _superseded_predecessor(db, project, measurement):
    """True when a committed explicit replacement retired this measurement identity.

    New allocations and certifications must not draw on a superseded predecessor
    even while its historical links and certificates remain queryable.
    """
    return db.execute("""SELECT 1 FROM measurement_replacements
        WHERE workspace_id=%s AND project_id=%s AND predecessor_measurement_id=%s
          AND committed_at IS NOT NULL""", (*project, measurement)).fetchone() is not None


def commit_succession(db, project, successor_id, successor_version, *, released_at=None):
    """Commit a pending cross-ID replacement inside the successor's release txn.

    Called by ``quantities`` after the successor measurement version is released
    in the same transaction. Stamps the committed sequence with the successor's
    exact release timestamp so an as-of cutoff switches the predecessor and
    successor projections at one instant, and holds every basis of the
    predecessor until a QS successor mapping moves the accepted debit.
    """
    replacement = db.execute("""SELECT predecessor_measurement_id, successor_measurement_id
        FROM measurement_replacements
        WHERE workspace_id=%s AND project_id=%s AND successor_measurement_id=%s
          AND committed_at IS NULL FOR UPDATE""",
                             (*project, successor_id)).fetchone()
    if replacement is None:
        return None
    predecessor = replacement["predecessor_measurement_id"]
    latest = db.execute("""SELECT max(version) AS version FROM quantity_measurements
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND state='released'""",
                        (*project, predecessor)).fetchone()["version"]
    if latest is None:
        raise MaterialError(409, "Replacement predecessor has no released source")
    db.execute("""UPDATE measurement_replacements
        SET committed_at=COALESCE(%s::timestamptz, clock_timestamp())
        WHERE workspace_id=%s AND project_id=%s AND predecessor_measurement_id=%s
          AND committed_at IS NULL""", (released_at, *project, predecessor))
    db.execute("""UPDATE certification_bases SET held=true,
            hold_reason='cross-ID replacement by successor measurement version '
                        || %s::text || ' awaits QS remap',
            held_source_version=%s, held_at=COALESCE(held_at, clock_timestamp())
        WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s""",
               (successor_version, latest, *project, predecessor))
    return {"predecessor_measurement_id": str(predecessor),
            "successor_measurement_id": str(successor_id)}


def _latest_released(db, project, measurement, *, lock=False):
    suffix = " FOR SHARE" if lock else ""
    return db.execute(f"""SELECT id, version, state, quantity::text AS quantity, boq_version,
            boq_item_id, unit, direction, released_by FROM quantity_measurements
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
    # Shared lock order: measurement -> capacity basis -> allocation link.
    # The release path takes the same measurement lock, so the latest release
    # read below cannot be superseded before this transaction commits.
    lock_measurement(db, project, data["measurement_id"])
    released = _latest_released(db, project, data["measurement_id"], lock=True)
    if released is None:
        raise MaterialError(409, "Allocation needs a released measurement")
    if _superseded_predecessor(db, project, released["id"]):
        raise MaterialError(409, "Measurement is superseded by an explicit cross-ID successor")
    # OD-5: the allocator of this exact released measurement version must
    # differ from its releaser (``released_by`` of that version row).
    _assert_distinct_actor(
        scope.actor, (released["released_by"],),
        "The releaser of this measurement version cannot allocate it")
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
              "state": "active", "headroom": format(max(ZERO, allocated + data["quantity"] - certified), ".3f"),
              "allocation_vs_certified": format(allocated + data["quantity"] - certified, ".3f")}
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
    # One lock order for affected writes: measurement, capacity basis, link.
    # certification and remap cannot deadlock on the same allocation.
    lock_measurement(db, project, head["measurement_id"])
    _lock_basis(db, scope, project, basis, scope.actor)
    head = db.execute("""SELECT id, version, measurement_id, party_type, party_id, direction, uom,
            agreement_id, line_id, contract_version, quantity::text AS quantity, state
        FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1 FOR UPDATE""",
                      (*project, data["allocation_id"])).fetchone()
    if head["version"] != data["expected_version"]:
        raise MaterialError(409, "Allocation changed; reload before retry")
    if head["state"] != "active":
        raise MaterialError(409, "Allocation is already retired")
    released = _latest_released(db, project, head["measurement_id"], lock=True)
    if released is None:
        raise MaterialError(409, "Measurement has no released source")
    if _superseded_predecessor(db, project, head["measurement_id"]):
        raise MaterialError(409, "Measurement is superseded; use an explicit cross-ID successor link")
    # OD-5: a remap creates the allocation version pinning the current
    # release, so its actor (the new allocator) must differ from that
    # version's releaser, exactly as in ``_allocate``.
    _assert_distinct_actor(
        scope.actor, (released["released_by"],),
        "The releaser of this measurement version cannot allocate it")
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
    active, certified = _aggregate(db, project, basis)
    excess = _reconcile_exception(db, scope, project, basis, head["id"], certified, active)
    held, stale = _settle_basis(db, scope, project, basis, released["version"], source, active)
    result = {"action": "remap", "allocation_id": str(head["id"]), "allocation_version": version,
              "measurement_id": str(head["measurement_id"]),
              "measurement_version": released["version"],
              "party_type": head["party_type"], "party_id": str(head["party_id"]),
              "direction": head["direction"], "uom": head["uom"],
              "quantity": format(data["quantity"], ".3f"), "state": "active",
              "released_quantity": format(source, ".3f"),
              "active_allocated": format(active, ".3f"),
              "accepted_certified": format(certified, ".3f"),
              "unallocated": None if held else format(max(ZERO, source - active), ".3f"),
              "headroom": format(ZERO if held else max(ZERO, active - certified), ".3f"),
              "allocation_vs_certified": None if held else format(active - certified, ".3f"),
              "physical_vs_certified": format(source - certified, ".3f"),
              "exception": None if excess is None else format(excess, ".3f"),
              "held": held, "stale_links": stale}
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
    # One lock order for affected writes: measurement, capacity basis, link.
    lock_measurement(db, project, head["measurement_id"])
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
    released = _latest_released(db, project, head["measurement_id"], lock=True)
    if released is None or released["version"] != head["measurement_version"]:
        raise MaterialError(409, "Allocation does not pin the latest released measurement")
    if _superseded_predecessor(db, project, head["measurement_id"]):
        raise MaterialError(409, "Measurement is superseded; no new certification is available")
    # OD-5 requires distinct actors at all three steps. Check the locked
    # release pinned by the active allocation, including after a remap.
    _assert_distinct_actor(
        scope.actor, (released["released_by"],),
        "The releaser of this measurement version cannot certify it")
    # The certifier must also differ from the allocator of this allocation.
    # The allocator set is the ``actor_id`` of every version of this
    # allocation identity (the initial allocate plus any remap versions),
    # not only the pinned version, so remapping cannot launder the allocator.
    allocators = db.execute("""SELECT actor_id FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                            (*project, head["id"])).fetchall()
    _assert_distinct_actor(
        scope.actor, {row["actor_id"] for row in allocators},
        "The allocator of this allocation cannot certify it")
    allocated, certified = _aggregate(db, project, basis)
    unassigned = _held_debit(db, project, basis)
    if unassigned > ZERO:
        raise MaterialError(409, "Accepted debits are unassigned; QS successor mapping required")
    # The certificate is pinned to this link, so it must fit the link's own
    # entitlement: its current active quantity less every accepted debit carried
    # by that allocation identity, including certificates against retired
    # versions. The shared basis ceiling still applies on top (review finding 2).
    link_debit = _link_debit(db, project, head["id"])
    link_remaining = max(ZERO, Decimal(head["quantity"]) - link_debit)
    if data["quantity"] > link_remaining:
        raise MaterialError(409, "Certificate exceeds this allocation line's remaining entitlement")
    available = max(ZERO, allocated - certified)
    if data["quantity"] > available:
        raise MaterialError(409, "Certificate exceeds the remaining eligible allocation")
    certificate = uuid4()
    decided = db.execute("""INSERT INTO certification_certificates (workspace_id, project_id, id,
        allocation_id, allocation_version, measurement_id, measurement_version, agreement_id,
        line_id, contract_version, party_type, party_id, direction, uom, quantity, decision,
        actor_id, evidence, note, command_key, fingerprint)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'accepted',%s,%s,%s,%s,%s)
        RETURNING decided_at""",
               (*project, certificate, head["id"], head["version"], head["measurement_id"],
                head["measurement_version"], head["agreement_id"], head["line_id"],
                head["contract_version"], head["party_type"], head["party_id"], head["direction"],
                head["uom"], str(data["quantity"]), scope.actor, data["evidence"], data["note"],
                key, fingerprint)).fetchone()
    # Durable accepted-debit attribution: one immutable lot per certificate and one
    # active share pinned to the allocation identity that earned it. It is distinct
    # from the certificate's own immutable references and moves only through the
    # explicit successor commands below.
    debit = uuid4()
    db.execute("""INSERT INTO certification_debits (workspace_id, project_id, id,
        certificate_id, party_type, party_id, direction, uom, quantity,
        origin_measurement_id, origin_allocation_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, debit, certificate, head["party_type"], head["party_id"],
                head["direction"], head["uom"], str(data["quantity"]), head["measurement_id"],
                head["id"]))
    db.execute("""INSERT INTO certification_debit_assignments (workspace_id, project_id, id,
        debit_id, allocation_id, measurement_id, party_type, party_id, direction, uom,
        quantity, state, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
               (*project, uuid4(), debit, head["id"], head["measurement_id"], head["party_type"],
                head["party_id"], head["direction"], head["uom"], str(data["quantity"]),
                scope.actor))
    remaining = available - data["quantity"]
    result = {"action": "certify", "certificate_id": str(certificate),
              "allocation_id": str(head["id"]), "allocation_version": head["version"],
              "measurement_id": str(head["measurement_id"]),
              "measurement_version": head["measurement_version"],
              "agreement_id": str(head["agreement_id"]), "line_id": str(head["line_id"]),
              "contract_version": head["contract_version"], "party_type": head["party_type"],
              "party_id": str(head["party_id"]), "direction": head["direction"], "uom": head["uom"],
              "quantity": format(data["quantity"], ".3f"), "decision": "accepted",
              "decided_at": decided["decided_at"].isoformat(),
              "headroom": format(max(ZERO, remaining), ".3f"),
              "allocation_vs_certified": format(remaining, ".3f"),
              "link_remaining": format(max(ZERO, link_remaining - data["quantity"]), ".3f")}
    _save_receipt(db, scope, project, "certify", key, fingerprint, result)
    return result


def _replace(db, scope, project, data, key, fingerprint):
    """Declare one explicit, unique predecessor -> successor measurement pair."""
    predecessor, successor = data["predecessor_measurement_id"], data["successor_measurement_id"]
    # Both heads are locked in one deterministic order, shared with releases.
    for measurement in sorted((predecessor, successor), key=str):
        lock_measurement(db, project, measurement)
    old = _measurement_head(db, project, predecessor)
    new = _measurement_head(db, project, successor)
    if old is None or new is None:
        raise MaterialError(404, "Unknown measurement")
    if old["state"] != "released":
        raise MaterialError(409, "Replacement predecessor must be a released measurement")
    if new["state"] != "draft":
        raise MaterialError(409, "Replacement successor must still be pending")
    if (old["unit"], old["direction"]) != (new["unit"], new["direction"]):
        raise MaterialError(409, "Replacement must keep the installed unit and direction")
    if old["boq_version"] > new["boq_version"]:
        raise MaterialError(409, "Replacement cannot move back to an earlier BoQ version")
    # An explicit uniqueness rule: no measurement identity appears twice, in either
    # role, in the replacement registry.
    clash = db.execute("""SELECT 1 FROM measurement_replacements
        WHERE workspace_id=%s AND project_id=%s
          AND (predecessor_measurement_id IN (%s,%s) OR successor_measurement_id IN (%s,%s))""",
                       (*project, predecessor, successor, predecessor, successor)).fetchone()
    if clash:
        raise MaterialError(409, "Measurement already has an explicit replacement")
    db.execute("""INSERT INTO measurement_replacements (workspace_id, project_id,
        predecessor_measurement_id, successor_measurement_id, reason, declared_by)
        VALUES (%s,%s,%s,%s,%s,%s)""",
               (*project, predecessor, successor, data["reason"], scope.actor))
    result = {"action": "replace", "state": "pending",
              "predecessor_measurement_id": str(predecessor),
              "successor_measurement_id": str(successor),
              "predecessor_version": old["version"], "successor_version": new["version"],
              "predecessor_boq_version": old["boq_version"],
              "successor_boq_version": new["boq_version"]}
    _save_receipt(db, scope, project, "replace", key, fingerprint, result)
    return result


def _supersede_assignments(db, scope, project, rows):
    for row in rows:
        db.execute("""UPDATE certification_debit_assignments
            SET state='superseded', superseded_at=clock_timestamp()
            WHERE workspace_id=%s AND project_id=%s AND id=%s AND state='active'""",
                   (*project, row["id"]))
        yield row


def _insert_assignment(db, scope, project, row, *, allocation_id, measurement_id, quantity):
    db.execute("""INSERT INTO certification_debit_assignments (workspace_id, project_id, id,
        debit_id, allocation_id, measurement_id, party_type, party_id, direction, uom,
        quantity, state, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
               (*project, uuid4(), row["debit_id"], allocation_id, measurement_id,
                row["party_type"], row["party_id"], row["direction"], row["uom"],
                str(quantity), scope.actor))


def _active_assignments(db, project, allocation_id):
    return db.execute("""SELECT id, debit_id, measurement_id, party_type, party_id, direction,
            uom, quantity::text AS quantity, created_at FROM certification_debit_assignments
        WHERE workspace_id=%s AND project_id=%s AND allocation_id=%s AND state='active'
        ORDER BY created_at, id FOR UPDATE""", (*project, allocation_id)).fetchall()


def _cross(db, scope, project, data, key, fingerprint):
    """Move one predecessor link and its accepted debit onto its explicit successor.

    This is the QS-approved atomic remap for A28-04: the predecessor active link is
    retired, a successor link pinned to the successor measurement release is
    activated, and every accepted debit share is assigned exactly once to it (or
    explicitly held when the QS asks to assign less).
    """
    head = db.execute("""SELECT id, version, measurement_id, party_type, party_id, direction,
            uom, agreement_id, line_id, contract_version, quantity::text AS quantity, state
        FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1""", (*project, data["allocation_id"])).fetchone()
    if head is None:
        raise MaterialError(404, "Unknown allocation")
    successor_measurement = data["successor_measurement_id"]
    for measurement in sorted({head["measurement_id"], successor_measurement}, key=str):
        lock_measurement(db, project, measurement)
    predecessor_basis = (head["measurement_id"], head["party_type"], head["party_id"],
                         head["direction"], head["uom"])
    successor_basis = (successor_measurement, head["party_type"], head["party_id"],
                       head["direction"], head["uom"])
    for basis in sorted((predecessor_basis, successor_basis),
                        key=lambda item: tuple(str(part) for part in item)):
        _lock_basis(db, scope, project, basis, scope.actor)
    head = db.execute("""SELECT id, version, measurement_id, party_type, party_id, direction,
            uom, agreement_id, line_id, contract_version, quantity::text AS quantity, state
        FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1 FOR UPDATE""",
                      (*project, data["allocation_id"])).fetchone()
    if head["version"] != data["expected_version"]:
        raise MaterialError(409, "Allocation changed; reload before retry")
    if head["state"] != "active":
        raise MaterialError(409, "Allocation is already retired")
    replacement = db.execute("""SELECT 1 FROM measurement_replacements
        WHERE workspace_id=%s AND project_id=%s AND predecessor_measurement_id=%s
          AND successor_measurement_id=%s AND committed_at IS NOT NULL""",
                             (*project, head["measurement_id"], successor_measurement)).fetchone()
    if replacement is None:
        raise MaterialError(409, "No committed explicit replacement for this measurement pair")
    released = _latest_released(db, project, successor_measurement, lock=True)
    if released is None:
        raise MaterialError(409, "Successor measurement has no released source")
    # OD-5: a cross creates the successor allocation pinning the successor
    # release, so its actor must differ from that version's releaser.
    _assert_distinct_actor(
        scope.actor, (released["released_by"],),
        "The releaser of this measurement version cannot allocate it")
    if (released["unit"], released["direction"]) != (head["uom"], head["direction"]):
        raise MaterialError(409, "Successor measurement does not keep the same unit and direction")
    party = _party(db, project, head["party_id"], head["party_type"])
    agreement, line = _contract(db, project, data["successor_agreement_id"],
                                 data["successor_line_id"])
    if agreement["counterparty_id"] != head["party_id"]:
        raise MaterialError(409, "Successor line party is not the allocated party")
    if agreement["kind"] != head["party_type"]:
        raise MaterialError(409, "Successor agreement kind does not match the basis")
    if (line["boq_version"], line["boq_item_id"], line["unit"]) \
            != (released["boq_version"], released["boq_item_id"], released["unit"]):
        raise MaterialError(409, "Successor line does not pin the successor measurement BoQ line")
    link_debit = _link_debit(db, project, head["id"])
    assigned = link_debit if data["debit"] is None else data["debit"]
    if assigned > link_debit:
        raise MaterialError(409, "Debit assignment exceeds the predecessor accepted debit")
    source = Decimal(released["quantity"])
    allocated, _ = _aggregate(db, project, successor_basis)
    if allocated + data["quantity"] > source:
        raise MaterialError(409, "Successor allocation exceeds the released source quantity")
    db.execute("""UPDATE certification_allocations SET state='retired', retired_at=clock_timestamp()
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s AND state='active'""",
               (*project, head["id"], head["version"]))
    successor_link = uuid4()
    db.execute("""INSERT INTO certification_allocations (workspace_id, project_id, id, version,
        measurement_id, measurement_version, party_type, party_id, direction, uom, agreement_id,
        line_id, contract_version, quantity, state, actor_id)
        VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
               (*project, successor_link, released["id"], released["version"],
                head["party_type"], head["party_id"], head["direction"], head["uom"],
                data["successor_agreement_id"], data["successor_line_id"], line["version"],
                str(data["quantity"]), scope.actor))
    rows = _active_assignments(db, project, head["id"])
    remaining = assigned
    for row in _supersede_assignments(db, scope, project, rows):
        quantity = Decimal(row["quantity"])
        take = min(quantity, remaining)
        if take > ZERO:
            _insert_assignment(db, scope, project, row, allocation_id=successor_link,
                               measurement_id=successor_measurement, quantity=take)
        if take < quantity:
            _insert_assignment(db, scope, project, row, allocation_id=None,
                               measurement_id=successor_measurement, quantity=quantity - take)
        remaining -= take
    active, certified = _aggregate(db, project, successor_basis)
    excess = _reconcile_exception(db, scope, project, successor_basis, successor_link,
                                  certified, active)
    held, stale = _settle_basis(db, scope, project, successor_basis, released["version"],
                                source, active)
    old_active, old_certified = _aggregate(db, project, predecessor_basis)
    old_source = db.execute("""SELECT quantity::text AS quantity FROM quantity_measurements
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND state='released'
        ORDER BY version DESC LIMIT 1""", (*project, head["measurement_id"])).fetchone()
    if old_source is not None:
        _reconcile_exception(db, scope, project, predecessor_basis, head["id"],
                             old_certified, old_active)
        _settle_basis(db, scope, project, predecessor_basis,
                      db.execute("""SELECT max(version) AS version FROM quantity_measurements
                          WHERE workspace_id=%s AND project_id=%s AND id=%s
                            AND state='released'""",
                                 (*project, head["measurement_id"])).fetchone()["version"],
                      Decimal(old_source["quantity"]), old_active)
    held_debit = _held_debit(db, project, successor_basis)
    result = {"action": "cross", "predecessor_allocation_id": str(head["id"]),
              "predecessor_version": head["version"],
              "allocation_id": str(successor_link), "allocation_version": 1,
              "measurement_id": str(released["id"]), "measurement_version": released["version"],
              "party_type": head["party_type"], "party_id": str(head["party_id"]),
              "party_name": party["name"], "direction": head["direction"], "uom": head["uom"],
              "quantity": format(data["quantity"], ".3f"),
              "assigned_debit": format(assigned, ".3f"),
              "held_debit": format(held_debit, ".3f"),
              "released_quantity": format(source, ".3f"),
              "active_allocated": format(active, ".3f"),
              "accepted_certified": format(certified, ".3f"),
              "headroom": format(ZERO if held else max(ZERO, active - certified), ".3f"),
              "link_headroom": format(max(ZERO, data["quantity"] - assigned), ".3f"),
              "exception": None if excess is None else format(excess, ".3f"),
              "held": held, "stale_links": stale}
    _save_receipt(db, scope, project, "cross", key, fingerprint, result)
    return result


def _split(db, scope, project, data, key, fingerprint):
    """Split one active link into explicit successor links with explicit shares."""
    head = db.execute("""SELECT id, version, measurement_id, measurement_version, party_type,
            party_id, direction, uom, agreement_id, line_id, contract_version,
            quantity::text AS quantity, state FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1""", (*project, data["allocation_id"])).fetchone()
    if head is None:
        raise MaterialError(404, "Unknown allocation")
    basis = (head["measurement_id"], head["party_type"], head["party_id"], head["direction"],
             head["uom"])
    lock_measurement(db, project, head["measurement_id"])
    _lock_basis(db, scope, project, basis, scope.actor)
    head = db.execute("""SELECT id, version, measurement_id, measurement_version, party_type,
            party_id, direction, uom, agreement_id, line_id, contract_version,
            quantity::text AS quantity, state FROM certification_allocations
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1 FOR UPDATE""",
                      (*project, data["allocation_id"])).fetchone()
    if head["version"] != data["expected_version"]:
        raise MaterialError(409, "Allocation changed; reload before retry")
    if head["state"] != "active":
        raise MaterialError(409, "Allocation is already retired")
    if _superseded_predecessor(db, project, head["measurement_id"]):
        raise MaterialError(409, "Measurement is superseded; use an explicit cross-ID successor link")
    released = _latest_released(db, project, head["measurement_id"], lock=True)
    if released is None or released["version"] != head["measurement_version"]:
        raise MaterialError(409, "Allocation does not pin the latest released measurement")
    # OD-5: split successors are new allocations pinning this released
    # version; their actor must differ from that version's releaser.
    _assert_distinct_actor(
        scope.actor, (released["released_by"],),
        "The releaser of this measurement version cannot allocate it")
    link_debit = _link_debit(db, project, head["id"])
    total_quantity = sum((share["quantity"] for share in data["shares"]), ZERO)
    total_debit = sum((share["debit"] for share in data["shares"]), ZERO)
    if total_quantity != Decimal(head["quantity"]):
        raise MaterialError(409, "Split shares must sum to the predecessor allocation quantity")
    if total_debit != link_debit:
        raise MaterialError(409, "Split debits must sum to the predecessor accepted debit")
    source = Decimal(released["quantity"])
    db.execute("""UPDATE certification_allocations SET state='retired', retired_at=clock_timestamp()
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s AND state='active'""",
               (*project, head["id"], head["version"]))
    targets = []
    for share in data["shares"]:
        identity = uuid4()
        db.execute("""INSERT INTO certification_allocations (workspace_id, project_id, id,
            version, measurement_id, measurement_version, party_type, party_id, direction, uom,
            agreement_id, line_id, contract_version, quantity, state, actor_id)
            VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
                   (*project, identity, head["measurement_id"], head["measurement_version"],
                    head["party_type"], head["party_id"], head["direction"], head["uom"],
                    head["agreement_id"], head["line_id"], head["contract_version"],
                    str(share["quantity"]), scope.actor))
        targets.append({"allocation_id": identity, "remaining": share["debit"],
                        "debit_target": share["debit"], "quantity": share["quantity"]})
    rows = _active_assignments(db, project, head["id"])
    for row in _supersede_assignments(db, scope, project, rows):
        amount = Decimal(row["quantity"])
        for target in targets:
            if amount <= ZERO:
                break
            if target["remaining"] <= ZERO:
                continue
            take = min(amount, target["remaining"])
            _insert_assignment(db, scope, project, row,
                               allocation_id=target["allocation_id"],
                               measurement_id=head["measurement_id"], quantity=take)
            amount -= take
            target["remaining"] -= take
        if amount > ZERO:  # pragma: no cover - protected by the debit sum check
            raise MaterialError(409, "Split cannot assign every predecessor debit share")
    active, certified = _aggregate(db, project, basis)
    excess = _reconcile_exception(db, scope, project, basis, head["id"], certified, active)
    held, stale = _settle_basis(db, scope, project, basis, released["version"], source, active)
    result = {"action": "split", "predecessor_allocation_id": str(head["id"]),
              "predecessor_version": head["version"],
              "shares": [{"allocation_id": str(target["allocation_id"]), "version": 1,
                          "quantity": format(target["quantity"], ".3f"),
                          "debit": format(target["debit_target"] - target["remaining"], ".3f"),
                          "headroom": format(Decimal(target["quantity"])
                                             - (target["debit_target"] - target["remaining"]),
                                             ".3f")}
                         for target in targets],
              "active_allocated": format(active, ".3f"),
              "accepted_certified": format(certified, ".3f"),
              "headroom": format(ZERO if held else max(ZERO, active - certified), ".3f"),
              "exception": None if excess is None else format(excess, ".3f"),
              "held": held, "stale_links": stale}
    _save_receipt(db, scope, project, "split", key, fingerprint, result)
    return result


def _merge(db, scope, project, data, key, fingerprint):
    """Merge explicit predecessor links; each predecessor debit is summed once."""
    heads = []
    for item in data["allocations"]:
        head = db.execute("""SELECT id, version, measurement_id, measurement_version, party_type,
                party_id, direction, uom, agreement_id, line_id, contract_version,
                quantity::text AS quantity, state FROM certification_allocations
            WHERE workspace_id=%s AND project_id=%s AND id=%s
            ORDER BY version DESC LIMIT 1""", (*project, item["allocation_id"])).fetchone()
        if head is None:
            raise MaterialError(404, "Unknown allocation")
        heads.append((item, head))
    basis = (heads[0][1]["measurement_id"], heads[0][1]["party_type"], heads[0][1]["party_id"],
             heads[0][1]["direction"], heads[0][1]["uom"])
    if any((head["measurement_id"], head["party_type"], head["party_id"], head["direction"],
            head["uom"]) != basis for _, head in heads):
        raise MaterialError(409, "Merge requires one shared capacity basis")
    if any((head["agreement_id"], head["line_id"], head["contract_version"])
           != (heads[0][1]["agreement_id"], heads[0][1]["line_id"],
               heads[0][1]["contract_version"]) for _, head in heads):
        raise MaterialError(409, "Merge requires one shared agreement line revision")
    lock_measurement(db, project, basis[0])
    _lock_basis(db, scope, project, basis, scope.actor)
    locked = []
    for item, _ in heads:
        head = db.execute("""SELECT id, version, measurement_id, measurement_version, party_type,
                party_id, direction, uom, agreement_id, line_id, contract_version,
                quantity::text AS quantity, state FROM certification_allocations
            WHERE workspace_id=%s AND project_id=%s AND id=%s
            ORDER BY version DESC LIMIT 1 FOR UPDATE""",
                          (*project, item["allocation_id"])).fetchone()
        if head["version"] != item["expected_version"]:
            raise MaterialError(409, "Allocation changed; reload before retry")
        if head["state"] != "active":
            raise MaterialError(409, "Allocation is already retired")
        locked.append(head)
    if _superseded_predecessor(db, project, basis[0]):
        raise MaterialError(409, "Measurement is superseded; use an explicit cross-ID successor link")
    released = _latest_released(db, project, basis[0], lock=True)
    if released is None or any(head["measurement_version"] != released["version"]
                              for head in locked):
        raise MaterialError(409, "Allocation does not pin the latest released measurement")
    # OD-5: the merged allocation pins this released version; its actor
    # must differ from that version's releaser, as in ``_allocate``.
    _assert_distinct_actor(
        scope.actor, (released["released_by"],),
        "The releaser of this measurement version cannot allocate it")
    total_quantity = sum((Decimal(head["quantity"]) for head in locked), ZERO)
    link_debits = [_link_debit(db, project, head["id"]) for head in locked]
    total_debit = sum(link_debits, ZERO)
    if total_quantity > Decimal(released["quantity"]):
        raise MaterialError(409, "Merged allocation exceeds the released source quantity")
    identity = uuid4()
    db.execute("""INSERT INTO certification_allocations (workspace_id, project_id, id, version,
        measurement_id, measurement_version, party_type, party_id, direction, uom, agreement_id,
        line_id, contract_version, quantity, state, actor_id)
        VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
               (*project, identity, basis[0], released["version"], basis[1], basis[2], basis[3],
                basis[4], locked[0]["agreement_id"], locked[0]["line_id"],
                locked[0]["contract_version"], str(total_quantity), scope.actor))
    for head in locked:
        rows = _active_assignments(db, project, head["id"])
        for row in _supersede_assignments(db, scope, project, rows):
            _insert_assignment(db, scope, project, row, allocation_id=identity,
                               measurement_id=basis[0], quantity=Decimal(row["quantity"]))
        db.execute("""UPDATE certification_allocations SET state='retired', retired_at=clock_timestamp()
            WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s AND state='active'""",
                   (*project, head["id"], head["version"]))
    active, certified = _aggregate(db, project, basis)
    excess = _reconcile_exception(db, scope, project, basis, identity, certified, active)
    held, stale = _settle_basis(db, scope, project, basis, released["version"],
                                Decimal(released["quantity"]), active)
    result = {"action": "merge", "predecessors": [
                  {"allocation_id": str(head["id"]), "version": head["version"]}
                  for head in locked],
              "allocation_id": str(identity), "allocation_version": 1,
              "measurement_id": str(basis[0]), "measurement_version": released["version"],
              "quantity": format(total_quantity, ".3f"),
              "assigned_debit": format(total_debit, ".3f"),
              "active_allocated": format(active, ".3f"),
              "accepted_certified": format(certified, ".3f"),
              "headroom": format(ZERO if held else max(ZERO, active - certified), ".3f"),
              "exception": None if excess is None else format(excess, ".3f"),
              "held": held, "stale_links": stale}
    _save_receipt(db, scope, project, "merge", key, fingerprint, result)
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
    elif action == "replace":
        data = _parse_replace(record)
    elif action == "cross":
        data = _parse_cross(record)
    elif action == "split":
        data = _parse_split(record)
    elif action == "merge":
        data = _parse_merge(record)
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
            return receipt["result"]
        if action == "allocate":
            return _allocate(db, scope, project, data, key, fingerprint)
        if action == "remap":
            return _remap(db, scope, project, data, key, fingerprint)
        if action == "replace":
            return _replace(db, scope, project, data, key, fingerprint)
        if action == "cross":
            return _cross(db, scope, project, data, key, fingerprint)
        if action == "split":
            return _split(db, scope, project, data, key, fingerprint)
        if action == "merge":
            return _merge(db, scope, project, data, key, fingerprint)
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
            assignments = db.execute("""SELECT a.id, a.debit_id, d.certificate_id,
                    a.allocation_id, a.quantity::text AS quantity, a.state, a.created_at
                FROM certification_debit_assignments a
                JOIN certification_debits d
                  ON (d.workspace_id, d.project_id, d.id)
                   = (a.workspace_id, a.project_id, a.debit_id)
                WHERE a.workspace_id=%s AND a.project_id=%s AND a.measurement_id=%s
                  AND a.party_type=%s AND a.party_id=%s AND a.direction=%s AND a.uom=%s
                  AND a.state='active' ORDER BY a.created_at, a.id""",
                                      (*project, *key)).fetchall()
            for row in assignments:
                row["quantity"] = _format(row["quantity"])
            held_debit = sum((Decimal(row["quantity"]) for row in assignments
                              if row["allocation_id"] is None), ZERO)
            debit = {}
            for row in assignments:
                if row["allocation_id"] is not None:
                    debit[row["allocation_id"]] = (debit.get(row["allocation_id"], ZERO)
                                                   + Decimal(row["quantity"]))
            exceptions = db.execute("""SELECT id, accepted_quantity::text AS accepted_quantity,
                    eligible_quantity::text AS eligible_quantity, excess::text AS excess,
                    state, reason, created_at
                FROM certification_exceptions
                WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s AND party_type=%s
                  AND party_id=%s AND direction=%s AND uom=%s ORDER BY created_at""",
                                 (*project, *key)).fetchall()
            for row in certificates:
                row["quantity"] = _format(row["quantity"])
            stale_links = 0
            for row in allocations:
                raw = Decimal(row["quantity"])
                claimed = debit.get(row["id"], ZERO)
                row["quantity"] = _format(raw)
                row["certified_quantity"] = _format(claimed)
                row["remaining_quantity"] = _format(max(ZERO, raw - claimed))
                row["stale"] = (row["state"] == "active"
                                and row["measurement_version"] != released["version"])
                stale_links += 1 if row["stale"] else 0
            for row in exceptions:
                row.update(accepted_quantity=_format(row["accepted_quantity"]),
                           eligible_quantity=_format(row["eligible_quantity"]),
                           excess=_format(row["excess"]))
            current = next((row for row in exceptions if row["state"] == "open"), None)
            held = basis["held"]
            discrepancy = source - certified
            items.append({
                "measurement_id": str(basis["measurement_id"]),
                "party_type": basis["party_type"], "party_id": str(basis["party_id"]),
                "party_name": basis["party_name"], "direction": basis["direction"],
                "uom": basis["uom"], "held": held,
                "hold_reason": basis["hold_reason"],
                "held_source_version": basis["held_source_version"],
                "stale_links": stale_links,
                "released_quantity": _format(source),
                "active_allocated": _format(allocated),
                "accepted_certified": _format(certified),
                "held_debit": _format(held_debit),
                "unallocated": None if held else _format(max(ZERO, source - allocated)),
                "headroom": _format(ZERO if held else max(ZERO, allocated - certified)),
                # Signed eligible-allocation minus certified: kept separate from
                # the physical release minus certified and unavailable while held.
                "allocation_vs_certified": None if held else _format(allocated - certified),
                "physical_vs_certified": _format(discrepancy),
                "current_exception": None if current is None else current["excess"],
                "allocations": allocations, "certificates": certificates,
                "debit_assignments": assignments, "exceptions": exceptions,
            })
        succession = db.execute("""SELECT predecessor_measurement_id, successor_measurement_id,
                reason, declared_at, committed_at FROM measurement_replacements
            WHERE workspace_id=%s AND project_id=%s
              AND (predecessor_measurement_id=%s OR successor_measurement_id=%s)
            ORDER BY declared_at""",
                                (*project, measurement_id, measurement_id)).fetchall()
        for row in succession:
            row["predecessor_measurement_id"] = str(row["predecessor_measurement_id"])
            row["successor_measurement_id"] = str(row["successor_measurement_id"])
        return {"role": role, "project_name": project_name,
                "measurement_id": str(measurement_id), "released_version": released["version"],
                "released_quantity": _format(source), "boq_version": released["boq_version"],
                "boq_item_id": str(released["boq_item_id"]), "uom": released["unit"],
                "succession": succession,
                "basis": items}


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, _uuid(key))
        if receipt is None:
            raise MaterialError(404, "Unknown certification command")
        return receipt["result"]
