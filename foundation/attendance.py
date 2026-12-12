"""Site attendance (row 17): crew hours per project and Vietnam business day.

One attendance record is keyed by project, business date, crew and member. The
first version is active; a correction appends a new active version with a
mandatory reason and marks the superseded version corrected, so the original
values stay readable and nothing is overwritten or deleted. Duplicates are
refused by the API (409) and again by the schema (partial unique index plus a
unique_violation trigger), and one member may never exceed 24 hours on one
business date across crews. Reads are bounded by an explicit date range and a
cursor page over the active versions.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

from psycopg.errors import CheckViolation, UniqueViolation
from psycopg.types.json import Jsonb

from .material_requests import MaterialError, _membership, _session, _short
from .progress import business_today
from .tasks import identifier

MAX_BODY = 32 * 1024
MAX_PAGE = 100
MAX_RANGE_DAYS = 92
MAX_VERSION = 2**31 - 1
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# 0 to 24 hours with at most two decimals: 24.5 is not a valid value.
HOURS = re.compile(r"(?:[0-9]|1[0-9]|2[0-3])(?:\.[0-9]{1,2})?|24(?:\.0{1,2})?")
CENT = Decimal("0.01")
DAY_ONE = Decimal("24")
FIRST_DAY = date(2000, 1, 1)
LAST_DAY = date(2100, 12, 31)


def _expect(record, fields, message):
    if not isinstance(record, dict) or set(record) != fields:
        raise MaterialError(400, message)


def _day(value, label="business date"):
    if not isinstance(value, str) or not DAY.fullmatch(value):
        raise MaterialError(400, f"Invalid {label}")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise MaterialError(400, f"Invalid {label}") from error
    if not FIRST_DAY <= parsed <= LAST_DAY:
        raise MaterialError(400, f"Invalid {label}")
    return parsed


def business_date(value):
    """A real business date that is not in the future for Vietnam."""
    parsed = _day(value)
    if parsed > business_today():
        raise MaterialError(400, "Attendance date is in the future for Vietnam")
    return value


def _hours(value):
    if not isinstance(value, str) or not HOURS.fullmatch(value):
        raise MaterialError(400, "Invalid attendance hours")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, "Invalid attendance hours") from error
    if parsed != parsed.quantize(CENT) or not Decimal(0) <= parsed <= DAY_ONE:
        raise MaterialError(400, "Invalid attendance hours")
    return parsed


def _parse_record(record):
    _expect(record, {"action", "key", "business_date", "crew", "member", "role", "hours"},
            "Invalid attendance fields")
    return {"business_date": business_date(record["business_date"]),
            "crew": _short(record["crew"], 100), "member": _short(record["member"], 100),
            "role": _short(record["role"], 50), "hours": _hours(record["hours"])}


def _parse_correct(record):
    _expect(record, {"action", "key", "entry_id", "expected_version", "role", "hours", "reason"},
            "Invalid attendance correction fields")
    version = record["expected_version"]
    if type(version) is not int or not 1 <= version <= MAX_VERSION:
        raise MaterialError(400, "Invalid attendance version")
    return {"entry_id": identifier(record["entry_id"]), "expected_version": version,
            "role": _short(record["role"], 50), "hours": _hours(record["hours"]),
            "reason": _short(record["reason"], 1000)}


def _authorize(db, scope, *, session_hash=None):
    if session_hash is not None:
        _session(db, scope, session_hash)
    role = _membership(db, scope)
    if session_hash is not None:
        _session(db, scope, session_hash)
    if not db.execute("SELECT 1 FROM sandbox_credentials WHERE account_id=%s AND enabled",
                      (scope.actor,)).fetchone():
        raise MaterialError(401, "Account disabled")
    return role


def _receipt(db, scope, key):
    return db.execute("""
        SELECT action, fingerprint, result FROM attendance_commands
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _save_receipt(db, scope, project, action, key, fingerprint, result):
    db.execute("""
        INSERT INTO attendance_commands
            (workspace_id, project_id, actor_id, command_key, action, fingerprint, result)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (*project, scope.actor, key, action, fingerprint, Jsonb(result)))


def _active_hours(db, project, business_date, member, *, excluding=None):
    """Active hours already recorded for one member on one business date."""
    row = db.execute("""
        SELECT COALESCE(sum(hours), 0)::text AS hours FROM site_attendance
        WHERE workspace_id=%s AND project_id=%s AND business_date=%s
          AND member=%s AND state='active' AND (%s::uuid IS NULL OR id <> %s)""",
                     (*project, business_date, member, excluding, excluding)).fetchone()
    return Decimal(row["hours"])


def _entry(db, project, entry_id):
    row = db.execute("""
        SELECT id, business_date, crew, member, role, hours::text AS hours, version, state
        FROM site_attendance
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                     (*project, entry_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown attendance record")
    return row


def _insert(db, scope, project, *, entry, data, version, supersedes_id=None, reason=None):
    db.execute("""
        INSERT INTO site_attendance
            (workspace_id, project_id, id, business_date, crew, member, role, hours, version,
             state, supersedes_id, reason, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s,%s)""",
               (*project, entry, data["business_date"], data["crew"], data["member"],
                data["role"], str(data["hours"]), version, supersedes_id, reason, scope.actor))


def _record_attendance(db, scope, project, data, key, fingerprint):
    if db.execute("""
            SELECT 1 FROM site_attendance
            WHERE workspace_id=%s AND project_id=%s AND business_date=%s
              AND crew=%s AND member=%s AND state='active'""",
                  (*project, data["business_date"], data["crew"], data["member"])).fetchone():
        raise MaterialError(409, "Attendance is already recorded for this crew member and date")
    if _active_hours(db, project, data["business_date"], data["member"]) + data["hours"] > DAY_ONE:
        raise MaterialError(409, "Attendance exceeds 24 hours for one member on one business date")
    entry = uuid4()
    _insert(db, scope, project, entry=entry, data=data, version=1)
    result = {"action": "record", "entry_id": str(entry), "business_date": data["business_date"],
              "crew": data["crew"], "member": data["member"], "role": data["role"],
              "hours": format(data["hours"], ".2f"), "version": 1, "state": "active"}
    _save_receipt(db, scope, project, "record", key, fingerprint, result)
    return result


def _correct_attendance(db, scope, project, data, key, fingerprint):
    # Serialize corrections of one record; the append-only table has no UPDATE
    # privilege for the runtime role, so no row lock is possible here.
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/attendance-entry/' || %s, 4711))""",
               (f"{scope.workspace}/{scope.project}/{data['entry_id']}",))
    original = _entry(db, project, data["entry_id"])
    if original["state"] != "active":
        raise MaterialError(409, "Only the active attendance version can be corrected")
    if original["version"] != data["expected_version"]:
        raise MaterialError(409, "Attendance changed; reload before correcting")
    if _active_hours(db, project, original["business_date"], original["member"],
                     excluding=original["id"]) + data["hours"] > DAY_ONE:
        raise MaterialError(409, "Attendance exceeds 24 hours for one member on one business date")
    version = original["version"] + 1
    entry = uuid4()
    corrected = {"business_date": original["business_date"].isoformat(),
                 "crew": original["crew"], "member": original["member"],
                 "role": data["role"], "hours": data["hours"]}
    _insert(db, scope, project, entry=entry, data=corrected, version=version,
            supersedes_id=original["id"], reason=data["reason"])
    result = {"action": "correct", "entry_id": str(entry),
              "supersedes_id": str(original["id"]),
              "business_date": corrected["business_date"], "crew": corrected["crew"],
              "member": corrected["member"], "role": corrected["role"],
              "hours": format(data["hours"], ".2f"), "previous_hours": format(
                  Decimal(original["hours"]), ".2f"), "version": version, "state": "active",
              "reason": data["reason"]}
    _save_receipt(db, scope, project, "correct", key, fingerprint, result)
    return result


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid attendance command")
    action = record.get("action")
    if action == "record":
        data = _parse_record(record)
    elif action == "correct":
        data = _parse_correct(record)
    else:
        raise MaterialError(400, "Unknown attendance action")
    key = identifier(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _authorize(db, scope, session_hash=session_hash)
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/attendance/' || %s, 4711))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if receipt["fingerprint"] != fingerprint:
                    raise MaterialError(409, "Attendance command key reused")
                return receipt["result"]
            if action == "record":
                return _record_attendance(db, scope, project, data, key, fingerprint)
            return _correct_attendance(db, scope, project, data, key, fingerprint)
    except UniqueViolation as error:
        # Duplicate active record or a competing command: the whole statement
        # rolled back, so nothing partial is left behind.
        raise MaterialError(409, "Attendance is already recorded for this crew member and date") from error
    except CheckViolation as error:
        raise MaterialError(409, "Attendance record changed; reload before retry") from error


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, identifier(key))
        if receipt is None:
            raise MaterialError(404, "Unknown attendance command")
        return receipt["result"]


def _window(start, end):
    first = _day(start, "start business date")
    last = _day(end, "end business date")
    if first > last or (last - first).days > MAX_RANGE_DAYS:
        raise MaterialError(400, "Invalid attendance date range")
    return first, last


def _version_rows(db, project, keys):
    if not keys:
        return []
    placeholders = ",".join(["(%s,%s,%s)"] * len(keys))
    params = [value for key in keys for value in key]
    return db.execute(f"""
        SELECT a.id AS entry_id, a.business_date, a.crew, a.member, a.role,
               a.hours::text AS hours, a.version, a.state, a.supersedes_id, a.reason,
               a.created_at, COALESCE(c.display_name, 'Tài khoản cũ') AS actor
        FROM site_attendance a
        LEFT JOIN sandbox_credentials c ON c.account_id = a.actor_id
        WHERE a.workspace_id=%s AND a.project_id=%s
          AND (a.business_date, a.crew, a.member) IN ({placeholders})
        ORDER BY a.business_date, a.crew, a.member, a.version""",
                         (*project, *params)).fetchall()


def read(db, scope, *, start, end, limit=50, after=None, session_hash=None):
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise MaterialError(400, "Invalid attendance page")
    if after is not None and not isinstance(after, UUID):
        raise MaterialError(400, "Invalid attendance page")
    first, last = _window(start, end)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        active = db.execute("""
            SELECT id AS entry_id, business_date, crew, member, role, hours::text AS hours,
                   version, state, supersedes_id, reason, created_at,
                   (SELECT COALESCE(display_name, 'Tài khoản cũ') FROM sandbox_credentials
                    WHERE account_id = a.actor_id) AS actor
            FROM site_attendance a
            WHERE workspace_id=%s AND project_id=%s AND business_date BETWEEN %s AND %s
              AND state='active' AND id > %s
            ORDER BY id LIMIT %s""",
                            (*project, first, last, after or UUID(int=0), limit + 1)).fetchall()
        items = active[:limit]
        keys = [(row["business_date"], row["crew"], row["member"]) for row in items]
        versions = {}
        for row in _version_rows(db, project, keys):
            row["hours"] = format(Decimal(row["hours"]), ".2f")
            versions.setdefault((row["business_date"], row["crew"], row["member"]), []).append(row)
        for row in items:
            row["hours"] = format(Decimal(row["hours"]), ".2f")
            row["versions"] = versions.get((row["business_date"], row["crew"], row["member"]), [])
        totals = db.execute("""
            SELECT business_date, crew, count(*) AS member_count, sum(hours)::text AS hours
            FROM site_attendance
            WHERE workspace_id=%s AND project_id=%s AND business_date BETWEEN %s AND %s
              AND state='active'
            GROUP BY business_date, crew ORDER BY business_date, crew""",
                            (*project, first, last)).fetchall()
        for row in totals:
            row["hours"] = format(Decimal(row["hours"]), ".2f")
        overall = db.execute("""
            SELECT COALESCE(sum(hours), 0)::text AS hours, count(*) AS entries
            FROM site_attendance
            WHERE workspace_id=%s AND project_id=%s AND business_date BETWEEN %s AND %s
              AND state='active'""", (*project, first, last)).fetchone()
        return {"role": role, "project_name": project_name,
                "from": first.isoformat(), "to": last.isoformat(),
                "items": items, "totals": totals,
                "active_hours_total": format(Decimal(overall["hours"]), ".2f"),
                "active_entries": overall["entries"],
                "after": items[-1]["entry_id"] if len(active) > limit else None}
