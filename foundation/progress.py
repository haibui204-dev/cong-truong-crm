"""Planned-versus-actual progress and delay warnings for scheduled work items.

Read-only projection over the current construction schedule (migration 009),
approved diary days (010), released installed quantities (011) and the exact BoQ
line a schedule item pins (008). No migration is added: every input row is
immutable, so progress is derived, never stored.

Semantics, applied per schedule item of one schedule revision:

- Planned dates are the item's dates in the evaluated revision (default: the
  current revision). Actual dates are the dates of approved diary days whose
  pinned schedule item is this item; a reopened or unapproved day does not count.
- Quantity progress is the sum of released, non-superseded ``installed``
  measurements of the exact BoQ line (version, work item and unit) against that
  line's quantity. It is labelled ``% khối lượng BoQ line`` only. This slice has
  no task-completion model, so it never reports a ``% công việc`` figure.
- When the line has no released measurement the quantity is ``no_data``:
  installed quantity and percent are null. They are never reported as 0 and a
  partial measurement is never reported as 100% of the work item.
- Completion is positive evidence only: a measurable line is complete when the
  released installed quantity reaches the line quantity; any other item is
  ``unverified`` (milestones carry no completion attestation in this slice).
- A delay flag fires only when the planned finish is strictly before ``as_of``
  (the finish date itself is still "due today") and the item is not complete.
  Reason codes: ``no_diary_activity`` (task with zero approved diary days),
  ``insufficient_quantity`` (measurable line below its quantity or with no
  released quantity) and ``milestone_overdue`` (milestone date passed without
  positive completion evidence). An unmeasured task that has approved activity
  but no quantity basis reports ``unverified_completion``.

``as_of`` is also a real upper bound on the actuals, not only delay arithmetic.
The projection uses the whole Vietnam business day ``as_of`` and its business
date: only measurements whose ``diary_date`` is at or before ``as_of`` and whose
release committed before the start of the next Vietnam day count, and only diary
approval decisions dated at or before ``as_of`` that had occurred by then count.
A later release or approval therefore cannot clear an earlier warning, a
future-dated diary day never contributes its activity or quantity, and an
``as_of`` page never reports activity dated after it. Reconstructed diary state
comes from the latest event before the cut-off, so a day reopened or re-approved
later reads as it stood at the cut-off. Busy timelines stay reproducible because
every contributing row is immutable and carries its own commit time.
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from .material_requests import MaterialError, _membership, _session

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
MAX_LIMIT = 100
MAX_REVISION = 2**31 - 1
QUANTITY_LABEL = "% khối lượng BoQ line"
ACTIVITY_LABEL = "Ngày có nhật ký được duyệt"
MILLI = Decimal("0.001")
TENTH = Decimal("0.1")
HUNDRED = Decimal(100)
FIRST_DAY = date(2000, 1, 1)
LAST_DAY = date(2100, 12, 31)


def business_today():
    """The Vietnam business date, independent of the UTC day."""
    return datetime.now(VIETNAM).date()


def as_of_date(value):
    """Parse one strict YYYY-MM-DD cut-off inside the diary's supported range."""
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value and FIRST_DAY <= parsed <= LAST_DAY:
            return parsed
    except (TypeError, ValueError):
        pass
    raise MaterialError(400, "Use YYYY-MM-DD dates")


def cutoff_at(as_of):
    """The first instant after the Vietnam business day ``as_of``.

    Actuals committed strictly before this UTC instant belong to the cut-off;
    anything committed later does not, so the same ``as_of`` is reproducible.
    """
    return datetime.combine(as_of + timedelta(days=1), time.min, tzinfo=VIETNAM)


def _authorize(db, scope, *, session_hash=None):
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
    return role


def _current(db, project):
    return db.execute("""SELECT revision, boq_version, item_count FROM schedule_revisions
        WHERE workspace_id=%s AND project_id=%s ORDER BY revision DESC LIMIT 1""",
                      project).fetchone()


def _selected(db, project, revision):
    return db.execute("""SELECT revision, boq_version, item_count FROM schedule_revisions
        WHERE workspace_id=%s AND project_id=%s AND revision=%s""",
                      (*project, revision)).fetchone()


def _rows(db, project, selected, limit, after, cutoff, as_of):
    # One page of schedule items ordered by position; the quantity aggregate is
    # bounded to the exact BoQ line pinned by each item, to the ``as_of``
    # business date and to releases committed before the cut-off. For each
    # measurement identity only the latest version released by then counts, so a
    # correction committed after ``as_of`` cannot change the earlier projection.
    # Cross-ID predecessors stay current until the shared switch is before the cutoff.
    # LEFT JOINs keep items without a line visible (their quantity is
    # unlinked/unmeasured, not zero).
    return db.execute("""
        SELECT i.position, i.id AS schedule_item_id, i.title, i.kind, i.boq_item_id,
               d.start_on, d.finish_on,
               w.code AS boq_code, l.name AS boq_name, nullif(l.unit, '') AS boq_unit,
               l.quantity::text AS line_quantity,
               (SELECT count(DISTINCT q.id) FROM quantity_measurements q
                 WHERE q.workspace_id=i.workspace_id AND q.project_id=i.project_id
                   AND q.boq_version=i.boq_version AND q.boq_item_id=i.boq_item_id
                   AND q.direction='installed' AND q.unit=l.unit
                   AND q.diary_date <= %s
                   AND q.released_at < %s
                   AND NOT EXISTS (SELECT 1 FROM measurement_replacements r
                       WHERE r.workspace_id=q.workspace_id AND r.project_id=q.project_id
                         AND r.predecessor_measurement_id=q.id AND r.committed_at < %s)) AS released_versions,
               (SELECT sum(q.quantity) FROM quantity_measurements q
                 WHERE q.workspace_id=i.workspace_id AND q.project_id=i.project_id
                   AND q.boq_version=i.boq_version AND q.boq_item_id=i.boq_item_id
                   AND q.direction='installed' AND q.unit=l.unit
                   AND q.diary_date <= %s
                   AND q.released_at < %s
                   AND NOT EXISTS (SELECT 1 FROM measurement_replacements r
                       WHERE r.workspace_id=q.workspace_id AND r.project_id=q.project_id
                         AND r.predecessor_measurement_id=q.id AND r.committed_at < %s)
                   AND q.version = (SELECT max(q2.version) FROM quantity_measurements q2
                        WHERE q2.workspace_id=q.workspace_id AND q2.project_id=q.project_id
                          AND q2.id=q.id AND q2.released_at < %s))::text AS installed_quantity
        FROM schedule_items i
        JOIN schedule_dates d
          ON (d.workspace_id,d.project_id,d.item_id,d.revision)
           = (i.workspace_id,i.project_id,i.id,%s)
        LEFT JOIN boq_lines l
          ON (l.workspace_id,l.project_id,l.version,l.work_item_id)
           = (i.workspace_id,i.project_id,i.boq_version,i.boq_item_id)
        LEFT JOIN boq_work_items w
          ON (w.workspace_id,w.project_id,w.id)=(i.workspace_id,i.project_id,i.boq_item_id)
        WHERE i.workspace_id=%s AND i.project_id=%s AND i.position>%s
        ORDER BY i.position LIMIT %s""",
                      (as_of, cutoff, cutoff, as_of, cutoff, cutoff, cutoff,
                       selected["revision"], *project,
                       after or 0, limit + 1)).fetchall()


def _activity(db, project, item_ids, cutoff, as_of):
    # Reconstruct each day's state at the cut-off from its immutable event log:
    # a day counts only when it is dated at or before the ``as_of`` business date
    # and its latest event before the cut-off is an approval; the counted
    # revision is the one that approval covered.
    if not item_ids:
        return {}
    rows = db.execute("""
        WITH latest AS (
            SELECT DISTINCT ON (e.workspace_id, e.project_id, e.diary_date)
                   e.workspace_id, e.project_id, e.diary_date, e.revision, e.state
            FROM diary_events e
            WHERE e.workspace_id=%s AND e.project_id=%s AND e.occurred_at < %s
              AND e.diary_date <= %s
            ORDER BY e.workspace_id, e.project_id, e.diary_date, e.version DESC
        )
        SELECT dr.schedule_item_id,
               count(*) AS approved_days, min(dr.diary_date) AS first_on,
               max(dr.diary_date) AS last_on
        FROM latest l
        JOIN diary_revisions dr
          ON (dr.workspace_id,dr.project_id,dr.diary_date,dr.revision)
           = (l.workspace_id,l.project_id,l.diary_date,l.revision)
        WHERE l.state='approved' AND dr.schedule_item_id=ANY(%s)
        GROUP BY dr.schedule_item_id""", (*project, cutoff, as_of, item_ids)).fetchall()
    return {row["schedule_item_id"]: row for row in rows}


def _percent(installed, line):
    if installed is None or line is None or line <= 0:
        return None
    return format((installed * HUNDRED / line).quantize(TENTH, rounding=ROUND_HALF_UP), "f")


def _progress_row(row, activity, as_of):
    measured = row["boq_unit"] is not None and row["line_quantity"] is not None
    line = Decimal(row["line_quantity"]) if measured else None
    reported = bool(row["released_versions"])
    installed = Decimal(row["installed_quantity"]) if reported and row["installed_quantity"] is not None else None
    if row["boq_item_id"] is None:
        state = "unlinked"
    elif not measured:
        state = "unmeasured"
    elif not reported:
        state = "no_data"
    else:
        state = "reported"
    complete = measured and installed is not None and line is not None and installed >= line

    active = activity.get(row["schedule_item_id"])
    approved_days = active["approved_days"] if active else 0
    overdue = as_of > row["finish_on"]
    reasons = []
    if overdue and not complete:
        if row["kind"] == "milestone":
            reasons.append("milestone_overdue")
        else:
            if approved_days == 0:
                reasons.append("no_diary_activity")
            if measured:
                reasons.append("insufficient_quantity")
            elif approved_days > 0:
                reasons.append("unverified_completion")
    return {
        "schedule_item_id": row["schedule_item_id"],
        "position": row["position"],
        "title": row["title"],
        "kind": row["kind"],
        "boq_item_id": row["boq_item_id"],
        "boq_code": row["boq_code"],
        "boq_name": row["boq_name"],
        "boq_unit": row["boq_unit"],
        "planned_start_on": row["start_on"],
        "planned_finish_on": row["finish_on"],
        "activity": {
            "approved_days": approved_days,
            "first_on": active["first_on"] if active else None,
            "last_on": active["last_on"] if active else None,
            "label": ACTIVITY_LABEL,
        },
        "quantity": {
            "state": state,
            "line_quantity": format(line, ".3f") if line is not None else None,
            "installed_quantity": format(installed, ".3f") if installed is not None else None,
            "unit": row["boq_unit"],
            "progress_percent": _percent(installed, line),
            "over_measured": bool(installed is not None and line is not None and installed > line),
            "label": QUANTITY_LABEL if measured else None,
        },
        "completion": "quantity" if complete else "unverified",
        "delay": {
            "overdue": overdue,
            "delayed": bool(reasons),
            "days_overdue": (as_of - row["finish_on"]).days if overdue else None,
            "reasons": reasons,
            "as_of": as_of,
        },
    }


def read(db, scope, *, revision=None, as_of=None, limit=50, after=None, session_hash=None):
    if revision is not None and (type(revision) is not int or not 1 <= revision <= MAX_REVISION):
        raise MaterialError(400, "Invalid schedule revision")
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise MaterialError(400, "Invalid progress page")
    if after is not None and (type(after) is not int or not 0 <= after <= MAX_LIMIT):
        raise MaterialError(400, "Invalid progress page")
    if as_of is None:
        as_of = business_today()
    elif type(as_of) is not date:
        as_of = as_of_date(as_of)
    cutoff = cutoff_at(as_of)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        current = _current(db, project)
        current_revision = current["revision"] if current else 0
        if revision is not None and revision > current_revision:
            raise MaterialError(404, "Unknown schedule revision")
        selected = current if revision is None else _selected(db, project, revision)
        result = {"role": role, "project_name": project_name, "as_of": as_of,
                  "as_of_cutoff": cutoff.isoformat(),
                  "current_revision": current_revision,
                  "schedule_revision": selected["revision"] if selected else None,
                  "boq_version": selected["boq_version"] if selected else None,
                  "labels": {"quantity": QUANTITY_LABEL, "activity": ACTIVITY_LABEL},
                  "items": [], "delays": [], "after": None}
        if selected is None:
            return result
        rows = _rows(db, project, selected, limit, after, cutoff, as_of)
        page = rows[:limit]
        activity = _activity(db, project, [row["schedule_item_id"] for row in page], cutoff, as_of)
        items = [_progress_row(row, activity, as_of) for row in page]
        result["items"] = items
        # The delay list is the delayed subset of this page; every row carries
        # its own flag, so paging the rows pages the delay list too.
        result["delays"] = [item for item in items if item["delay"]["delayed"]]
        result["after"] = page[-1]["position"] if len(rows) > limit else None
        return result
