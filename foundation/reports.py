"""Row 27: period quantity, acceptance, claim and payment reports.

One read-only projection per project and period. Every section lists its source
rows by stable id (BoQ version + work item + UoM, certificate id, claim id,
payment-evidence id) and every reported total is the arithmetic sum of those
rows: ``sum(items) == totals`` for quantities, acceptance, claims and payments,
and the per-work-item and per-UoM breakdowns sum to the same total. Grouping is
always by pinned ids and units, never by name, so two BoQ versions or two units
that happen to share a name can never be merged.

Sections, each bounded by the Vietnam business date of the row's own date:

* ``quantities`` - current released installed measurements (``diary_date`` in
  period); superseded versions and committed cross-ID predecessors are not
  reported. A pending replacement leaves the predecessor current.
* ``acceptance`` - accepted certification certificates (``decided_at`` date).
* ``claims`` - payables recognized from approved claim revisions
  (``recognized_at`` date); ``amount_vnd`` is the recognized obligation.
* ``payments`` - verified payment evidence (``paid_on``).

The CSV export is generated from the same rows with a fixed column set, so a
CSV row and its JSON row carry identical cells; each section ends with a
``TOTAL`` row. An empty period returns every section header and zero totals -
never an error and never another project's rows.
"""
from datetime import date
from decimal import Decimal
from io import StringIO
from uuid import UUID

from .claims import _authorize
from .material_requests import MaterialError
from .progress import FIRST_DAY, LAST_DAY

MILLI = Decimal("0.001")
ZERO = Decimal(0)
VIETNAM = "Asia/Ho_Chi_Minh"
CSV_COLUMNS = ("section", "key", "work_item_id", "boq_version", "unit", "party_type",
               "party_id", "quantity", "amount_vnd", "source_count")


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


def _quantities(db, project, start, end):
    rows = db.execute("""SELECT q.boq_version, q.boq_item_id, q.unit,
            sum(q.quantity)::text AS quantity, count(*) AS source_count,
            array_agg(q.id ORDER BY q.id) AS source_ids
        FROM quantity_measurements q
        WHERE q.workspace_id=%s AND q.project_id=%s AND q.state='released'
          AND q.diary_date BETWEEN %s AND %s
          AND NOT EXISTS (SELECT 1 FROM measurement_replacements r
              WHERE r.workspace_id=q.workspace_id AND r.project_id=q.project_id
                AND r.predecessor_measurement_id=q.id AND r.committed_at IS NOT NULL)
        GROUP BY q.boq_version, q.boq_item_id, q.unit
        ORDER BY q.boq_version, q.boq_item_id, q.unit""",
                          (*project, start, end)).fetchall()
    return [{"key": f"{row['boq_item_id']}|{row['unit']}",
             "work_item_id": str(row["boq_item_id"]),
             "boq_version": int(row["boq_version"]), "unit": row["unit"],
             "party_type": None, "party_id": None,
             "quantity": _quantity(row["quantity"]), "amount_vnd": None,
             "source_count": int(row["source_count"]),
             "source_ids": [str(item) for item in row["source_ids"]]} for row in rows]


def _acceptance(db, project, start, end):
    rows = db.execute("""SELECT av.boq_version, av.boq_item_id, c.uom AS unit,
            sum(c.quantity)::text AS quantity, count(*) AS source_count,
            array_agg(c.id ORDER BY c.id) AS source_ids
        FROM certification_certificates c
        JOIN agreement_line_versions av
          ON (av.workspace_id, av.project_id, av.agreement_id, av.line_id, av.version)
           = (c.workspace_id, c.project_id, c.agreement_id, c.line_id, c.contract_version)
        WHERE c.workspace_id=%s AND c.project_id=%s AND c.decision='accepted'
          AND (c.decided_at AT TIME ZONE %s)::date BETWEEN %s AND %s
        GROUP BY av.boq_version, av.boq_item_id, c.uom
        ORDER BY av.boq_version, av.boq_item_id, c.uom""",
                          (*project, VIETNAM, start, end)).fetchall()
    return [{"key": f"{row['boq_item_id']}|{row['unit']}",
             "work_item_id": str(row["boq_item_id"]),
             "boq_version": int(row["boq_version"]), "unit": row["unit"],
             "party_type": None, "party_id": None,
             "quantity": _quantity(row["quantity"]), "amount_vnd": None,
             "source_count": int(row["source_count"]),
             "source_ids": [str(item) for item in row["source_ids"]]} for row in rows]


def _claims(db, project, start, end):
    rows = db.execute("""SELECT p.claim_id, p.claim_revision, p.party_type, p.party_id,
            p.amount_vnd::bigint AS amount_vnd, count(*) AS source_count,
            array_agg(p.id ORDER BY p.id) AS source_ids
        FROM payables p
        WHERE p.workspace_id=%s AND p.project_id=%s
          AND (p.recognized_at AT TIME ZONE %s)::date BETWEEN %s AND %s
        GROUP BY p.claim_id, p.claim_revision, p.party_type, p.party_id, p.amount_vnd
        ORDER BY p.party_type, p.party_id, p.claim_id""",
                          (*project, VIETNAM, start, end)).fetchall()
    return [{"key": str(row["claim_id"]), "work_item_id": None, "boq_version": None,
             "unit": None, "party_type": row["party_type"],
             "party_id": str(row["party_id"]), "quantity": None,
             "amount_vnd": int(row["amount_vnd"]), "claim_revision": int(row["claim_revision"]),
             "source_count": int(row["source_count"]),
             "source_ids": [str(item) for item in row["source_ids"]]} for row in rows]


def _payments(db, project, start, end):
    rows = db.execute("""SELECT e.counterparty_id, e.paid_on, e.amount_vnd::bigint AS amount_vnd,
            e.id AS evidence_id, e.reference
        FROM payment_evidence e
        WHERE e.workspace_id=%s AND e.project_id=%s AND e.paid_on BETWEEN %s AND %s
        ORDER BY e.paid_on, e.id""", (*project, start, end)).fetchall()
    items = []
    for row in rows:
        items.append({"key": str(row["evidence_id"]), "work_item_id": None,
                      "boq_version": None, "unit": None, "party_type": None,
                      "party_id": str(row["counterparty_id"]), "quantity": None,
                      "amount_vnd": int(row["amount_vnd"]),
                      "paid_on": row["paid_on"].isoformat(),
                      "reference": row["reference"], "source_count": 1,
                      "source_ids": [str(row["evidence_id"])]})
    return items


def _section(items, *, quantities=False):
    if quantities:
        total = sum((Decimal(item["quantity"]) for item in items), ZERO)
        totals = {"quantity": _quantity(total),
                  "source_count": sum(item["source_count"] for item in items)}
        by_work_item, by_unit = {}, {}
        for item in items:
            by_work_item[item["work_item_id"]] = (
                by_work_item.get(item["work_item_id"], ZERO) + Decimal(item["quantity"]))
            by_unit[item["unit"]] = by_unit.get(item["unit"], ZERO) + Decimal(item["quantity"])
        return {"items": items, "totals": totals,
                "by_work_item": [{"work_item_id": key, "quantity": _quantity(value)}
                                 for key, value in sorted(by_work_item.items())],
                "by_unit": [{"unit": key, "quantity": _quantity(value)}
                            for key, value in sorted(by_unit.items())]}
    totals = {"amount_vnd": sum(item["amount_vnd"] for item in items),
              "source_count": sum(item["source_count"] for item in items)}
    return {"items": items, "totals": totals}


def read(db, scope, *, date_from, date_to, session_hash=None):
    start, end = _period(date_from, date_to)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        quantities = _section(_quantities(db, project, start, end), quantities=True)
        acceptance = _section(_acceptance(db, project, start, end), quantities=True)
        claims = _section(_claims(db, project, start, end))
        payments = _section(_payments(db, project, start, end))
        sections = {"quantities": quantities, "acceptance": acceptance,
                    "claims": claims, "payments": payments}
        total_quantity = (Decimal(quantities["totals"]["quantity"])
                          + Decimal(acceptance["totals"]["quantity"]))
        total_amount = claims["totals"]["amount_vnd"] + payments["totals"]["amount_vnd"]
        return {"role": role, "project_name": project_name,
                "date_from": start.isoformat(), "date_to": end.isoformat(),
                "timezone": VIETNAM, "sections": sections,
                "totals": {"quantity": _quantity(total_quantity),
                           "claimed_vnd": claims["totals"]["amount_vnd"],
                           "paid_vnd": payments["totals"]["amount_vnd"],
                           "amount_vnd": total_amount}}


def csv_export(result):
    """The CSV mirror of a report: one row per JSON item plus a TOTAL row."""
    buffer = StringIO()
    buffer.write(",".join(CSV_COLUMNS) + "\n")
    for name in ("quantities", "acceptance", "claims", "payments"):
        section = result["sections"][name]
        for item in section["items"]:
            cells = [name, item["key"], item["work_item_id"] or "",
                     "" if item["boq_version"] is None else str(item["boq_version"]),
                     item["unit"] or "", item["party_type"] or "", item["party_id"] or "",
                     item["quantity"] or "",
                     "" if item["amount_vnd"] is None else str(item["amount_vnd"]),
                     str(item["source_count"])]
            buffer.write(",".join(cells) + "\n")
        if name in ("quantities", "acceptance"):
            cells = [name, "TOTAL", "", "", "", "", "", section["totals"]["quantity"], "",
                     str(section["totals"]["source_count"])]
        else:
            cells = [name, "TOTAL", "", "", "", "", "", "",
                     str(section["totals"]["amount_vnd"]),
                     str(section["totals"]["source_count"])]
        buffer.write(",".join(cells) + "\n")
    return buffer.getvalue().encode("utf-8")
