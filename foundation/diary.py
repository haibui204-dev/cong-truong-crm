"""Daily field diary: one Vietnam business-day record pinned to a scheduled BoQ work item.

Each save creates an immutable revision. A day is draft or reopened while edited,
submitted for review, and approved by a manager who is not its author. Reopening
keeps every earlier revision and its decision intact.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from zoneinfo import ZoneInfo
import json
import re

from .material_requests import MaterialError, _membership, _session, _short
from .tasks import identifier


HISTORY_SIZE = 20
MAX_LABOR = 10
MAX_MATERIALS = 20
MAX_REVISION = 2**31 - 1
MAX_BODY = 64 * 1024
VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
WEATHER = ("sunny", "cloudy", "rain", "storm")
UNITS = ("m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls")
HOURS = r"(?:0\.(?:[5-9][0-9]?)|(?:[1-9]|1[0-9]|2[0-3])(?:\.[0-9]{1,2})?|24(?:\.0{1,2})?)"
QUANTITY = r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?"
RECEIPT = "version, revision, state"


def business_date(moment):
    """Vietnam business dates are local calendar dates, independent of the UTC day."""
    if moment.tzinfo is None:
        raise ValueError("Use an aware timestamp")
    return moment.astimezone(VIETNAM).date()


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise MaterialError(400, "Use YYYY-MM-DD dates")


def _decimal(value, pattern, maximum, message, *, minimum=None):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise MaterialError(400, message)
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, message) from error
    if parsed != parsed.quantize(Decimal("0.001")) or parsed > maximum or (
            minimum is not None and parsed < minimum):
        raise MaterialError(400, message)
    return parsed


def _temperature(value):
    if value is None:
        return None
    if type(value) is not int or not -10 <= value <= 60:
        raise MaterialError(400, "Invalid temperature")
    return value


def _labor(source):
    if not isinstance(source, list) or len(source) > MAX_LABOR:
        raise MaterialError(400, "Invalid labor count")
    rows, trades = [], set()
    for row in source:
        if not isinstance(row, dict) or set(row) != {"trade", "workers", "hours"}:
            raise MaterialError(400, "Invalid labor fields")
        trade = _short(row["trade"], 100)
        workers = row["workers"]
        if type(workers) is not int or not 1 <= workers <= 500 or trade in trades:
            raise MaterialError(400, "Invalid labor row")
        trades.add(trade)
        rows.append({"trade": trade, "workers": workers,
                     "hours": str(_decimal(row["hours"], HOURS, Decimal("24"), "Invalid labor hours",
                                           minimum=Decimal("0.5")))})
    return rows


def _materials(source):
    if not isinstance(source, list) or len(source) > MAX_MATERIALS:
        raise MaterialError(400, "Invalid material count")
    rows, seen = [], set()
    for row in source:
        if not isinstance(row, dict) or set(row) != {"name", "unit", "quantity"}:
            raise MaterialError(400, "Invalid material fields")
        name = _short(row["name"], 150)
        unit = row["unit"]
        if unit not in UNITS or (name, unit) in seen:
            raise MaterialError(400, "Invalid material row")
        seen.add((name, unit))
        rows.append({"name": name, "unit": unit,
                     "quantity": str(_decimal(row["quantity"], QUANTITY, Decimal("999999999.999"),
                                              "Invalid material quantity",
                                              minimum=Decimal("0.001")))})
    return rows


def _save_fields():
    return {"action", "key", "diary_date", "base_revision", "version", "schedule_item_id", "crew",
            "work_done", "weather", "temperature_c", "conditions_note", "labor", "materials"}


def _parse_save(record):
    if set(record) != _save_fields():
        raise MaterialError(400, "Invalid diary save fields")
    if type(record["base_revision"]) is not int or not 0 <= record["base_revision"] <= MAX_REVISION:
        raise MaterialError(400, "Invalid diary base revision")
    # Expected workflow version observed when the editor was opened: 0 for a
    # day that does not exist yet (create), otherwise the day's version.
    if type(record["version"]) is not int or not 0 <= record["version"] <= MAX_REVISION:
        raise MaterialError(400, "Invalid diary workflow version")
    note = record["conditions_note"]
    if record["weather"] not in WEATHER:
        raise MaterialError(400, "Invalid weather")
    return {
        "diary_date": _date(record["diary_date"]),
        "base_revision": record["base_revision"],
        "version": record["version"],
        "schedule_item_id": identifier(record["schedule_item_id"]),
        "crew": _short(record["crew"], 100),
        "work_done": _short(record["work_done"], 2000),
        "weather": record["weather"],
        "temperature_c": _temperature(record["temperature_c"]),
        "conditions_note": None if note is None else _short(note, 500),
        "labor": _labor(record["labor"]),
        "materials": _materials(record["materials"]),
    }


def _authorize(db, scope, *, manager=False, session_hash=None):
    # Lock the session row before the membership row (Slice A ordering) and
    # revalidate with a fresh clock after the membership wait, so logout,
    # rotation, expiry or a disabled credential cannot slip between the
    # HTTP-layer identity check and a diary read or write.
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
    return db.execute(f"""SELECT diary_date, {RECEIPT}, action, occurred_at, fingerprint FROM diary_events
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _locked_day(db, project, day):
    return db.execute("""SELECT state, version, revision, author_id FROM diary_days
        WHERE workspace_id=%s AND project_id=%s AND diary_date=%s FOR UPDATE""",
                      (*project, day)).fetchone()


def _pins(db, project, day):
    return db.execute("""SELECT schedule_revision, schedule_item_id, boq_version, boq_item_id
        FROM diary_revisions WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND revision=1""",
                      (*project, day)).fetchone()


def _current_item(db, project, item_id):
    row = db.execute("""SELECT i.title, i.kind, i.boq_item_id, i.boq_version, w.code AS boq_code,
            b.name AS boq_name, d.start_on, d.finish_on, r.revision AS schedule_revision
        FROM schedule_items i
        JOIN LATERAL (SELECT max(revision) AS revision FROM schedule_revisions
                      WHERE workspace_id=%s AND project_id=%s) r ON true
        JOIN schedule_dates d ON (d.workspace_id,d.project_id,d.revision,d.item_id)
             =(i.workspace_id,i.project_id,r.revision,i.id)
        JOIN boq_lines b ON (b.workspace_id,b.project_id,b.version,b.work_item_id)
             =(i.workspace_id,i.project_id,i.boq_version,i.boq_item_id)
        JOIN boq_work_items w ON (w.workspace_id,w.project_id,w.id)=(b.workspace_id,b.project_id,b.work_item_id)
        WHERE i.workspace_id=%s AND i.project_id=%s AND i.id=%s""",
                          (*project, *project, item_id)).fetchone()
    if row is None or row["kind"] != "task" or row["boq_item_id"] is None:
        raise MaterialError(400, "Select a scheduled task linked to a published BoQ line")
    return row


def _window(db, project, pins):
    return db.execute("""SELECT start_on, finish_on FROM schedule_dates
        WHERE workspace_id=%s AND project_id=%s AND revision=%s AND item_id=%s""",
                      (*project, pins["schedule_revision"], pins["schedule_item_id"])).fetchone()


def _check_window(day, start, finish):
    if not start <= day <= finish:
        raise MaterialError(400, "Diary date is outside the scheduled work window")


def _store_revision(db, scope, project, data, revision, pins):
    day = data["diary_date"]
    db.execute("""INSERT INTO diary_revisions (workspace_id, project_id, diary_date, revision,
        schedule_revision, schedule_item_id, boq_version, boq_item_id, crew, work_done, weather,
        temperature_c, conditions_note, labor_count, material_count, author_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, day, revision, pins["schedule_revision"], pins["schedule_item_id"],
                pins["boq_version"], pins["boq_item_id"], data["crew"], data["work_done"],
                data["weather"], data["temperature_c"], data["conditions_note"],
                len(data["labor"]), len(data["materials"]), scope.actor))
    for position, row in enumerate(data["labor"], 1):
        db.execute("""INSERT INTO diary_labor (workspace_id, project_id, diary_date, revision, position,
            labor_count, trade, workers, hours) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, day, revision, position, len(data["labor"]), row["trade"],
                    row["workers"], row["hours"]))
    for position, row in enumerate(data["materials"], 1):
        db.execute("""INSERT INTO diary_materials (workspace_id, project_id, diary_date, revision, position,
            material_count, name, unit, quantity) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, day, revision, position, len(data["materials"]), row["name"],
                    row["unit"], row["quantity"]))


def _event(db, scope, project, day, version, revision, action, previous, state, key, fingerprint, reason=None):
    return db.execute("""INSERT INTO diary_events (workspace_id, project_id, diary_date, version, revision,
        action, previous_state, state, actor_id, reason, command_key, fingerprint)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING diary_date, version, revision, state, action, occurred_at""",
                      (*project, day, version, revision, action, previous, state, scope.actor,
                       reason, key, fingerprint)).fetchone()


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid diary command")
    action = record.get("action")
    reason = None
    expected_version = None
    if action == "save":
        data = _parse_save(record)
        day, revision = data["diary_date"], data["base_revision"]
        expected_version = data["version"]
    elif action == "submit":
        if set(record) != {"action", "key", "diary_date", "revision", "version"}:
            raise MaterialError(400, "Invalid diary submit fields")
        day, revision = _date(record["diary_date"]), record["revision"]
        expected_version = record["version"]
    elif action in ("approve", "reopen"):
        expected = {"action", "key", "diary_date", "revision", "version",
                    "note" if action == "approve" else "reason"}
        if set(record) != expected:
            raise MaterialError(400, "Invalid diary decision fields")
        day, revision = _date(record["diary_date"]), record["revision"]
        expected_version = record["version"]
        note = record["note" if action == "approve" else "reason"]
        if action == "approve" and note is not None:
            reason = _short(note, 1000)
        elif action == "reopen":
            reason = _short(note, 1000)
    else:
        raise MaterialError(400, "Unknown diary action")
    if action != "save" and (type(revision) is not int or not 1 <= revision <= MAX_REVISION):
        raise MaterialError(400, "Invalid diary revision")
    if action != "save" and (type(expected_version) is not int or not 1 <= expected_version <= MAX_REVISION):
        raise MaterialError(400, "Invalid diary workflow version")
    key = identifier(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()

    project = (scope.workspace, scope.project)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        _authorize(db, scope, manager=action in ("approve", "reopen"), session_hash=session_hash)
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || '/' || %s, 4709))",
                   (f"{scope.workspace}/{scope.project}",))
        if session_hash is not None:
            # The advisory wait is blocking: a logout/rotation/expiry during it
            # must deny before a receipt replay or day mutation.
            _session(db, scope, session_hash)
        if receipt := _receipt(db, scope, key):
            if receipt.pop("fingerprint") != fingerprint:
                raise MaterialError(409, "Diary command key reused")
            return receipt
        existing = _locked_day(db, project, day)
        if session_hash is not None:
            # FOR UPDATE on an existing day (and the first insert's uniqueness
            # wait for a new day) is the last blocking lock before writes.
            # Revalidate with a fresh clock while keeping the session share
            # lock; denial rolls back everything in this transaction.
            _session(db, scope, session_hash)

        if action != "save" and existing is not None and existing["version"] != expected_version:
            # A decision prepared against an older workflow version must not
            # act on state or content the actor did not review. This includes
            # a same-revision reopen/resubmit cycle returning to the same
            # (state, revision) pair: the workflow version has moved on, so a
            # stale unused key is rejected with no event, receipt or change.
            # Exact committed replay (same key and body) is handled above,
            # after current authorization.
            raise MaterialError(409, "Diary changed; reload before retry")
        if action == "save" and existing is not None and existing["version"] != expected_version:
            # A save prepared against an older workflow version must not sneak
            # a new proposal onto a day that has since been submitted,
            # approved and reopened (base revision alone cannot see that
            # cycle: revision is unchanged). Raised before any event or
            # revision is written, so no event or receipt survives; exact
            # committed retries were already returned by the receipt lookup
            # above, after current authorization.
            raise MaterialError(409, "Diary changed; reload before retry")
        if (action == "save" and existing is None and data["base_revision"] == 0
                and expected_version != 0):
            # A create prepared as if a version of this day had been seen,
            # while the day does not exist: the premise is stale.
            raise MaterialError(409, "Diary changed; reload before retry")

        if action == "save":
            if data["base_revision"] == 0:
                if existing is not None:
                    raise MaterialError(409, "Diary day already exists")
                item = _current_item(db, project, data["schedule_item_id"])
                _check_window(day, item["start_on"], item["finish_on"])
                pins = {"schedule_revision": item["schedule_revision"],
                        "schedule_item_id": data["schedule_item_id"],
                        "boq_version": item["boq_version"], "boq_item_id": item["boq_item_id"]}
                version, current_revision = 1, 1
                db.execute("""INSERT INTO diary_days (workspace_id, project_id, diary_date, author_id,
                    state, version, revision) VALUES (%s,%s,%s,%s,'draft',1,1)""",
                           (*project, day, scope.actor))
            else:
                if existing is None:
                    raise MaterialError(404, "Unknown diary day")
                if existing["author_id"] != scope.actor:
                    raise MaterialError(403, "Only the author can edit this diary day")
                if existing["state"] not in ("draft", "reopened"):
                    raise MaterialError(409, "Diary day is locked for review")
                if existing["revision"] != data["base_revision"]:
                    raise MaterialError(409, "Diary changed")
                pins = _pins(db, project, day)
                if pins is None:
                    raise MaterialError(409, "Diary day is incomplete")
                if data["schedule_item_id"] != pins["schedule_item_id"]:
                    raise MaterialError(400, "Diary work item is pinned to the first revision")
                window = _window(db, project, pins)
                _check_window(day, window["start_on"], window["finish_on"])
                version, current_revision = existing["version"] + 1, existing["revision"] + 1
            _event(db, scope, project, day, version, current_revision, "save",
                   existing["state"] if existing else None, existing["state"] if existing else "draft",
                   key, fingerprint)
            _store_revision(db, scope, project, data, current_revision, pins)
            if existing is not None:
                updated = db.execute("""UPDATE diary_days SET version=%s, revision=%s
                    WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND version=%s""",
                               (version, current_revision, *project, day,
                                existing["version"])).rowcount
                if updated != 1:
                    raise MaterialError(409, "Diary changed")
            return {**_event_receipt(db, scope, project, day, version), "action": "save"}
        if existing is None:
            raise MaterialError(404, "Unknown diary day")

        if action == "submit":
            if existing["author_id"] != scope.actor:
                raise MaterialError(403, "Only the author can submit this diary day")
            if existing["state"] not in ("draft", "reopened"):
                raise MaterialError(409, "Diary day is not editable")
            if existing["revision"] != revision:
                raise MaterialError(409, "Diary changed")
            state, next_revision = "submitted", existing["revision"]
        elif action == "approve":
            if existing["author_id"] == scope.actor:
                raise MaterialError(403, "The author cannot approve their own diary day")
            if existing["state"] != "submitted" or existing["revision"] != revision:
                raise MaterialError(409, "Diary day is not awaiting this review")
            state, next_revision = "approved", existing["revision"]
        else:
            if existing["author_id"] == scope.actor:
                raise MaterialError(403, "The author cannot reopen their own diary day")
            if existing["state"] != "approved" or existing["revision"] != revision:
                raise MaterialError(409, "Diary day is not approved at this revision")
            state, next_revision = "reopened", existing["revision"]
        version = existing["version"] + 1
        receipt = _event(db, scope, project, day, version, next_revision, action,
                         existing["state"], state, key, fingerprint, reason)
        updated = db.execute("""UPDATE diary_days SET state=%s, version=%s
            WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND version=%s""",
                   (state, version, *project, day, existing["version"])).rowcount
        if updated != 1:
            raise MaterialError(409, "Diary changed")
        return receipt


def _event_receipt(db, scope, project, day, version):
    return db.execute("""SELECT diary_date, version, revision, state, action, occurred_at
        FROM diary_events WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND version=%s""",
                      (*project, day, version)).fetchone()


def _day(db, project, day):
    return db.execute("""SELECT d.diary_date, d.state, d.version, d.revision, d.author_id, d.created_at,
        COALESCE(c.display_name, 'Tài khoản cũ') AS author
        FROM diary_days d LEFT JOIN sandbox_credentials c ON c.account_id=d.author_id
        WHERE d.workspace_id=%s AND d.project_id=%s AND d.diary_date=%s""",
                      (*project, day)).fetchone()


def _revision(db, project, day, revision):
    return db.execute("""SELECT r.revision, r.schedule_revision, r.schedule_item_id, r.boq_version,
        r.boq_item_id, r.crew, r.work_done, r.weather, r.temperature_c, r.conditions_note,
        r.labor_count, r.material_count, r.author_id, r.created_at,
        i.title AS schedule_title, i.kind AS schedule_kind,
        w.code AS boq_code, b.name AS boq_name,
        d.start_on AS planned_start_on, d.finish_on AS planned_finish_on
        FROM diary_revisions r
        JOIN schedule_items i
          ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.schedule_item_id)
        JOIN schedule_dates d
          ON (d.workspace_id,d.project_id,d.revision,d.item_id)
             =(r.workspace_id,r.project_id,r.schedule_revision,r.schedule_item_id)
        JOIN boq_lines b
          ON (b.workspace_id,b.project_id,b.version,b.work_item_id)
             =(r.workspace_id,r.project_id,r.boq_version,r.boq_item_id)
        JOIN boq_work_items w
          ON (w.workspace_id,w.project_id,w.id)=(b.workspace_id,b.project_id,b.work_item_id)
        WHERE r.workspace_id=%s AND r.project_id=%s AND r.diary_date=%s AND r.revision=%s""",
                         (*project, day, revision)).fetchone()


def _rows(db, table, project, day, revision):
    rows = db.execute(f"""SELECT position, {('trade, workers, hours::text AS hours' if table == 'diary_labor'
                                                   else 'name, unit, quantity::text AS quantity')}
        FROM {table} WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND revision=%s
        ORDER BY position""", (*project, day, revision)).fetchall()
    if table == "diary_materials":
        for row in rows:
            row["quantity"] = format(Decimal(row["quantity"]), ".3f")
    return rows


def _history(db, project, day, upper, before=None):
    # Detail and each continuation share the original day head. The primary
    # key orders immutable workflow versions, not content revisions or times.
    ceiling = upper if before is None else min(upper, before - 1)
    rows = db.execute("""SELECT e.version, e.revision, e.action, e.previous_state, e.state, e.reason,
        e.policy_version, e.occurred_at, COALESCE(c.display_name, 'Tài khoản cũ') AS actor
        FROM diary_events e LEFT JOIN sandbox_credentials c ON c.account_id=e.actor_id
        WHERE e.workspace_id=%s AND e.project_id=%s AND e.diary_date=%s
          AND e.version<=%s
        ORDER BY e.version DESC LIMIT %s""", (*project, day, ceiling, HISTORY_SIZE + 1)).fetchall()
    return {"history": rows[:HISTORY_SIZE], "history_upper_version": upper,
            "history_truncated": len(rows) > HISTORY_SIZE}


def read_history(db, scope, day, revision, upper, before, expected_role, *, session_hash):
    """Continue the selected day's history, never a new set of decision controls."""
    if session_hash is None:
        raise MaterialError(401, "Session required")
    day = _date(day)
    if (any(type(value) is not int for value in (revision, upper, before))
            or not 1 <= revision <= MAX_REVISION or not 1 < before <= upper <= MAX_REVISION):
        raise MaterialError(400, "Invalid diary history page")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        if role != expected_role:
            raise MaterialError(403, "Project role changed")
        current = _day(db, project, day)
        if not current or revision > current["revision"] or upper > current["version"]:
            raise MaterialError(404, "Unknown diary snapshot")
        return {"role": role, "diary_date": day, "selected_revision": revision,
                **_history(db, project, day, upper, before)}


def _actions(role, state, author_id, actor):
    if author_id == actor:
        return ["save", "submit"] if state in ("draft", "reopened") else []
    if role != "manager":
        return []
    return {"submitted": ["approve"], "approved": ["reopen"]}.get(state, [])


def read(db, scope, day=None, revision=None, limit=50, after=None, session_hash=None):
    if day is not None:
        day = _date(day)
    if revision is not None and (type(revision) is not int or not 1 <= revision <= MAX_REVISION):
        raise MaterialError(400, "Invalid diary revision")
    if type(limit) is not int or not 1 <= limit <= 100 or (after is not None and not isinstance(after, date)):
        raise MaterialError(400, "Invalid diary page")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        result = {"role": role, "project_name": project_name,
                  "today": datetime.now(VIETNAM).date()}
        if day is None:
            bound = "" if after is None else " AND d.diary_date < %s"
            params = project if after is None else (*project, after)
            rows = db.execute("""SELECT d.diary_date, d.state, d.version, d.revision, r.crew, r.work_done
                FROM diary_days d JOIN diary_revisions r
                  ON (r.workspace_id,r.project_id,r.diary_date,r.revision)
                     =(d.workspace_id,d.project_id,d.diary_date,d.revision)
                WHERE d.workspace_id=%s AND d.project_id=%s""" + bound +
                               " ORDER BY d.diary_date DESC LIMIT %s", (*params, limit + 1)).fetchall()
            return {**result, "items": rows[:limit],
                    "after": rows[limit - 1]["diary_date"] if len(rows) > limit else None}

        current = _day(db, project, day)
        if current is None:
            raise MaterialError(404, "Unknown diary day")
        selected = current["revision"] if revision is None else revision
        if selected > current["revision"]:
            raise MaterialError(404, "Unknown diary revision")
        detail = _revision(db, project, day, selected)
        history = _history(db, project, day, current["version"])
        approved = db.execute("""SELECT max(revision) AS revision FROM diary_events
            WHERE workspace_id=%s AND project_id=%s AND diary_date=%s AND action='approve'
              AND version<=%s""", (*project, day, current["version"])).fetchone()["revision"]
        current_selected = selected == current["revision"]
        return {**result, **current,
                "selected_revision": selected,
                "approved_revision": approved,
                # A historical content view is read-only: never offer a
                # decision whose payload would target the newer current
                # revision/state the actor is not viewing.
                "actions": _actions(role, current["state"], current["author_id"], scope.actor)
                if current_selected else [],
                "revision_detail": detail,
                "labor": _rows(db, "diary_labor", project, day, selected),
                "materials": _rows(db, "diary_materials", project, day, selected),
                **history}


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, key)
        if receipt is None:
            raise MaterialError(404, "Unknown diary command")
        receipt.pop("fingerprint")
        return receipt
