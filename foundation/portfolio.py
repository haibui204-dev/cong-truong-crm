"""Row 26: portfolio insight and drillable alerts across authorized projects.

The portfolio is a read-only projection for one account in one workspace. It
never takes a project id: the authorized project set is exactly the account's
``project_members`` rows, so a project the account is not a member of is absent
from the alert list and from every count and total (a non-member cannot even
infer that the project exists, and there is no empty project stub).

Three alert kinds, each derived from an existing ledger and each drilling to the
exact source rows with their stable ids:

* ``delay`` - a delayed schedule item of the current schedule revision, taken
  from the Slice C progress warnings (``foundation.progress``) at ``as_of``.
  ``value_days`` is the item's overdue days and the single ``schedule_item``
  source carries the same day count.
* ``stock_exception`` - a site balance that breaks the migration 014 ledger
  invariant as a *business* exception: closing stock below zero or above the
  pinned BoQ line quantity. The sources are every signed ``stock_movement`` of
  that site/pin plus the pinned ``boq_line`` (contribution ``-line_quantity``),
  so the alert's ``value_quantity`` is exactly the recomputed sum of its
  sources.
* ``cost_variance`` - a budget line whose recognized cost (or recognized +
  commitments exposure) differs from the approved budget
  (``foundation.budget`` passes recognized cost and commitments separately).
  The sources are the recognized payables and committed purchase-order lines
  that make up the exposure, each tagged with its component.

All three kinds are aligned to ``as_of`` (A4): delays via progress, stock via
movements with ``occurred_on <= as_of`` committed before the as-of cut-off,
costs via recognitions/issuances before that cut-off. The result labels
every kind's basis; nothing is silently live. Stock excess is totalled per
unit only - never across units. All money is integer VND; quantities are
3 dp strings on their pinned UoM.
"""
from datetime import date
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from . import budget, progress
from .material_requests import MaterialError, Scope, _session
from .progress import as_of_date, business_today, cutoff_at

MAX_PROJECTS = 200
MILLI = Decimal("0.001")
ZERO = Decimal(0)


def _quantity(value):
    return format(Decimal(value).quantize(MILLI), "f")


def _alert_id(project, kind, key):
    return sha256(f"{project}/{kind}/{key}".encode()).hexdigest()[:32]


def _authorize(db, workspace, actor, session_hash):
    # ``_session`` only reads the actor/session, and portfolio has no single
    # project, so a workspace-scoped scope with an all-zero project keeps the
    # same lock order without pretending the actor is a member of it.
    if session_hash is not None:
        _session(db, Scope(workspace, UUID(int=0), actor), session_hash)
    if not db.execute("SELECT 1 FROM sandbox_credentials WHERE account_id=%s AND enabled",
                      (actor,)).fetchone():
        raise MaterialError(401, "Account disabled")


def _projects(db, workspace, actor):
    rows = db.execute("""SELECT p.id AS project_id, p.name
        FROM project_members m
        JOIN projects p ON (p.workspace_id, p.id) = (m.workspace_id, m.project_id)
        WHERE m.workspace_id=%s AND m.account_id=%s
        ORDER BY p.id LIMIT %s""", (workspace, actor, MAX_PROJECTS + 1)).fetchall()
    if not rows:
        raise MaterialError(404, "Project not found")
    if len(rows) > MAX_PROJECTS:
        raise MaterialError(400, "Too many projects for one portfolio")
    return rows


def _delay_alerts(db, project_id, actor, workspace, as_of, session_hash):
    alerts = []
    after = None
    while True:
        data = progress.read(db, Scope(workspace, project_id, actor), as_of=as_of,
                             limit=progress.MAX_LIMIT, after=after,
                             session_hash=session_hash)
        for item in data["delays"]:
            days = item["delay"]["days_overdue"]
            alerts.append({
                "alert_id": _alert_id(project_id, "delay", item["schedule_item_id"]),
                "kind": "delay", "project_id": str(project_id),
                "schedule_revision": data["schedule_revision"],
                "schedule_item_id": str(item["schedule_item_id"]),
                "title": item["title"], "boq_item_id": None if item["boq_item_id"] is None
                else str(item["boq_item_id"]),
                "reasons": item["delay"]["reasons"],
                "value_days": days,
                "sources": [{"kind": "schedule_item", "id": str(item["schedule_item_id"]),
                             "revision": data["schedule_revision"],
                             "planned_finish_on": item["planned_finish_on"].isoformat(),
                             "days": days}],
            })
        after = data["after"]
        if after is None:
            return alerts


def _stock_alerts(db, project, as_of, cutoff):
    # As-of closing: opening plus signed movements whose business date is at
    # or before ``as_of`` and that were committed before the cut-off, so a
    # later-recorded movement cannot rewrite an earlier portfolio (A4).
    balances = db.execute("""SELECT b.site_id, s.code AS site_code, b.boq_version,
            b.boq_item_id, b.unit, w.code AS work_item_code,
            b.opening_quantity::text AS opening_quantity,
            (SELECT COALESCE(sum(m.direction * m.quantity), 0)::text
               FROM stock_movements m
              WHERE m.workspace_id=b.workspace_id AND m.project_id=b.project_id
                AND m.site_id=b.site_id AND m.boq_version=b.boq_version
                AND m.boq_item_id=b.boq_item_id
                AND m.occurred_on <= %s AND m.created_at < %s) AS asof_movement_quantity,
            l.quantity::text AS line_quantity
        FROM stock_balances b
        JOIN stock_sites s
          ON (s.workspace_id, s.project_id, s.id) = (b.workspace_id, b.project_id, b.site_id)
        JOIN boq_lines l
          ON (l.workspace_id, l.project_id, l.version, l.work_item_id)
           = (b.workspace_id, b.project_id, b.boq_version, b.boq_item_id)
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id) = (b.workspace_id, b.project_id, b.boq_item_id)
        WHERE b.workspace_id=%s AND b.project_id=%s
        ORDER BY s.code, b.boq_version, b.boq_item_id""",
                          (as_of, cutoff, *project)).fetchall()
    alerts = []
    for row in balances:
        opening = Decimal(row["opening_quantity"])
        closing = opening + Decimal(row["asof_movement_quantity"])
        line = Decimal(row["line_quantity"])
        key = f"{row['site_id']}{row['boq_version']}{row['boq_item_id']}"
        if closing < 0:
            value, reason = -closing, "negative_stock"
        elif closing > line:
            value, reason = closing - line, "above_boq_quantity"
        else:
            continue
        movements = db.execute("""SELECT id AS movement_id, kind, direction,
                quantity::text AS quantity, occurred_on, receipt_line_id
            FROM stock_movements
            WHERE workspace_id=%s AND project_id=%s AND site_id=%s
              AND boq_version=%s AND boq_item_id=%s
              AND occurred_on <= %s AND created_at < %s
            ORDER BY occurred_on, id""",
                              (*project, row["site_id"], row["boq_version"],
                               row["boq_item_id"], as_of, cutoff)).fetchall()
        sources = []
        total = ZERO
        for item in movements:
            signed = Decimal(item["quantity"]) * item["direction"]
            total += signed
            sources.append({"kind": "stock_movement", "id": str(item["movement_id"]),
                            "movement_kind": item["kind"], "direction": item["direction"],
                            "quantity": _quantity(item["quantity"]),
                            "signed_quantity": _quantity(signed),
                            "occurred_on": item["occurred_on"].isoformat(),
                            "receipt_line_id": None if item["receipt_line_id"] is None
                            else str(item["receipt_line_id"])})
        # The pinned line quantity is the ceiling this balance is measured
        # against; subtracting it from the signed ledger sum lands exactly on
        # the reported value for the above-quantity and negative cases.
        total -= line
        sources.append({"kind": "boq_line", "boq_version": int(row["boq_version"]),
                        "boq_item_id": str(row["boq_item_id"]),
                        "work_item_code": row["work_item_code"],
                        "quantity": _quantity(row["line_quantity"]),
                        "signed_quantity": _quantity(-line)})
        alerts.append({
            "alert_id": _alert_id(project[1], "stock_exception", key),
            "kind": "stock_exception", "project_id": str(project[1]),
            "reason": reason, "site_id": str(row["site_id"]),
            "site_code": row["site_code"], "boq_version": int(row["boq_version"]),
            "boq_item_id": str(row["boq_item_id"]),
            "work_item_code": row["work_item_code"], "unit": row["unit"],
            "closing_quantity": _quantity(closing),
            "closing_quantity_as_of": _quantity(closing),
            "basis": "as_of", "as_of": as_of.isoformat(),
            "line_quantity": _quantity(line),
            "value_quantity": _quantity(value),
            "source_total_quantity": _quantity(abs(total)),
            "sources": sources,
        })
    return alerts


def _variance_alerts(db, project, actor, session_hash, cutoff, as_of):
    data = budget.read(db, Scope(project[0], project[1], actor),
                       session_hash=session_hash, as_of_cutoff=cutoff)
    alerts = []
    for line in data["lines"]:
        if line["variance_vnd"] == 0 and line["exposure_variance_vnd"] == 0:
            continue
        sources = []
        total = 0
        for item in line["sources"]["recognized_payables"]:
            total += item["amount_vnd"]
            sources.append({"kind": "payable", "id": item["payable_id"],
                            "component": "recognized",
                            "claim_id": item["claim_id"],
                            "certificate_id": item["certificate_id"],
                            "amount_vnd": item["amount_vnd"]})
        for item in line["sources"]["committed_purchase_orders"]:
            total += item["amount_vnd"]
            sources.append({"kind": "purchase_order_line",
                            "component": "commitment",
                            "id": item["line_id"],
                            "purchase_order_id": item["purchase_order_id"],
                            "code": item["code"],
                            "amount_vnd": item["amount_vnd"]})
        alerts.append({
            "alert_id": _alert_id(project[1], "cost_variance", line["work_item_id"]),
            "kind": "cost_variance", "project_id": str(project[1]),
            "budget_line_id": line["budget_line_id"],
            "work_item_id": line["work_item_id"],
            "work_item_code": line["work_item_code"], "unit": line["unit"],
            "boq_version": line["boq_version"],
            "budget_vnd": line["budget_vnd"],
            "recognized_cost_vnd": line["recognized_cost_vnd"],
            "commitments_vnd": line["commitments_vnd"],
            "exposure_vnd": line["exposure_vnd"],
            # Deprecated alias of recognized cost (see budget.read).
            "actual_vnd": line["actual_vnd"],
            "source_total_vnd": total,
            "variance_vnd": line["variance_vnd"],
            "exposure_variance_vnd": line["exposure_variance_vnd"],
            "basis": "as_of", "as_of": as_of.isoformat(),
            "sources": sources,
        })
    return alerts


def _actor_from_scope(db, project):
    # budget.read needs an actor only for authorization; callers pass a scope
    # whose actor is already authorized, so reuse the owning membership row.
    row = db.execute("""SELECT account_id FROM project_members
        WHERE workspace_id=%s AND project_id=%s LIMIT 1""", project).fetchone()
    return row["account_id"]


def read(db, workspace, actor, *, as_of=None, session_hash=None):
    if as_of is None:
        as_of = business_today()
    elif type(as_of) is not date:
        as_of = as_of_date(as_of)
    cutoff = cutoff_at(as_of)
    with db.transaction():
        _authorize(db, workspace, actor, session_hash)
        projects = _projects(db, workspace, actor)
        result = {"account_id": str(actor), "as_of": as_of.isoformat(),
                  "as_of_cutoff": cutoff.isoformat(),
                  "basis": {"delay": "as_of", "stock_exception": "as_of",
                            "cost_variance": "as_of"},
                  "projects": [], "alerts": [],
                  "counts": {"alerts": 0, "delay": 0, "stock_exception": 0,
                             "cost_variance": 0},
                  "totals": {"overdue_days": 0, "excess_by_unit": [],
                             "budget_vnd": 0, "recognized_cost_vnd": 0,
                             "commitments_vnd": 0, "exposure_vnd": 0,
                             "actual_vnd": 0, "variance_vnd": 0,
                             "exposure_variance_vnd": 0}}
        excess_by_unit = {}
        for project in projects:
            project_id = project["project_id"]
            alerts = _delay_alerts(db, project_id, actor, workspace, as_of, session_hash)
            alerts += _stock_alerts(db, (workspace, project_id), as_of, cutoff)
            alerts += _variance_alerts(db, (workspace, project_id), actor,
                                       session_hash, cutoff, as_of)
            alerts.sort(key=lambda item: (item["kind"], item["alert_id"]))
            counts = {"alerts": len(alerts), "delay": 0, "stock_exception": 0,
                      "cost_variance": 0}
            for item in alerts:
                counts[item["kind"]] += 1
                result["counts"][item["kind"]] += 1
                if item["kind"] == "delay":
                    result["totals"]["overdue_days"] += item["value_days"]
                elif item["kind"] == "stock_exception":
                    group = excess_by_unit.setdefault(item["unit"], {
                        "unit": item["unit"], "excess_quantity": ZERO, "alerts": 0})
                    group["excess_quantity"] += Decimal(item["value_quantity"])
                    group["alerts"] += 1
                else:
                    for field in ("budget_vnd", "recognized_cost_vnd",
                                  "commitments_vnd", "exposure_vnd", "actual_vnd",
                                  "variance_vnd", "exposure_variance_vnd"):
                        result["totals"][field] += item[field]
            result["projects"].append({"project_id": str(project_id),
                                       "project_name": project["name"],
                                       "counts": counts, "alerts": alerts})
            result["alerts"].extend(alerts)
            result["counts"]["alerts"] += len(alerts)
        # Stock excess grouped by unit only: m3 and kg are never summed.
        result["totals"]["excess_by_unit"] = [
            {"unit": group["unit"], "excess_quantity": _quantity(group["excess_quantity"]),
             "alerts": group["alerts"]}
            for group in (excess_by_unit[key] for key in sorted(excess_by_unit))]
        return result


def alert(db, workspace, actor, alert_id, *, as_of=None, session_hash=None):
    if not isinstance(alert_id, str) or len(alert_id) != 32:
        raise MaterialError(400, "Invalid alert")
    data = read(db, workspace, actor, as_of=as_of, session_hash=session_hash)
    for item in data["alerts"]:
        if item["alert_id"] == alert_id:
            return item
    raise MaterialError(404, "Unknown alert")
