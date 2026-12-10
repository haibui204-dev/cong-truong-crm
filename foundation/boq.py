"""Bounded work breakdown imports and immutable project BoQ baselines."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .material_requests import MaterialError, _membership, _session, _short


MAX_ROWS = 200
MAX_BODY = 256 * 1024
MAX_DEPTH = 16
MAX_VERSION = 2**31 - 1
ROW_FIELDS = {"code", "parent_code", "name", "unit", "quantity", "rate_vnd"}
UNITS = {"m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls"}
CODE = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,31}")
QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?")
RATE = re.compile(r"0|[1-9][0-9]{0,14}")
SUMMARY = "version, previous_version, row_count, total_vnd::text AS total_vnd, imported_at, actor_id"


class RowErrors(MaterialError):
    def __init__(self, errors):
        super().__init__(400, "Invalid BoQ rows")
        self.errors = [{"row": row, "field": field, "code": code} for row, field, code in sorted(errors)]


@dataclass(frozen=True)
class Row:
    position: int
    code: str | None
    parent_code: str | None
    name: str | None
    unit: str | None
    quantity: Decimal | None
    rate_vnd: int | None

    @property
    def amount_vnd(self):
        if self.quantity is None:
            return 0
        # Quantities have at most three fractional digits. Round each product half up to VND.
        return (int(self.quantity * 1000) * self.rate_vnd + 500) // 1000


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _parse_row(position, source, errors):
    if not isinstance(source, dict) or set(source) != ROW_FIELDS:
        errors.append((position, "row", "row_shape"))
        return None

    code, parent = source["code"], source["parent_code"]
    if not _matches(CODE, code):
        errors.append((position, "code", "invalid_code"))
        code = None
    if parent != "" and not _matches(CODE, parent):
        errors.append((position, "parent_code", "invalid_parent"))
        parent = None
    try:
        name = _short(source["name"], 150)
    except MaterialError:
        errors.append((position, "name", "invalid_name"))
        name = None

    unit, quantity, rate = (source[field] for field in ("unit", "quantity", "rate_vnd"))
    if unit == quantity == rate == "":
        return Row(position, code, parent or None, name, unit, None, None)
    if not isinstance(unit, str) or unit not in UNITS:
        errors.append((position, "unit", "invalid_unit"))
        unit = None
    quantity = Decimal(quantity) if _matches(QUANTITY, quantity) else None
    if quantity is None or quantity == 0:
        errors.append((position, "quantity", "invalid_quantity"))
    rate = int(rate) if _matches(RATE, rate) else None
    if rate is None:
        errors.append((position, "rate_vnd", "invalid_rate"))
    return Row(position, code, parent or None, name, unit, quantity, rate)


def _check_hierarchy(rows, errors):
    by_code = {}
    duplicate = set()
    for row in rows:
        if row.code is None:
            continue
        first = by_code.setdefault(row.code, row)
        if first is not row:
            if row.code not in duplicate:
                errors.append((first.position, "code", "duplicate_code"))
            duplicate.add(row.code)
            errors.append((row.position, "code", "duplicate_code"))

    cycles = set()
    for row in by_code.values():
        if row.parent_code and row.parent_code not in by_code:
            errors.append((row.position, "parent_code", "missing_parent"))
        parent = by_code.get(row.parent_code)
        if parent and parent.code not in duplicate and parent.unit in UNITS:
            errors.append((row.position, "parent_code", "parent_not_group"))

        chain = {}
        node = row
        while node and node.code not in duplicate:
            if node.code in chain:
                cycles.update(code for code, depth in chain.items() if depth >= chain[node.code])
                break
            chain[node.code] = len(chain)
            if node.parent_code is None and len(chain) > MAX_DEPTH:
                errors.append((row.position, "parent_code", "depth_limit"))
            node = by_code.get(node.parent_code)
    errors.extend((by_code[code].position, "parent_code", "cycle") for code in cycles)


def _parse_rows(source):
    if not isinstance(source, list):
        return [], [(0, "rows", "row_shape")]
    if not 1 <= len(source) <= MAX_ROWS:
        return [], [(0, "rows", "row_limit")]
    rows, errors = [], []
    for position, data in enumerate(source, 1):
        row = _parse_row(position, data, errors)
        if row is not None:
            rows.append(row)
    _check_hierarchy(rows, errors)
    if not errors and all(row.unit == "" for row in rows):
        errors.append((0, "rows", "missing_line"))
    return rows, errors


def _authorize(db, scope, *, manager=False, session_hash=None):
    # Lock the authenticated session row before the membership row (the same
    # order Slice A uses), then revalidate the session with a fresh
    # clock_timestamp() after the membership/advisory waits. A logout,
    # rotation, expiry or disabled credential committing during a lock wait
    # must deny before any receipt or row is returned or written.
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


def _latest(db, project):
    row = db.execute("""SELECT version FROM boq_baselines WHERE workspace_id=%s AND project_id=%s
        ORDER BY version DESC LIMIT 1""", project).fetchone()
    return row["version"] if row else 0


def _receipt(db, scope, key):
    return db.execute(f"""SELECT {SUMMARY}, fingerprint FROM boq_baselines
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _known_items(db, project, rows):
    existing = db.execute("""SELECT code, id, unit FROM boq_work_items
        WHERE workspace_id=%s AND project_id=%s AND code=ANY(%s)""",
                          (*project, [row.code for row in rows])).fetchall()
    by_code = {row["code"]: row for row in existing}
    _check_known_units(by_code, rows)
    return by_code


def _check_known_units(by_code, rows):
    errors = [(row.position, "unit", "unit_changed") for row in rows
              if row.code in by_code and by_code[row.code]["unit"] != row.unit]
    if errors:
        raise RowErrors(errors)


def _preview_inputs(db, project, rows):
    """Read the accepted base version and known item units from one snapshot.

    A preview reads two domain inputs: the latest baseline version and the
    units already fixed for known item codes. In READ COMMITTED each statement
    takes a fresh snapshot, so two separate reads could straddle a concurrent
    same-project import and validate units of items absent from the base
    version the preview accepted (a spurious unit_changed). One statement
    returns both inputs; callers still compare the base version before
    reporting unit errors.
    """
    latest = db.execute("""WITH latest AS (
            SELECT version FROM boq_baselines
            WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC LIMIT 1)
        SELECT COALESCE(l.version, 0) AS latest, w.code, w.id, w.unit
        FROM (VALUES (1)) AS one(x)
        LEFT JOIN latest l ON true
        LEFT JOIN boq_work_items w
          ON w.workspace_id=%s AND w.project_id=%s AND w.code=ANY(%s)""",
                        (*project, *project, [row.code for row in rows])).fetchall()
    return latest[0]["latest"], {row["code"]: row for row in latest if row["code"] is not None}


def _store(db, scope, project, key, fingerprint, base_version, rows, known, total):
    version = base_version + 1
    new_items = [{"id": str(uuid4()), "code": row.code, "unit": row.unit}
                 for row in rows if row.code not in known]
    if new_items:
        db.execute("""INSERT INTO boq_work_items (workspace_id, project_id, id, code, unit)
            SELECT %s, %s, i.id, i.code, i.unit
            FROM jsonb_to_recordset(%s) AS i(id uuid, code text, unit text)""", (*project, Jsonb(new_items)))
    ids = {code: str(item["id"]) for code, item in known.items()}
    ids.update((item["code"], item["id"]) for item in new_items)
    data = [{"position": row.position, "work_item_id": ids[row.code], "parent_id": ids.get(row.parent_code),
             "name": row.name, "unit": row.unit, "quantity": str(row.quantity) if row.quantity else None,
             "rate_vnd": row.rate_vnd} for row in rows]
    db.execute("""INSERT INTO boq_lines (workspace_id, project_id, version, row_count, position,
        work_item_id, parent_id, name, unit, quantity, rate_vnd)
        SELECT %s, %s, %s, %s, i.position, i.work_item_id, i.parent_id, i.name, i.unit, i.quantity, i.rate_vnd
        FROM jsonb_to_recordset(%s) AS i(position smallint, work_item_id uuid, parent_id uuid,
                                       name text, unit text, quantity numeric, rate_vnd numeric)""",
               (*project, version, len(rows), Jsonb(data)))
    return db.execute(f"""INSERT INTO boq_baselines (workspace_id, project_id, version, previous_version,
        row_count, total_vnd, actor_id, command_key, fingerprint) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING {SUMMARY}""", (*project, version, base_version or None, len(rows), total,
                                 scope.actor, key, fingerprint)).fetchone()


def change(db, scope, record, *, preview=False, session_hash=None):
    expected = {"base_version", "rows"} if preview else {"key", "base_version", "rows"}
    if set(record) != expected:
        raise MaterialError(400, "Invalid BoQ import fields")
    base_version, key = record["base_version"], record.get("key")
    if type(base_version) is not int or not 0 <= base_version <= MAX_VERSION or (
            not preview and not isinstance(key, UUID)):
        raise MaterialError(400, "Invalid BoQ baseline version or import key")
    rows, errors = _parse_rows(record["rows"])
    fingerprint = None
    if key is not None and not errors:
        source = json.dumps([base_version, record["rows"]], sort_keys=True, separators=(",", ":"))
        fingerprint = sha256(source.encode("ascii")).digest()

    project = (scope.workspace, scope.project)
    with db.transaction():
        if preview:
            # A preview is a read-only response, but it must authorize against
            # the current session, credential and locked membership after any
            # wait. READ COMMITTED takes a fresh snapshot per statement, so a
            # credential-only disable or membership change committing while
            # this transaction waits for the membership row is observed by the
            # post-wait session/credential checks below. Do not take a
            # REPEATABLE READ snapshot before _authorize: that stale snapshot
            # would keep authorizing a disabled credential, and a concurrent
            # membership update would surface as a serialization failure
            # (generic 503) instead of a current-access denial.
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        _authorize(db, scope, manager=True, session_hash=session_hash)
        if preview:
            # No row/write authority is granted by this path; revalidate with a
            # fresh clock after the membership wait and before the result.
            if session_hash is not None:
                _session(db, scope, session_hash)
            if errors:
                raise RowErrors(errors)
            latest, known = _preview_inputs(db, project, rows)
            if latest != base_version or base_version == MAX_VERSION:
                raise MaterialError(409, "BoQ baseline changed")
            _check_known_units(known, rows)
            total = sum(row.amount_vnd for row in rows)
            return {"base_version": base_version, "row_count": len(rows), "total_vnd": str(total)}
        if key is not None:
            if not errors:
                # Serialize all valid writers for one project, including its first baseline.
                db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || '/' || %s, 4707))""",
                           (f"{scope.workspace}/{scope.project}",))
                # The advisory wait above is a blocking lock: a session
                # revoked while this writer waited must deny before a receipt
                # is replayed or a baseline is written.
                if session_hash is not None:
                    _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if receipt.pop("fingerprint") != fingerprint:
                    raise MaterialError(409, "Import key reused")
                return receipt
        if errors:
            raise RowErrors(errors)
        if _latest(db, project) != base_version or base_version == MAX_VERSION:
            raise MaterialError(409, "BoQ baseline changed")
        known = _known_items(db, project, rows)
        total = sum(row.amount_vnd for row in rows)
        return _store(db, scope, project, key, fingerprint, base_version, rows, known, total)


def history(db, scope, limit, before, session_hash=None):
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s", project).fetchone()["name"]
        bound = "" if before is None else " AND version < %s"
        params = project if before is None else (*project, before)
        rows = db.execute(f"SELECT {SUMMARY} FROM boq_baselines WHERE workspace_id=%s AND project_id=%s"
                          + bound + " ORDER BY version DESC LIMIT %s", (*params, limit + 1)).fetchall()
        current = (rows[0]["version"] if rows else 0) if before is None else _latest(db, project)
    return {"role": role, "project_name": project_name, "current_version": current, "items": rows[:limit],
            "after": rows[limit - 1]["version"] if len(rows) > limit else None}


def detail(db, scope, version, limit, after, session_hash=None):
    project = (scope.workspace, scope.project)
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        baseline = db.execute(f"""SELECT {SUMMARY} FROM boq_baselines
            WHERE workspace_id=%s AND project_id=%s AND version=%s""", (*project, version)).fetchone()
        if not baseline:
            raise MaterialError(404, "Unknown BoQ baseline")
        rows = db.execute("""SELECT i.id, l.position, i.code, p.code AS parent_code, l.name,
                nullif(l.unit,'') AS unit, l.quantity, l.rate_vnd::text AS rate_vnd,
                l.amount_vnd::text AS amount_vnd
            FROM boq_lines l JOIN boq_work_items i
            ON (i.workspace_id, i.project_id, i.id) = (l.workspace_id, l.project_id, l.work_item_id)
            LEFT JOIN boq_work_items p
            ON (p.workspace_id, p.project_id, p.id) = (l.workspace_id, l.project_id, l.parent_id)
            WHERE l.workspace_id=%s AND l.project_id=%s AND l.version=%s AND l.position>%s
            ORDER BY l.position LIMIT %s""", (*project, version, after or 0, limit + 1)).fetchall()
    for row in rows:
        if row["quantity"] is not None:
            row["quantity"] = format(row["quantity"], ".3f")
    return {"baseline": baseline, "items": rows[:limit], "after": rows[limit - 1]["position"] if len(rows) > limit else None}


def import_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, manager=True, session_hash=session_hash)
        receipt = _receipt(db, scope, key)
        if not receipt:
            raise MaterialError(404, "Unknown BoQ import")
        receipt.pop("fingerprint")
        return receipt
