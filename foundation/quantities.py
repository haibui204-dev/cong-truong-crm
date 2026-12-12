"""Released installed-quantity measurements on exact diary revisions and BoQ lines.

A measurement pins one diary revision, one published BoQ line and its unit, one
Vietnam business date, one crew/location and the ``installed`` direction. Every
version is immutable: a correction appends a new version with a reason and an
explicit supersession link, and only the latest released, non-superseded version
contributes to the cumulative quantity of its exact BoQ line.
"""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import md5, sha256
import json
import re
from uuid import UUID, uuid4

from .certification import commit_succession, lock_measurement
from .effective_measurements import released_at_or_before_nullable
from .material_requests import MaterialError, _membership, _session, _short
from .tasks import identifier


MAX_BODY = 64 * 1024
MAX_VERSION = 2**31 - 1
MAX_EVIDENCE = 20
UNITS = ("m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls")
QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?")
DIARY_ENTRY_NAMESPACE = "c59-diary-entry/v1/"
RECEIPT = "measurement_id, measurement_version AS version, event_version, action, state, occurred_at"
SELECT = ("q.id AS measurement_id, q.version, q.state, q.quantity::text AS quantity, q.unit,"
          " q.uom_matches, q.diary_date, q.diary_revision, q.diary_entry_id,"
          " q.diary_approval_version, q.boq_version, q.boq_item_id,"
          " w.code AS boq_code, b.name AS boq_name, b.unit AS boq_unit, q.crew, q.location,"
          " q.evidence, q.author_id, COALESCE(a.display_name, 'Tài khoản cũ') AS author,"
          " q.created_at, q.reason, q.supersedes_version, q.released_by,"
          " COALESCE(r.display_name, 'Tài khoản cũ') AS released_by_name, q.released_at")
JOINS = """ FROM quantity_measurements q
    JOIN boq_lines b ON (b.workspace_id, b.project_id, b.version, b.work_item_id)
                      = (q.workspace_id, q.project_id, q.boq_version, q.boq_item_id)
    JOIN boq_work_items w ON (w.workspace_id, w.project_id, w.id)
                           = (b.workspace_id, b.project_id, b.work_item_id)
    LEFT JOIN sandbox_credentials a ON a.account_id = q.author_id
    LEFT JOIN sandbox_credentials r ON r.account_id = q.released_by"""


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise MaterialError(400, "Use YYYY-MM-DD dates")


def diary_entry_id(workspace, project, diary_date):
    """The stable UUID of one diary day in migration 010's immutable day identity.

    Migration 011 derives the same value in its generated ``diary_entry_id``
    column; this Python mirror lets callers verify the pin without trusting the
    row. ``UUID(..., version=3)`` sets the RFC-4122 version and variant bits,
    exactly like the SQL expression's ``'3'`` and ``89ab...`` translation.
    """
    name = f"{DIARY_ENTRY_NAMESPACE}{workspace}/{project}/{(diary_date - date(1, 1, 1)).days}"
    return UUID(bytes=md5(name.encode("utf-8")).digest(), version=3)


def _revision(value):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise MaterialError(400, "Invalid diary revision")
    return value


def _quantity(value, *, positive):
    if not isinstance(value, str) or not QUANTITY.fullmatch(value):
        raise MaterialError(400, "Invalid installed quantity")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, "Invalid installed quantity") from error
    if parsed > Decimal("999999999.999") or (parsed <= 0 if positive else parsed < 0):
        raise MaterialError(400, "Invalid installed quantity")
    return parsed


def _evidence(value):
    if not isinstance(value, list) or len(value) > MAX_EVIDENCE:
        raise MaterialError(400, "Invalid evidence references")
    return [_short(item, 300) for item in value]


def _expect(record, fields, message):
    if set(record) != fields:
        raise MaterialError(400, message)


def _parse_record(record):
    _expect(record, {"action", "key", "diary_date", "diary_revision", "quantity", "unit",
                     "crew", "location", "evidence"}, "Invalid measurement fields")
    unit = record["unit"]
    if unit not in UNITS:
        raise MaterialError(400, "Invalid measurement unit")
    return {
        "diary_date": _date(record["diary_date"]),
        "diary_revision": _revision(record["diary_revision"]),
        "quantity": _quantity(record["quantity"], positive=True),
        "unit": unit,
        "crew": _short(record["crew"], 100),
        "location": _short(record["location"], 150),
        "evidence": _evidence(record["evidence"]),
    }


def _parse_correct(record):
    _expect(record, {"action", "key", "measurement_id", "expected_version", "quantity",
                     "evidence", "reason"}, "Invalid correction fields")
    measurement = identifier(record["measurement_id"])
    version = record["expected_version"]
    if type(version) is not int or not 1 <= version <= MAX_VERSION:
        raise MaterialError(400, "Invalid measurement version")
    return {
        "measurement_id": measurement,
        "expected_version": version,
        "quantity": _quantity(record["quantity"], positive=False),
        "evidence": _evidence(record["evidence"]),
        "reason": _short(record["reason"], 1000),
    }


def _parse_release(record):
    _expect(record, {"action", "key", "measurement_id", "expected_version", "diary_revision",
                     "diary_approval_version", "note"}, "Invalid release fields")
    measurement = identifier(record["measurement_id"])
    version = record["expected_version"]
    if type(version) is not int or not 1 <= version <= MAX_VERSION:
        raise MaterialError(400, "Invalid measurement version")
    approval = record["diary_approval_version"]
    if type(approval) is not int or not 1 <= approval <= MAX_VERSION:
        raise MaterialError(400, "Invalid diary approval version")
    note = record["note"]
    return {
        "measurement_id": measurement,
        "expected_version": version,
        "diary_revision": _revision(record["diary_revision"]),
        "diary_approval_version": approval,
        "reason": None if note is None else _short(note, 1000),
    }


def _authorize(db, scope, *, manager=False, session_hash=None):
    # Same lock order as the other slices: session row, then membership row,
    # then a fresh-clock session recheck after any blocking wait.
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
    not soften this check.
    """
    if actor in forbidden:
        raise MaterialError(403, message)


def _receipt(db, scope, key):
    return db.execute(f"""SELECT {RECEIPT}, fingerprint FROM quantity_events
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _event_version(db, project, measurement):
    row = db.execute("""SELECT coalesce(max(event_version), 0) + 1 AS version FROM quantity_events
        WHERE workspace_id=%s AND project_id=%s AND measurement_id=%s""",
                     (*project, measurement)).fetchone()
    return row["version"]


def _event(db, scope, project, measurement, version, event_version, action, previous, state,
           key, fingerprint, reason=None):
    return db.execute(f"""INSERT INTO quantity_events (workspace_id, project_id, measurement_id,
        event_version, measurement_version, action, previous_state, state, actor_id, reason,
        command_key, fingerprint) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING {RECEIPT}""",
                      (*project, measurement, event_version, version, action, previous, state,
                       scope.actor, reason, key, fingerprint)).fetchone()


def _head(db, project, measurement):
    return db.execute("""SELECT id, version, state, author_id, recorded_by, diary_date,
        diary_revision, diary_entry_id, diary_approval_version,
        boq_version, boq_item_id, unit, quantity::text AS quantity, direction, crew, location,
        evidence, uom_matches, released_by FROM quantity_measurements
        WHERE workspace_id=%s AND project_id=%s AND id=%s
        ORDER BY version DESC LIMIT 1 FOR UPDATE""", (*project, measurement)).fetchone()


def _record(db, scope, project, data, key, fingerprint):
    entry = db.execute("""SELECT boq_version, boq_item_id FROM diary_revisions
        WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND revision=%s""",
                       (*project, data["diary_date"], data["diary_revision"])).fetchone()
    if entry is None:
        raise MaterialError(404, "Unknown diary revision")
    line = db.execute("""SELECT unit FROM boq_lines
        WHERE workspace_id=%s AND project_id=%s AND version=%s AND work_item_id=%s""",
                      (*project, entry["boq_version"], entry["boq_item_id"])).fetchone()
    if line is None or line["unit"] == "":
        raise MaterialError(409, "Diary revision is not pinned to a measured BoQ line")
    measurement = uuid4()
    db.execute("""INSERT INTO quantity_measurements (workspace_id, project_id, id, version,
        diary_date, diary_revision, boq_version, boq_item_id, unit, quantity, direction, crew,
        location, evidence, state, uom_matches, author_id, recorded_by)
        VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,'installed',%s,%s,%s,'draft',%s,%s,%s)""",
               (*project, measurement, data["diary_date"], data["diary_revision"],
                entry["boq_version"], entry["boq_item_id"], data["unit"],
                str(data["quantity"]), data["crew"], data["location"], data["evidence"],
                data["unit"] == line["unit"], scope.actor, scope.actor))
    return _event(db, scope, project, measurement, 1, 1, "record", None, "draft",
                  key, fingerprint)


def _revise(db, scope, project, data, key, fingerprint, *, release):
    if release:
        # Shared with certification: one measurement lock serializes a release
        # against every basis-affecting write, so a first allocation cannot read
        # an older release and commit after this correction (S5-001 review D1).
        # A pending cross-ID replacement additionally locks both measurement
        # identities in one deterministic order before the successor is released.
        pending = db.execute("""SELECT predecessor_measurement_id FROM measurement_replacements
            WHERE workspace_id=%s AND project_id=%s AND successor_measurement_id=%s
              AND committed_at IS NULL""",
                             (*project, data["measurement_id"])).fetchone()
        locks = ({data["measurement_id"], pending["predecessor_measurement_id"]}
                 if pending else {data["measurement_id"]})
        for measurement in sorted(locks, key=str):
            lock_measurement(db, project, measurement)
    head = _head(db, project, data["measurement_id"])
    if head is None:
        raise MaterialError(404, "Unknown measurement")
    if head["version"] != data["expected_version"]:
        # Stale command prepared against an older version: no event, no receipt.
        raise MaterialError(409, "Measurement changed; reload before retry")

    if not release:
        if head["state"] != "released":
            raise MaterialError(409, "Only a released measurement version can be corrected")
        version = head["version"] + 1
        db.execute("""INSERT INTO quantity_measurements (workspace_id, project_id, id, version,
            diary_date, diary_revision, boq_version, boq_item_id, unit, quantity, direction,
            crew, location, evidence, state, uom_matches, author_id, recorded_by, reason,
            supersedes_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'installed',%s,%s,%s,'draft',%s,%s,%s,%s,%s)""",
                   (*project, head["id"], version, head["diary_date"], head["diary_revision"],
                    head["boq_version"], head["boq_item_id"], head["unit"],
                    str(data["quantity"]), head["crew"], head["location"], data["evidence"],
                    head["uom_matches"], head["author_id"], scope.actor, data["reason"],
                    head["version"]))
        return _event(db, scope, project, head["id"], version,
                      _event_version(db, project, head["id"]), "correct", "released", "draft",
                      key, fingerprint, data["reason"])

    if head["state"] != "draft":
        raise MaterialError(409, "Measurement version is not a pending draft")
    if head["diary_revision"] != data["diary_revision"]:
        raise MaterialError(409, "Measurement changed; reload before retry")
    if not head["uom_matches"]:
        raise MaterialError(409, "Measurement unit does not match the pinned BoQ line; held")
    if not head["evidence"]:
        raise MaterialError(400, "Release requires evidence references")
    # OD-5 (production-decisions §1): the releaser of the exact head version N
    # must differ from everyone who recorded/corrected into version N.
    # ``recorded_by`` is that writer (the v1 recorder for N=1, the corrector
    # for N>1); ``author_id`` is the immutable original recorder carried to
    # every version by the correction trigger (011), so both are ineligible.
    # This runs after authorization and the receipt lookup in ``change`` (an
    # exact committed retry returns its original receipt first) and before
    # any write, so a denial leaves no state change, event or receipt.
    _assert_distinct_actor(
        scope.actor, (head["author_id"], head["recorded_by"]),
        "The author or writer of this measurement version cannot release it")
    # Pin the exact approving diary event of the exact pinned revision. Existence
    # of *some* approval for the date/revision is not enough: the decision must be
    # an approve event at the stated version and must still be the current one.
    approved = db.execute("""SELECT 1 FROM diary_events e
        JOIN diary_days d ON (d.workspace_id, d.project_id, d.diary_date)
                           = (e.workspace_id, e.project_id, e.diary_date)
        WHERE e.workspace_id=%s AND e.project_id=%s AND e.diary_date=%s
          AND e.version=%s AND e.revision=%s AND e.action='approve'
          AND d.state='approved' AND d.version=e.version""",
                          (*project, head["diary_date"], data["diary_approval_version"],
                           head["diary_revision"])).fetchone()
    if approved is None:
        raise MaterialError(409, "Pinned diary approval is not current for this revision")
    if head["version"] > 1:
        updated = db.execute("""UPDATE quantity_measurements SET state='superseded'
            WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s AND state='released'""",
                             (*project, head["id"], head["version"] - 1)).rowcount
        if updated != 1:
            raise MaterialError(409, "Measurement changed; reload before retry")
    updated = db.execute("""UPDATE quantity_measurements
        SET state='released', released_by=%s, released_at=clock_timestamp(),
            diary_approval_version=%s
        WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=%s AND state='draft'
        RETURNING released_at""",
                         (scope.actor, data["diary_approval_version"], *project, head["id"],
                          head["version"]))
    row = updated.fetchone()
    if updated.rowcount != 1:
        raise MaterialError(409, "Measurement changed; reload before retry")
    if release:
        # One atomic transition: the successor release and the explicit
        # predecessor supersession commit (or roll back) together. Stamping the
        # transition with the successor's exact release time makes an as-of
        # cutoff switch both projections at one instant: no overlap and no gap
        # at the commit boundary.
        commit_succession(db, project, head["id"], head["version"],
                          released_at=row["released_at"])
    return _event(db, scope, project, head["id"], head["version"],
                  _event_version(db, project, head["id"]), "release", "draft", "released",
                  key, fingerprint, data["reason"])


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid quantity command")
    action = record.get("action")
    if action == "record":
        data = _parse_record(record)
    elif action == "correct":
        data = _parse_correct(record)
    elif action == "release":
        data = _parse_release(record)
    else:
        raise MaterialError(400, "Unknown quantity action")
    key = identifier(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()

    project = (scope.workspace, scope.project)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        _authorize(db, scope, manager=action in ("correct", "release"), session_hash=session_hash)
        # Serialize one command key across retries: the receipt namespace is the
        # only resource a first create and its replay can share without a row.
        db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
            current_schema() || '/quantity/' || %s, 4711))""",
                   (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
        if session_hash is not None:
            _session(db, scope, session_hash)
        if receipt := _receipt(db, scope, key):
            if receipt.pop("fingerprint") != fingerprint:
                raise MaterialError(409, "Quantity command key reused")
            return receipt
        if action == "record":
            return _record(db, scope, project, data, key, fingerprint)
        return _revise(db, scope, project, data, key, fingerprint, release=action == "release")


def _quantity_rows(rows):
    for row in rows:
        if row.get("quantity") is not None:
            row["quantity"] = format(Decimal(row["quantity"]), ".3f")
        if row.get("installed_quantity") is not None:
            row["installed_quantity"] = format(Decimal(row["installed_quantity"]), ".3f")
    return rows


def _diary_read(db, scope, project, day, revision, limit, after):
    if revision is None:
        current = db.execute("""SELECT revision FROM diary_days
            WHERE workspace_id=%s AND project_id=%s AND diary_date=%s""", (*project, day)).fetchone()
        if current is None:
            raise MaterialError(404, "Unknown diary day")
        revision = current["revision"]
    context = db.execute("""SELECT r.diary_revision, b.version AS boq_version, b.work_item_id AS boq_item_id,
            b.unit AS boq_unit, w.code AS boq_code, b.name AS boq_name
        FROM (SELECT %s::integer AS diary_revision) r
        LEFT JOIN LATERAL (
            SELECT dr.boq_version, dr.boq_item_id FROM diary_revisions dr
            WHERE dr.workspace_id=%s AND dr.project_id=%s AND dr.diary_date=%s AND dr.revision=r.diary_revision
        ) p ON true
        LEFT JOIN boq_lines b ON (b.workspace_id, b.project_id, b.version, b.work_item_id)
                              = (%s, %s, p.boq_version, p.boq_item_id)
        LEFT JOIN boq_work_items w ON (w.workspace_id, w.project_id, w.id)
                                   = (b.workspace_id, b.project_id, b.work_item_id)""",
                          (revision, *project, day, *project)).fetchone()
    if context is None or context["boq_unit"] is None:
        raise MaterialError(404, "Unknown diary revision")
    bound, params = "", (*project, day)
    if after is not None:
        bound, params = " AND (q.id, q.version) > (%s, %s)", (*params, *after)
    rows = db.execute(f"SELECT {SELECT}{JOINS} WHERE q.workspace_id=%s AND q.project_id=%s"
                      f" AND q.diary_date=%s{bound} ORDER BY q.id, q.version LIMIT %s",
                      (*params, limit + 1)).fetchall()
    items = _quantity_rows(rows[:limit])
    return {"diary_date": day, "diary_revision": revision,
            "boq_version": context["boq_version"], "boq_item_id": context["boq_item_id"],
            "boq_unit": context["boq_unit"], "boq_code": context["boq_code"],
            "boq_name": context["boq_name"], "items": items,
            "after": (rows[limit - 1]["measurement_id"], rows[limit - 1]["version"])
            if len(rows) > limit else None}


def _baseline_read(db, project, version, limit, after, as_of=None):
    baseline = db.execute("""SELECT version, row_count FROM boq_baselines
        WHERE workspace_id=%s AND project_id=%s AND version=%s""",
                          (*project, version)).fetchone()
    if baseline is None:
        raise MaterialError(404, "Unknown BoQ baseline")
    rows = db.execute(f"""SELECT l.position, l.work_item_id, w.code, l.name,
            nullif(l.unit, '') AS unit, l.quantity::text AS quantity,
            COALESCE((SELECT sum(q.quantity) FROM quantity_measurements q
                WHERE q.workspace_id=l.workspace_id AND q.project_id=l.project_id
                  AND q.boq_version=l.version AND q.boq_item_id=l.work_item_id
                  AND q.unit=l.unit AND q.direction='installed' AND q.state='released'
                  AND {released_at_or_before_nullable('q')}), 0)::text
                AS installed_quantity
        FROM boq_lines l JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id) = (l.workspace_id, l.project_id, l.work_item_id)
        WHERE l.workspace_id=%s AND l.project_id=%s AND l.version=%s AND l.position > %s
        ORDER BY l.position LIMIT %s""",
                      (as_of, as_of, as_of, as_of,
                       *project, version, after or 0, limit + 1)).fetchall()
    items = _quantity_rows(rows[:limit])
    return {"baseline": baseline, "items": items,
            "as_of": None if as_of is None else as_of.isoformat(),
            "after": rows[limit - 1]["position"] if len(rows) > limit else None}


def _measurement_read(db, project, measurement, limit, after):
    rows = db.execute(f"SELECT {SELECT}{JOINS} WHERE q.workspace_id=%s AND q.project_id=%s"
                      f" AND q.id=%s AND q.version > %s ORDER BY q.version LIMIT %s",
                      (*project, measurement, after or 0, limit + 1)).fetchall()
    if not rows:
        raise MaterialError(404, "Unknown measurement")
    events = db.execute("""SELECT e.event_version, e.measurement_version, e.action, e.previous_state,
            e.state, e.reason, e.occurred_at, COALESCE(c.display_name, 'Tài khoản cũ') AS actor
        FROM quantity_events e LEFT JOIN sandbox_credentials c ON c.account_id=e.actor_id
        WHERE e.workspace_id=%s AND e.project_id=%s AND e.measurement_id=%s
        ORDER BY e.event_version DESC LIMIT 21""", (*project, measurement)).fetchall()
    items = _quantity_rows(rows[:limit])
    return {"measurement_id": measurement, "items": items,
            "after": rows[limit - 1]["version"] if len(rows) > limit else None,
            "events": events[:20], "history_truncated": len(events) > 20}


def read(db, scope, *, diary_date=None, version=None, measurement_id=None, limit=50, after=None,
         revision=None, as_of=None, session_hash=None):
    selectors = [value is not None for value in (diary_date, version, measurement_id)]
    if selectors.count(True) != 1:
        raise MaterialError(400, "Select one quantity view")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise MaterialError(400, "Invalid quantity page")
    if as_of is not None:
        if isinstance(as_of, str):
            try:
                as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
            except ValueError as error:
                raise MaterialError(400, "Use an ISO-8601 UTC cutoff") from error
        if not isinstance(as_of, datetime) or as_of.tzinfo is None:
            raise MaterialError(400, "Use an ISO-8601 UTC cutoff")
        as_of = as_of.astimezone(timezone.utc)
    if version is not None and (type(version) is not int or not 1 <= version <= MAX_VERSION):
        raise MaterialError(400, "Invalid BoQ baseline version")
    if diary_date is not None:
        diary_date = _date(diary_date)
    if measurement_id is not None and not isinstance(measurement_id, UUID):
        measurement_id = identifier(measurement_id)
    if revision is not None:
        revision = _revision(revision)
    if as_of is not None and version is None:
        raise MaterialError(400, "Use as_of with a BoQ baseline view")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        result = {"role": role, "project_name": project_name}
        if diary_date is not None:
            return {**result, **_diary_read(db, scope, project, diary_date, revision, limit, after)}
        if version is not None:
            return {**result, **_baseline_read(db, project, version, limit, after, as_of)}
        return {**result, **_measurement_read(db, project, measurement_id, limit, after)}


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, key)
        if receipt is None:
            raise MaterialError(404, "Unknown quantity command")
        receipt.pop("fingerprint")
        return receipt
