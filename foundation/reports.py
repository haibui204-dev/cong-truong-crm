"""Row 27: period quantity, acceptance, claim and payment reports.

One read-only projection per project and period. Physical quantities are
grouped by BoQ version, work item, unit, direction and (for acceptance)
party, agreement and contract version; there is deliberately **no total
across units, BoQ versions or lifecycle stages** (A1) - e.g. 4 m3 installed
and 3 kg certified never combine into 7 or 11. Money stages are kept apart:
``recognized`` (payables in period), ``verified`` (payment evidence in
period), ``allocated`` and ``outstanding``/``unallocated``, each with its
own total; the old top-level sum of claimed + paid (and of quantities +
acceptance) is removed. ``amount_vnd`` on a claims/payments item remains as
a compatibility alias of recognized/verified respectively.

Sections, each bounded by the Vietnam business date of the row's own date:

* ``quantities`` - effective released installed measurements (``diary_date``
  in period; only the latest version released strictly before the period
  cut-off counts. A successor committed before that instant replaces its
  predecessor; a pending or later successor does not).
* ``acceptance`` - accepted certification certificates (``decided_at`` date),
  preserving party_type/party_id, agreement, contract version and direction.
* ``claims`` - payables recognized in period (``recognized_at`` date), with
  adjustments and allocations counted only up to the period cut-off.
* ``payments`` - payment evidence with ``paid_on`` in period and verification
  strictly before the knowledge cut-off. The original view uses period end;
  an explicit ``verified_through`` requests a labelled verification restatement.
  Allocations remain bounded by the original period cut-off in both views.

The result carries its full scope (workspace/project ids, period,
``effective_at`` cut-off, ``export_version``) and the CSV export is generated
from the same result with project, period, source ids, revisions and
effective time on every row; quantity/money TOTAL rows are per group, never
across units or stages.
"""
import csv
from datetime import date
from decimal import Decimal
from io import StringIO
from uuid import UUID

from .claims import _authorize
from .effective_measurements import latest_released_before
from .material_requests import MaterialError
from .progress import FIRST_DAY, LAST_DAY, cutoff_at
from .payment_verification import verification_scope

MILLI = Decimal("0.001")
ZERO = Decimal(0)
VIETNAM = "Asia/Ho_Chi_Minh"
EXPORT_VERSION = "reports-v3"
CSV_COLUMNS = ("section", "key", "work_item_id", "boq_version", "unit", "party_type",
               "party_id", "quantity", "amount_vnd", "source_count",
               "project_id", "date_from", "date_to", "effective_at", "export_version",
               "source_ids", "revision", "direction", "agreement_id", "contract_version",
               "recognized_vnd", "adjustment_vnd", "allocated_vnd", "outstanding_vnd",
               "verified_vnd", "unallocated_vnd", "paid_on", "verified_at",
               "payment_view", "verified_through", "verification_cutoff")


def _quantity(value):
    return format(Decimal(value).quantize(MILLI), "f")


def _period(date_from, date_to):
    parsed = []
    for value in (date_from, date_to):
        try:
            day = date.fromisoformat(value)
        except (TypeError, ValueError):
            raise MaterialError(400, "Use YYYY-MM-DD dates")
        if day.isoformat() != value or not FIRST_DAY <= day <= LAST_DAY:
            raise MaterialError(400, "Use YYYY-MM-DD dates")
        parsed.append(day)
    if parsed[0] > parsed[1]:
        raise MaterialError(400, "Invalid report period")
    return parsed


def _quantities(db, project, start, end, cutoff):
    rows = db.execute(f"""SELECT q.boq_version, q.boq_item_id, q.unit, q.direction,
            sum(q.quantity)::text AS quantity, count(*) AS source_count,
            array_agg(q.id ORDER BY q.id) AS source_ids
        FROM quantity_measurements q
        WHERE q.workspace_id=%s AND q.project_id=%s
          AND q.diary_date BETWEEN %s AND %s
          AND {latest_released_before('q')}
        GROUP BY q.boq_version, q.boq_item_id, q.unit, q.direction
        ORDER BY q.boq_version, q.boq_item_id, q.unit, q.direction""",
                          (*project, start, end, cutoff, cutoff, cutoff)).fetchall()
    return [{"key": f"{row['boq_item_id']}|{row['unit']}|{row['direction']}",
             "work_item_id": str(row["boq_item_id"]),
             "boq_version": int(row["boq_version"]), "unit": row["unit"],
             "direction": row["direction"],
             "party_type": None, "party_id": None,
             "agreement_id": None, "contract_version": None, "claim_revision": None,
             "quantity": _quantity(row["quantity"]), "amount_vnd": None,
             "source_count": int(row["source_count"]),
             "source_ids": [str(item) for item in row["source_ids"]]} for row in rows]


def _acceptance(db, project, start, end):
    rows = db.execute("""SELECT av.boq_version, av.boq_item_id, c.uom AS unit,
            c.party_type, c.party_id, c.direction, c.agreement_id, c.line_id,
            c.contract_version,
            sum(c.quantity)::text AS quantity, count(*) AS source_count,
            array_agg(c.id ORDER BY c.id) AS source_ids
        FROM certification_certificates c
        JOIN agreement_line_versions av
          ON (av.workspace_id, av.project_id, av.agreement_id, av.line_id, av.version)
           = (c.workspace_id, c.project_id, c.agreement_id, c.line_id, c.contract_version)
        WHERE c.workspace_id=%s AND c.project_id=%s AND c.decision='accepted'
          AND (c.decided_at AT TIME ZONE %s)::date BETWEEN %s AND %s
        GROUP BY av.boq_version, av.boq_item_id, c.uom, c.party_type, c.party_id,
                 c.direction, c.agreement_id, c.line_id, c.contract_version
        ORDER BY av.boq_version, av.boq_item_id, c.uom, c.party_type, c.party_id,
                 c.contract_version""",
                          (*project, VIETNAM, start, end)).fetchall()
    return [{"key": (f"{row['boq_item_id']}|{row['unit']}|{row['direction']}|"
                     f"{row['party_type']}|{row['party_id']}|{row['agreement_id']}|"
                     f"{row['line_id']}|v{row['contract_version']}"),
             "work_item_id": str(row["boq_item_id"]),
             "boq_version": int(row["boq_version"]), "unit": row["unit"],
             "direction": row["direction"],
             "party_type": row["party_type"], "party_id": str(row["party_id"]),
             "agreement_id": str(row["agreement_id"]), "line_id": str(row["line_id"]),
             "contract_version": int(row["contract_version"]), "claim_revision": None,
             "quantity": _quantity(row["quantity"]), "amount_vnd": None,
             "source_count": int(row["source_count"]),
             "source_ids": [str(item) for item in row["source_ids"]]} for row in rows]


def _claims(db, project, start, end, cutoff):
    rows = db.execute("""SELECT p.id AS payable_id, p.claim_id, p.claim_revision,
            p.party_type, p.party_id,
            sum(p.amount_vnd)::bigint AS recognized_vnd,
            COALESCE((SELECT sum(a.delta_vnd) FROM payable_adjustments a
                       WHERE a.workspace_id=p.workspace_id AND a.project_id=p.project_id
                         AND a.payable_id=p.id AND a.status='approved'
                         AND a.approved_at < %s), 0)::bigint AS adjustment_vnd,
            COALESCE((SELECT sum(x.amount_vnd) FROM payable_allocations x
                       WHERE x.workspace_id=p.workspace_id AND x.project_id=p.project_id
                         AND x.payable_id=p.id AND x.allocated_at < %s), 0)::bigint AS allocated_vnd,
            count(*) AS source_count,
            array_agg(p.id ORDER BY p.id) AS source_ids
        FROM payables p
        WHERE p.workspace_id=%s AND p.project_id=%s
          AND (p.recognized_at AT TIME ZONE %s)::date BETWEEN %s AND %s
        GROUP BY p.workspace_id, p.project_id, p.id, p.claim_id,
                 p.claim_revision, p.party_type, p.party_id
        ORDER BY p.party_type, p.party_id, p.claim_id""",
                          (cutoff, cutoff, *project, VIETNAM, start, end)).fetchall()
    items = []
    for row in rows:
        recognized = int(row["recognized_vnd"])
        adjustment = int(row["adjustment_vnd"])
        allocated = int(row["allocated_vnd"])
        items.append({"key": str(row["claim_id"]), "work_item_id": None, "boq_version": None,
                      "unit": None, "direction": None,
                      "party_type": row["party_type"],
                      "party_id": str(row["party_id"]), "quantity": None,
                      "amount_vnd": recognized,
                      "recognized_vnd": recognized, "adjustment_vnd": adjustment,
                      "allocated_vnd": allocated,
                      "outstanding_vnd": recognized + adjustment - allocated,
                      "payable_id": str(row["payable_id"]),
                      "claim_revision": int(row["claim_revision"]),
                      "agreement_id": None, "contract_version": None,
                      "source_count": int(row["source_count"]),
                      "source_ids": [str(item) for item in row["source_ids"]]})
    return items


def _payments(db, project, start, end, cutoff, verification_cutoff):
    rows = db.execute("""SELECT e.counterparty_id, e.paid_on, e.amount_vnd::bigint AS amount_vnd,
            COALESCE((SELECT sum(x.amount_vnd) FROM payable_allocations x
                       WHERE x.workspace_id=e.workspace_id AND x.project_id=e.project_id
                         AND x.evidence_id=e.id AND x.allocated_at < %s), 0)::bigint AS allocated_vnd,
            e.id AS evidence_id, e.reference, e.verified_at
        FROM payment_evidence e
        WHERE e.workspace_id=%s AND e.project_id=%s AND e.paid_on BETWEEN %s AND %s
          AND e.verified_at < %s
        ORDER BY e.paid_on, e.id""",
                      (cutoff, *project, start, end, verification_cutoff)).fetchall()
    items = []
    for row in rows:
        verified = int(row["amount_vnd"])
        allocated = int(row["allocated_vnd"])
        items.append({"key": str(row["evidence_id"]), "work_item_id": None,
                      "boq_version": None, "unit": None, "direction": None,
                      "party_type": None,
                      "party_id": str(row["counterparty_id"]), "quantity": None,
                      "amount_vnd": verified, "verified_vnd": verified,
                      "allocated_vnd": allocated,
                      "unallocated_vnd": verified - allocated,
                      "agreement_id": None, "contract_version": None,
                      "claim_revision": None,
                      "paid_on": row["paid_on"].isoformat(),
                      "verified_at": row["verified_at"].isoformat(),
                      "reference": row["reference"], "source_count": 1,
                      "source_ids": [str(row["evidence_id"])]})
    return items


def _quantity_groups(items):
    """Per-(BoQ version, unit) and per-(BoQ version, line, unit) sums.

    No entry ever sums across a unit or a BoQ version."""
    by_version_unit, by_work_item = {}, {}
    for item in items:
        qty = Decimal(item["quantity"])
        ver = by_version_unit.setdefault((item["boq_version"], item["unit"]), {
            "boq_version": item["boq_version"], "unit": item["unit"],
            "quantity": ZERO, "source_count": 0})
        ver["quantity"] += qty
        ver["source_count"] += item["source_count"]
        work = by_work_item.setdefault(
            (item["boq_version"], item["work_item_id"], item["unit"]), {
                "boq_version": item["boq_version"], "work_item_id": item["work_item_id"],
                "unit": item["unit"], "quantity": ZERO, "source_count": 0})
        work["quantity"] += qty
        work["source_count"] += item["source_count"]
    for group in (*by_version_unit.values(), *by_work_item.values()):
        group["quantity"] = _quantity(group["quantity"])
    return ([by_version_unit[key] for key in sorted(by_version_unit)],
            [by_work_item[key] for key in sorted(by_work_item)])


def _section(items, *, quantities=False, stage=None):
    source_count = sum(item["source_count"] for item in items)
    if quantities:
        by_version_unit, by_work_item = _quantity_groups(items)
        return {"items": items,
                "totals": {"source_count": source_count,
                           "by_boq_version_unit": by_version_unit},
                "by_boq_version_unit": by_version_unit,
                "by_work_item": by_work_item}
    if stage == "claims":
        by_party = {}
        for item in items:
            entry = by_party.setdefault((item["party_type"], item["party_id"]), {
                "party_type": item["party_type"], "party_id": item["party_id"],
                "recognized_vnd": 0, "adjustment_vnd": 0, "allocated_vnd": 0,
                "outstanding_vnd": 0, "source_count": 0})
            for field in ("recognized_vnd", "adjustment_vnd", "allocated_vnd",
                          "outstanding_vnd"):
                entry[field] += item[field]
            entry["source_count"] += item["source_count"]
        totals = {"recognized_vnd": sum(i["recognized_vnd"] for i in items),
                  "adjustment_vnd": sum(i["adjustment_vnd"] for i in items),
                  "allocated_vnd": sum(i["allocated_vnd"] for i in items),
                  "outstanding_vnd": sum(i["outstanding_vnd"] for i in items),
                  "amount_vnd": sum(i["recognized_vnd"] for i in items),
                  "source_count": source_count,
                  "by_party": [by_party[key] for key in sorted(by_party)]}
        return {"items": items, "totals": totals}
    # payments
    by_party = {}
    for item in items:
        entry = by_party.setdefault(item["party_id"], {
            "party_type": None, "party_id": item["party_id"],
            "verified_vnd": 0, "allocated_vnd": 0, "unallocated_vnd": 0, "source_count": 0})
        for field in ("verified_vnd", "allocated_vnd", "unallocated_vnd"):
            entry[field] += item[field]
        entry["source_count"] += item["source_count"]
    totals = {"verified_vnd": sum(i["verified_vnd"] for i in items),
              "allocated_vnd": sum(i["allocated_vnd"] for i in items),
              "unallocated_vnd": sum(i["unallocated_vnd"] for i in items),
              "amount_vnd": sum(i["verified_vnd"] for i in items),
              "source_count": source_count,
              "by_party": [by_party[key] for key in sorted(by_party)]}
    return {"items": items, "totals": totals}


def read(db, scope, *, date_from, date_to, verified_through=None, session_hash=None):
    start, end = _period(date_from, date_to)
    cutoff = cutoff_at(end)
    verification_cutoff, payment_scope = verification_scope(end, verified_through)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                   project).fetchone()["name"]
        quantities = _section(_quantities(db, project, start, end, cutoff), quantities=True)
        acceptance = _section(_acceptance(db, project, start, end), quantities=True)
        claims = _section(_claims(db, project, start, end, cutoff), stage="claims")
        payments = _section(_payments(db, project, start, end, cutoff,
                                      verification_cutoff), stage="payments")
        sections = {"quantities": quantities, "acceptance": acceptance,
                    "claims": claims, "payments": payments}
        return {"role": role, "project_name": project_name,
                **payment_scope,
                "workspace_id": str(scope.workspace), "project_id": str(scope.project),
                "date_from": start.isoformat(), "date_to": end.isoformat(),
                "period": {"from": start.isoformat(), "to": end.isoformat()},
                "effective_at": cutoff.isoformat(), "as_of_cutoff": cutoff.isoformat(),
                "export_version": EXPORT_VERSION,
                "timezone": VIETNAM, "sections": sections,
                # Stage totals only: never quantities+acceptance, never
                # recognized+verified. claimed/paid are deprecated aliases.
                "totals": {"claimed_vnd": claims["totals"]["recognized_vnd"],
                           "recognized_vnd": claims["totals"]["recognized_vnd"],
                           "paid_vnd": payments["totals"]["verified_vnd"],
                           "verified_vnd": payments["totals"]["verified_vnd"]}}


def _scope_cells(result):
    return {"project_id": result.get("project_id") or "",
            "date_from": result.get("date_from") or "",
            "date_to": result.get("date_to") or "",
            "effective_at": result.get("effective_at") or result.get("as_of_cutoff") or "",
            "export_version": result.get("export_version") or EXPORT_VERSION,
            "payment_view": result.get("payment_view") or "",
            "verified_through": result.get("verified_through") or "",
            "verification_cutoff": result.get("verification_cutoff") or ""}


def _item_cells(name, item, scope):
    cells = {column: "" for column in CSV_COLUMNS}
    cells.update(scope)
    cells.update({
        "section": name, "key": item.get("key") or "",
        "work_item_id": item.get("work_item_id") or "",
        "boq_version": "" if item.get("boq_version") is None else str(item["boq_version"]),
        "unit": item.get("unit") or "", "party_type": item.get("party_type") or "",
        "party_id": item.get("party_id") or "",
        "quantity": item.get("quantity") or "",
        "amount_vnd": "" if item.get("amount_vnd") is None else str(item["amount_vnd"]),
        "source_count": str(item.get("source_count", "")),
        "source_ids": ";".join(item.get("source_ids") or []),
        "paid_on": item.get("paid_on") or "",
        "verified_at": item.get("verified_at") or "",
        "revision": "" if item.get("claim_revision") is None else str(item["claim_revision"]),
        "direction": item.get("direction") or "",
        "agreement_id": item.get("agreement_id") or "",
        "contract_version": "" if item.get("contract_version") is None
        else str(item["contract_version"]),
    })
    for field in ("recognized_vnd", "adjustment_vnd", "allocated_vnd", "outstanding_vnd",
                  "verified_vnd", "unallocated_vnd"):
        if item.get(field) is not None:
            cells[field] = str(item[field])
    return cells


def _total_rows(name, section, scope):
    """One TOTAL row per group (never across units or money stages).

    Each TOTAL row carries the union of its group's source ids so every
    exported figure stays traceable to its sources (A4); the empty-section
    fallback has no sources and therefore none.
    """
    base = {column: "" for column in CSV_COLUMNS}
    base.update(scope)
    base.update({"section": name, "key": "TOTAL"})

    def group_source_ids(matches):
        ids = []
        for item in section["items"]:
            if matches(item):
                ids.extend(item.get("source_ids") or [])
        return ";".join(dict.fromkeys(ids))

    if name in ("quantities", "acceptance"):
        groups = section["totals"].get("by_boq_version_unit") or []
        if not groups:
            return [{**base, "quantity": "0.000",
                     "source_count": str(section["totals"].get("source_count", 0))}]
        return [{**base, "boq_version": str(group["boq_version"]), "unit": group["unit"],
                 "quantity": group["quantity"],
                 "source_count": str(group["source_count"]),
                 "source_ids": group_source_ids(
                     lambda item, g=group: item.get("boq_version") == g["boq_version"]
                     and item.get("unit") == g["unit"])} for group in groups]
    groups = section["totals"].get("by_party") or []
    if not groups:
        row = {**base, "amount_vnd": "0", "source_count": str(section["totals"].get("source_count", 0))}
        for field in ("recognized_vnd", "adjustment_vnd", "allocated_vnd", "outstanding_vnd",
                      "verified_vnd", "unallocated_vnd"):
            if field in section["totals"]:
                row[field] = "0"
        return [row]
    rows = []
    for group in groups:
        row = {**base, "party_type": group.get("party_type") or "",
               "party_id": group.get("party_id") or "",
               "source_count": str(group.get("source_count", 0)),
               "source_ids": group_source_ids(
                   lambda item, g=group: (item.get("party_type") or "") == (g.get("party_type") or "")
                   and (item.get("party_id") or "") == (g.get("party_id") or ""))}
        if name == "claims":
            row.update({"amount_vnd": str(group["recognized_vnd"]),
                        "recognized_vnd": str(group["recognized_vnd"]),
                        "adjustment_vnd": str(group["adjustment_vnd"]),
                        "allocated_vnd": str(group["allocated_vnd"]),
                        "outstanding_vnd": str(group["outstanding_vnd"])})
        else:
            row.update({"amount_vnd": str(group["verified_vnd"]),
                        "verified_vnd": str(group["verified_vnd"]),
                        "allocated_vnd": str(group["allocated_vnd"]),
                        "unallocated_vnd": str(group["unallocated_vnd"])})
        rows.append(row)
    return rows


def csv_export(result):
    """The CSV mirror of a report: one row per JSON item plus per-group TOTAL rows."""
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    scope = _scope_cells(result)
    for name in ("quantities", "acceptance", "claims", "payments"):
        section = result["sections"][name]
        for item in section["items"]:
            writer.writerow(_item_cells(name, item, scope))
        for row in _total_rows(name, section, scope):
            writer.writerow(row)
    return buffer.getvalue().encode("utf-8")
