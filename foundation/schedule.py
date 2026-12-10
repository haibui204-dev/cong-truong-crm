"""Project schedules anchored to published BoQ versions, with date-only revisions."""
from collections import defaultdict, deque
from datetime import date
from hashlib import sha256
import json

from psycopg.types.json import Jsonb

from . import boq
from .material_requests import MaterialError, _membership, _session, _short
from .tasks import identifier


MAX_ITEMS = 100
MAX_PREDECESSORS = 10
MAX_REVISION = 2**31 - 1
MAX_BODY = 256 * 1024
DATE_FIELDS = {"id", "start_on", "finish_on"}
BASELINE_FIELDS = DATE_FIELDS | {"title", "kind", "boq_item_id", "predecessor_ids"}
RECEIPT = "revision, boq_version, created_at, actor_id"


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise MaterialError(400, "Use YYYY-MM-DD dates")


def _parse_items(source, baseline):
    if not isinstance(source, list) or not 1 <= len(source) <= MAX_ITEMS:
        raise MaterialError(400, "Invalid schedule item count")
    dates, definitions = {}, []
    fields = BASELINE_FIELDS if baseline else DATE_FIELDS
    for item in source:
        if not isinstance(item, dict) or set(item) != fields:
            raise MaterialError(400, "Invalid schedule item fields")
        item_id = identifier(item["id"])
        start, finish = _date(item["start_on"]), _date(item["finish_on"])
        if item_id in dates or start > finish:
            raise MaterialError(400, "Duplicate schedule item or reversed dates")
        dates[item_id] = (start, finish)
        if baseline:
            if item["kind"] not in ("task", "milestone"):
                raise MaterialError(400, "Invalid schedule item kind")
            predecessors = item["predecessor_ids"]
            if not isinstance(predecessors, list) or len(predecessors) > MAX_PREDECESSORS:
                raise MaterialError(400, "Invalid schedule predecessor count")
            work_item = item["boq_item_id"]
            definitions.append({"id": item_id, "title": _short(item["title"], 150), "kind": item["kind"],
                                "boq_item_id": identifier(work_item) if work_item is not None else None,
                                "predecessor_ids": [identifier(value) for value in predecessors]})
    return dates, definitions


def _validate_graph(items):
    remaining = {item["id"]: len(item["predecessor_ids"]) for item in items}
    successors = defaultdict(list)
    for item in items:
        item_id, predecessors = item["id"], item["predecessor_ids"]
        if len(set(predecessors)) != len(predecessors) or item_id in predecessors:
            raise MaterialError(400, "Duplicate or self-referencing predecessor")
        for predecessor in predecessors:
            if predecessor not in remaining:
                raise MaterialError(400, "Unknown schedule predecessor")
            successors[predecessor].append(item_id)

    ready = deque(item for item, count in remaining.items() if count == 0)
    visited = 0
    while ready:
        visited += 1
        for successor in successors[ready.popleft()]:
            remaining[successor] -= 1
            if remaining[successor] == 0:
                ready.append(successor)
    if visited != len(items):
        raise MaterialError(400, "Schedule dependency cycle")


def _validate_dates(dates, items):
    if dates.keys() != {item["id"] for item in items}:
        raise MaterialError(400, "Revision must include every baseline schedule item")
    for item in items:
        start, finish = dates[item["id"]]
        if item["kind"] == "milestone" and start != finish:
            raise MaterialError(400, "Use one date for a milestone")
        if any(dates[predecessor][1] > start for predecessor in item["predecessor_ids"]):
            raise MaterialError(400, "A predecessor finishes after its successor starts")


def _authorize(db, scope, *, manager=False, session_hash=None):
    # Lock and revalidate the authenticated session around the membership row
    # lock (Slice A ordering), so a logout, rotation, expiry or disabled
    # credential racing a lock wait denies before any receipt or row returns.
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


def _current(db, project):
    return db.execute(f"""SELECT {RECEIPT} FROM schedule_revisions
        WHERE workspace_id=%s AND project_id=%s ORDER BY revision DESC LIMIT 1""", project).fetchone()


def _receipt(db, scope, key):
    return db.execute(f"""SELECT {RECEIPT}, fingerprint FROM schedule_revisions
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _definitions(db, project):
    return db.execute("""SELECT i.id, i.title, i.kind, i.boq_item_id, b.code AS boq_code,
        ARRAY(SELECT e.predecessor_id FROM schedule_dependencies e
              WHERE (e.workspace_id,e.project_id,e.item_id)=(i.workspace_id,i.project_id,i.id)
              ORDER BY e.position) AS predecessor_ids
        FROM schedule_items i LEFT JOIN boq_work_items b
        ON (b.workspace_id,b.project_id,b.id)=(i.workspace_id,i.project_id,i.boq_item_id)
        WHERE i.workspace_id=%s AND i.project_id=%s ORDER BY i.position""", project).fetchall()


def _validate_boq(db, project, version, items):
    if not db.execute("""SELECT 1 FROM boq_baselines WHERE workspace_id=%s AND project_id=%s AND version=%s""",
                      (*project, version)).fetchone():
        raise MaterialError(400, "Select a published project BoQ version")
    linked = {item["boq_item_id"] for item in items if item["boq_item_id"] is not None}
    if linked:
        rows = db.execute("""SELECT work_item_id FROM boq_lines
            WHERE workspace_id=%s AND project_id=%s AND version=%s AND work_item_id=ANY(%s)""",
                          (*project, version, list(linked))).fetchall()
        if len(rows) != len(linked):
            raise MaterialError(400, "Linked work item is absent from the selected BoQ version")


def _store_definitions(db, project, boq_version, items):
    definitions, dependencies = [], []
    for position, item in enumerate(items, 1):
        item_id = str(item["id"])
        predecessor_count = len(item["predecessor_ids"])
        definitions.append({"id": item_id, "position": position, "title": item["title"], "kind": item["kind"],
                            "boq_item_id": str(item["boq_item_id"]) if item["boq_item_id"] else None,
                            "predecessor_count": predecessor_count})
        dependencies.extend({"item_id": item_id, "position": edge_position, "predecessor_count": predecessor_count,
                             "predecessor_id": str(predecessor)}
                            for edge_position, predecessor in enumerate(item["predecessor_ids"], 1))
    db.execute("""INSERT INTO schedule_items (workspace_id, project_id, id, position, boq_version,
        item_count, title, kind, boq_item_id, predecessor_count)
        SELECT %s, %s, i.id, i.position, %s, %s, i.title, i.kind, i.boq_item_id, i.predecessor_count
        FROM jsonb_to_recordset(%s) AS i(id uuid, position smallint, title text, kind text,
                                       boq_item_id uuid, predecessor_count smallint)""",
               (*project, boq_version, len(items), Jsonb(definitions)))
    if dependencies:
        db.execute("""INSERT INTO schedule_dependencies (workspace_id, project_id, item_id, position,
            predecessor_count, predecessor_id)
            SELECT %s, %s, e.item_id, e.position, e.predecessor_count, e.predecessor_id
            FROM jsonb_to_recordset(%s) AS e(item_id uuid, position smallint, predecessor_count smallint,
                                            predecessor_id uuid)""", (*project, Jsonb(dependencies)))


def _store_dates(db, project, revision, dates):
    rows = [{"item_id": str(item_id), "start_on": start.isoformat(), "finish_on": finish.isoformat()}
            for item_id, (start, finish) in dates.items()]
    db.execute("""INSERT INTO schedule_dates (workspace_id, project_id, revision, item_id, start_on, finish_on)
        SELECT %s, %s, %s, d.item_id, d.start_on, d.finish_on
        FROM jsonb_to_recordset(%s) AS d(item_id uuid, start_on date, finish_on date)""",
               (*project, revision, Jsonb(rows)))


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid schedule command")
    base_revision = record.get("base_revision")
    if type(base_revision) is not int or not 0 <= base_revision <= MAX_REVISION:
        raise MaterialError(400, "Invalid schedule base revision")
    baseline = base_revision == 0
    fields = {"key", "base_revision", "items"}
    if set(record) != (fields | {"boq_version"} if baseline else fields):
        raise MaterialError(400, "Invalid schedule command fields")
    key = identifier(record["key"])
    boq_version = record.get("boq_version")
    if baseline and (type(boq_version) is not int or not 1 <= boq_version <= boq.MAX_VERSION):
        raise MaterialError(400, "Invalid published BoQ version")
    dates, items = _parse_items(record["items"], baseline)
    if baseline:
        _validate_graph(items)
        _validate_dates(dates, items)
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()

    project = (scope.workspace, scope.project)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        _authorize(db, scope, manager=True, session_hash=session_hash)
        # Serializes schedule publications for a project, including its first baseline.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || '/' || %s, 4708))",
                   (f"{scope.workspace}/{scope.project}",))
        if session_hash is not None:
            # The advisory wait is blocking: a session revoked while this
            # writer waited must deny before a receipt replay or write.
            _session(db, scope, session_hash)
        if receipt := _receipt(db, scope, key):
            if receipt.pop("fingerprint") != fingerprint:
                raise MaterialError(409, "Schedule command key reused")
            return receipt
        current = _current(db, project)
        if (current["revision"] if current else 0) != base_revision or base_revision == MAX_REVISION:
            raise MaterialError(409, "Schedule changed")
        if baseline:
            _validate_boq(db, project, boq_version, items)
        else:
            boq_version = current["boq_version"]
            _validate_dates(dates, _definitions(db, project))

        revision = base_revision + 1
        receipt = db.execute(f"""INSERT INTO schedule_revisions (workspace_id, project_id, revision,
            previous_revision, boq_version, item_count, actor_id, command_key, fingerprint)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {RECEIPT}""",
                             (*project, revision, base_revision or None, boq_version, len(dates),
                              scope.actor, key, fingerprint)).fetchone()
        if baseline:
            _store_definitions(db, project, boq_version, items)
        _store_dates(db, project, revision, dates)
    return receipt


def read(db, scope, revision=None, session_hash=None):
    if revision is not None and (type(revision) is not int or not 1 <= revision <= MAX_REVISION):
        raise MaterialError(400, "Invalid schedule revision")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s", project).fetchone()["name"]
        current = _current(db, project)
        current_revision = current["revision"] if current else 0
        if revision is not None and revision > current_revision:
            raise MaterialError(404, "Unknown schedule revision")
        result = {"role": role, "project_name": project_name, "current_revision": current_revision,
                  "current_boq_version": boq._latest(db, project), "items": []}
        selected = current
        if revision is not None and revision != current_revision:
            selected = db.execute(f"""SELECT {RECEIPT} FROM schedule_revisions
                WHERE workspace_id=%s AND project_id=%s AND revision=%s""", (*project, revision)).fetchone()
        if selected is None:
            return {**result, "revision": None, "boq_version": None, "created_at": None, "actor_id": None}

        result.update(selected)
        items = _definitions(db, project)
        comparison = db.execute("""SELECT actual.item_id, baseline.start_on AS baseline_start_on,
            baseline.finish_on AS baseline_finish_on, actual.start_on, actual.finish_on,
            actual.start_on-baseline.start_on AS start_delta_days,
            actual.finish_on-baseline.finish_on AS finish_delta_days
            FROM schedule_dates actual JOIN schedule_dates baseline
            ON (baseline.workspace_id,baseline.project_id,baseline.item_id)=
               (actual.workspace_id,actual.project_id,actual.item_id) AND baseline.revision=1
            WHERE actual.workspace_id=%s AND actual.project_id=%s AND actual.revision=%s""",
                                (*project, selected["revision"])).fetchall()
        by_id = {row.pop("item_id"): row for row in comparison}
        result["items"] = [{**item, **by_id[item["id"]]} for item in items]
    return result


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, manager=True, session_hash=session_hash)
        receipt = _receipt(db, scope, key)
        if receipt is None:
            raise MaterialError(404, "Unknown schedule command")
        receipt.pop("fingerprint")
        return receipt
