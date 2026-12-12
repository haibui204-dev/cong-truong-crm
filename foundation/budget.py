"""Row 22: project budget lines with approved revision history and actual cost.

A budget line is one identity per BoQ work item (the immutable, unit-bearing
``boq_work_items`` id), pinned to the published BoQ version it was approved
against. Amounts live in append-only approved versions: version 1 is the
original approval; replacing it appends version N+1 with a mandatory reason and
its own approver/time, so every superseded amount and approval snapshot stays
readable and the head is unambiguous.

Cost is a read-model roll-up with exactly two source components, both
joined by ids and pinned versions (never by name or UoM), reported
separately and never conflated into a single "actual cost" (A3):

* recognized cost - recognized payables: each payable's exact claim
  revision is linked to certificates (``claim_certificate_links``), and each
  certificate pins the exact agreement line version whose ``boq_item_id``
  is the work item;
* commitments - every line of an ``issued`` purchase order pins its
  ``boq_item_id`` (draft orders are not commitments, cancelled orders are
  released).

``recognized_cost_vnd`` is the actual-cost basis; ``variance_vnd`` is
``budget_vnd - recognized_cost_vnd``. ``exposure_vnd`` (recognized +
commitments) and ``exposure_variance_vnd`` (budget - exposure) are shown
alongside so commitments never inflate actuals silently; ``actual_vnd``
remains only as a deprecated alias of recognized cost. The per-line source
rows enumerate every contributing payable/certificate link and
purchase-order line, so each component sums exactly with no unexplained
residual. All money is integer VND end to end; payable adjustments are a
payables-ledger correction and are deliberately not part of the recognized
cost basis. An optional ``as_of_cutoff`` bounds recognitions/issuances for
aligned as-of reads (Portfolio); the default read is current/live.
"""
from hashlib import sha256
import json
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .material_requests import MaterialError
from .claims import (_authorize, _expect, _lock, _receipt, _save_receipt, _short,
                     _uuid)

MAX_BODY = 64 * 1024
MAX_VND = 999_999_999_999


def _amount(value):
    if type(value) is not int or not 0 <= value <= MAX_VND:
        raise MaterialError(400, "Invalid budget amount")
    return value


def _parse_budget(record):
    _expect(record, {"action", "key", "boq_version", "work_item_id", "amount_vnd"},
            "Invalid budget fields")
    version = record["boq_version"]
    if type(version) is not int or version < 1:
        raise MaterialError(400, "Invalid BoQ version")
    return {"boq_version": version,
            "work_item_id": _uuid(record["work_item_id"], "Invalid work item"),
            "amount": _amount(record["amount_vnd"])}


def _parse_revise(record):
    _expect(record, {"action", "key", "budget_line_id", "expected_version",
                     "amount_vnd", "reason"}, "Invalid budget revision fields")
    expected = record["expected_version"]
    if type(expected) is not int or expected < 1:
        raise MaterialError(400, "Invalid expected budget version")
    return {"budget_line_id": _uuid(record["budget_line_id"], "Invalid budget line"),
            "expected_version": expected,
            "amount": _amount(record["amount_vnd"]),
            "reason": _short(record["reason"], 1000)}


def _version_payload(row):
    return {"version": int(row["version"]),
            "supersedes_version": None if row["supersedes_version"] is None
            else int(row["supersedes_version"]),
            "amount_vnd": int(row["amount_vnd"]),
            "reason": row["reason"],
            "approved_by": str(row["approved_by"]),
            "approved_at": row["approved_at"].isoformat()}


def _head(db, project, budget_line_id):
    return db.execute("""SELECT version, supersedes_version, amount_vnd, reason,
            approved_by, approved_at
        FROM budget_line_versions
        WHERE workspace_id=%s AND project_id=%s AND budget_line_id=%s
        ORDER BY version DESC LIMIT 1""",
                      (*project, budget_line_id)).fetchone()


def _create(db, scope, project, data, key, fingerprint):
    pinned = db.execute("""SELECT 1 FROM boq_lines
        WHERE workspace_id=%s AND project_id=%s AND version=%s AND work_item_id=%s""",
                        (*project, data["boq_version"], data["work_item_id"])).fetchone()
    if pinned is None:
        raise MaterialError(404, "Unknown work item in the published BoQ version")
    _lock(db, "budget-work-item",
          f"{project[0]}/{project[1]}/{data['work_item_id']}")
    if db.execute("""SELECT 1 FROM budget_lines
            WHERE workspace_id=%s AND project_id=%s AND work_item_id=%s""",
                  (*project, data["work_item_id"])).fetchone():
        raise MaterialError(409, "Work item already has a budget line")
    budget_line_id = uuid4()
    db.execute("""INSERT INTO budget_lines (workspace_id, project_id, id, work_item_id,
        boq_version, created_by) VALUES (%s,%s,%s,%s,%s,%s)""",
               (*project, budget_line_id, data["work_item_id"],
                data["boq_version"], scope.actor))
    approved = db.execute("""INSERT INTO budget_line_versions (workspace_id, project_id,
        budget_line_id, version, supersedes_version, amount_vnd, reason, approved_by)
        VALUES (%s,%s,%s,1,NULL,%s,NULL,%s)
        RETURNING version, supersedes_version, amount_vnd, reason, approved_by, approved_at""",
                          (*project, budget_line_id, data["amount"],
                           scope.actor)).fetchone()
    result = {"action": "budget", "budget_line_id": str(budget_line_id),
              "work_item_id": str(data["work_item_id"]),
              "boq_version": data["boq_version"], **_version_payload(approved)}
    _save_receipt(db, scope, project, "budget", key, fingerprint, result)
    return result


def _revise(db, scope, project, data, key, fingerprint):
    _lock(db, "budget-line",
          f"{project[0]}/{project[1]}/{data['budget_line_id']}")
    line = db.execute("""SELECT work_item_id FROM budget_lines
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                      (*project, data["budget_line_id"])).fetchone()
    if line is None:
        raise MaterialError(404, "Unknown budget line")
    head = _head(db, project, data["budget_line_id"])
    if int(head["version"]) != data["expected_version"]:
        raise MaterialError(409, "Budget line changed; reload the current version")
    approved = db.execute("""INSERT INTO budget_line_versions (workspace_id, project_id,
        budget_line_id, version, supersedes_version, amount_vnd, reason, approved_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING version, supersedes_version, amount_vnd, reason, approved_by, approved_at""",
                          (*project, data["budget_line_id"], data["expected_version"] + 1,
                           data["expected_version"], data["amount"], data["reason"],
                           scope.actor)).fetchone()
    result = {"action": "revise_budget",
              "budget_line_id": str(data["budget_line_id"]),
              "work_item_id": str(line["work_item_id"]),
              **_version_payload(approved)}
    _save_receipt(db, scope, project, "revise_budget", key, fingerprint, result)
    return result


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid budget command")
    action = record.get("action")
    if action == "budget":
        data = _parse_budget(record)
    elif action == "revise":
        data = _parse_revise(record)
    else:
        raise MaterialError(400, "Unknown budget action")
    key = _uuid(record["key"], "Invalid command key")
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _authorize(db, scope, manager=True, session_hash=session_hash)
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/commercial-command/' || %s, 4717))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                from .material_requests import _session
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if receipt.pop("fingerprint") != fingerprint:
                    raise MaterialError(409, "Commercial command key reused")
                return receipt["result"]
            if action == "budget":
                return _create(db, scope, project, data, key, fingerprint)
            return _revise(db, scope, project, data, key, fingerprint)
    except psycopg.errors.UniqueViolation as error:
        raise MaterialError(409, "Budget line already exists or was revised") from error


def _budget_lines(db, project):
    return db.execute("""SELECT b.id AS budget_line_id, b.work_item_id, b.boq_version,
            b.created_by, b.created_at, w.code AS work_item_code, w.unit,
            l.name AS work_item_name,
            v.version, v.supersedes_version, v.amount_vnd, v.reason,
            v.approved_by, v.approved_at
        FROM budget_lines b
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id) = (b.workspace_id, b.project_id, b.work_item_id)
        JOIN boq_lines l
          ON (l.workspace_id, l.project_id, l.version, l.work_item_id)
           = (b.workspace_id, b.project_id, b.boq_version, b.work_item_id)
        JOIN LATERAL (
            SELECT x.version, x.supersedes_version, x.amount_vnd, x.reason,
                   x.approved_by, x.approved_at
            FROM budget_line_versions x
            WHERE x.workspace_id=b.workspace_id AND x.project_id=b.project_id
              AND x.budget_line_id=b.id
            ORDER BY x.version DESC LIMIT 1
        ) v ON true
        WHERE b.workspace_id=%s AND b.project_id=%s
        ORDER BY w.code, b.id""", project).fetchall()


def _versions(db, project):
    rows = db.execute("""SELECT budget_line_id, version, supersedes_version, amount_vnd,
            reason, approved_by, approved_at
        FROM budget_line_versions
        WHERE workspace_id=%s AND project_id=%s
        ORDER BY budget_line_id, version""", project).fetchall()
    history = {}
    for row in rows:
        history.setdefault(row["budget_line_id"], []).append(_version_payload(row))
    return history


def _payable_sources(db, project, cutoff=None):
    """Every payable amount, attributed through its exact claim revision links.

    A claim revision's certificate links sum to the claim amount (migration 017
    trigger), and each certificate pins one agreement line version, so each link
    is an exact work-item component with no proportional split.
    """
    return db.execute("""SELECT p.id AS payable_id, p.claim_id, p.party_type,
            p.party_id AS counterparty_id, cm.certificate_id, cm.amount_vnd::bigint AS amount_vnd,
            av.boq_item_id AS work_item_id, av.boq_version
        FROM payables p
        JOIN claim_certificate_links cm
          ON (cm.workspace_id, cm.project_id, cm.claim_id, cm.revision)
           = (p.workspace_id, p.project_id, p.claim_id, p.claim_revision)
        JOIN certification_certificates c
          ON (c.workspace_id, c.project_id, c.id)
           = (cm.workspace_id, cm.project_id, cm.certificate_id)
        JOIN agreement_line_versions av
          ON (av.workspace_id, av.project_id, av.agreement_id, av.line_id, av.version)
           = (c.workspace_id, c.project_id, c.agreement_id, c.line_id, c.contract_version)
        WHERE p.workspace_id=%s AND p.project_id=%s
          AND (%s::timestamptz IS NULL OR p.recognized_at < %s)
        ORDER BY p.id, cm.certificate_id""", (*project, cutoff, cutoff)).fetchall()


def _purchase_sources(db, project, cutoff=None):
    return db.execute("""SELECT o.id AS purchase_order_id, o.code, o.supplier_id,
            l.id AS line_id, l.position, l.amount_vnd::bigint AS amount_vnd,
            l.boq_item_id AS work_item_id, l.boq_version
        FROM purchase_orders o
        JOIN purchase_order_lines l
          ON (l.workspace_id, l.project_id, l.order_id)
           = (o.workspace_id, o.project_id, o.id)
        WHERE o.workspace_id=%s AND o.project_id=%s AND o.state='issued'
          AND (%s::timestamptz IS NULL OR o.issued_at < %s)
        ORDER BY o.id, l.position""", (*project, cutoff, cutoff)).fetchall()


def _work_item_labels(db, project):
    return {row["work_item_id"]: row for row in db.execute("""
        SELECT w.id AS work_item_id, w.code AS work_item_code, w.unit,
               (SELECT l.name FROM boq_lines l
                WHERE l.workspace_id=w.workspace_id AND l.project_id=w.project_id
                  AND l.work_item_id=w.id
                ORDER BY l.version DESC LIMIT 1) AS work_item_name
        FROM boq_work_items w
        WHERE w.workspace_id=%s AND w.project_id=%s""", project).fetchall()}


def read(db, scope, session_hash=None, *, as_of_cutoff=None):
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        lines = _budget_lines(db, project)
        history = _versions(db, project)
        payables = _payable_sources(db, project, as_of_cutoff)
        orders = _purchase_sources(db, project, as_of_cutoff)
        labels = _work_item_labels(db, project)

        by_item = {}

        def bucket(work_item_id):
            return by_item.setdefault(work_item_id, {
                "recognized_payables_vnd": 0,
                "committed_purchase_orders_vnd": 0,
                "recognized_payables": [], "committed_purchase_orders": []})

        for row in payables:
            item = bucket(row["work_item_id"])
            item["recognized_payables_vnd"] += int(row["amount_vnd"])
            item["recognized_payables"].append({
                "payable_id": str(row["payable_id"]), "claim_id": str(row["claim_id"]),
                "party_type": row["party_type"],
                "counterparty_id": str(row["counterparty_id"]),
                "certificate_id": str(row["certificate_id"]),
                "amount_vnd": int(row["amount_vnd"]),
                "boq_version": int(row["boq_version"])})
        for row in orders:
            item = bucket(row["work_item_id"])
            item["committed_purchase_orders_vnd"] += int(row["amount_vnd"])
            item["committed_purchase_orders"].append({
                "purchase_order_id": str(row["purchase_order_id"]),
                "code": row["code"], "supplier_id": str(row["supplier_id"]),
                "line_id": str(row["line_id"]), "position": int(row["position"]),
                "amount_vnd": int(row["amount_vnd"]),
                "boq_version": int(row["boq_version"])})

        budget_by_item = {row["work_item_id"]: row for row in lines}
        items = sorted(set(budget_by_item) | set(by_item),
                       key=lambda item_id: ((budget_by_item.get(item_id) or
                                             labels.get(item_id) or {}).get("work_item_code")
                                            or "", str(item_id)))
        result_lines = []
        totals = {"budget_vnd": 0, "recognized_payables_vnd": 0,
                  "committed_purchase_orders_vnd": 0, "recognized_cost_vnd": 0,
                  "commitments_vnd": 0, "exposure_vnd": 0, "actual_vnd": 0,
                  "variance_vnd": 0, "exposure_variance_vnd": 0}
        for work_item_id in items:
            budget_row = budget_by_item.get(work_item_id)
            sources = by_item.get(work_item_id) or bucket(work_item_id)
            label = labels.get(work_item_id) or {}
            budget_vnd = int(budget_row["amount_vnd"]) if budget_row else 0
            recognized_cost = sources["recognized_payables_vnd"]
            commitments = sources["committed_purchase_orders_vnd"]
            exposure = recognized_cost + commitments
            row = {
                "budget_line_id": None if budget_row is None
                else str(budget_row["budget_line_id"]),
                "work_item_id": str(work_item_id),
                "work_item_code": (budget_row["work_item_code"] if budget_row
                                   else label.get("work_item_code")),
                "work_item_name": (budget_row["work_item_name"] if budget_row
                                   else label.get("work_item_name")),
                "unit": budget_row["unit"] if budget_row else label.get("unit"),
                "boq_version": None if budget_row is None
                else int(budget_row["boq_version"]),
                "budget_vnd": budget_vnd,
                "current_version": None if budget_row is None else {
                    "version": int(budget_row["version"]),
                    "supersedes_version": None
                    if budget_row["supersedes_version"] is None
                    else int(budget_row["supersedes_version"]),
                    "amount_vnd": int(budget_row["amount_vnd"]),
                    "reason": budget_row["reason"],
                    "approved_by": str(budget_row["approved_by"]),
                    "approved_at": budget_row["approved_at"].isoformat()},
                "history": [] if budget_row is None
                else history.get(budget_row["budget_line_id"], []),
                "recognized_payables_vnd": sources["recognized_payables_vnd"],
                "committed_purchase_orders_vnd": sources["committed_purchase_orders_vnd"],
                "recognized_cost_vnd": recognized_cost,
                "commitments_vnd": commitments,
                "exposure_vnd": exposure,
                # Deprecated alias of recognized cost (was recognized +
                # commitments, mislabeling commitments as actual cost).
                "actual_vnd": recognized_cost,
                "variance_vnd": budget_vnd - recognized_cost,
                "exposure_variance_vnd": budget_vnd - exposure,
                "sources": {"recognized_payables": sources["recognized_payables"],
                            "committed_purchase_orders": sources["committed_purchase_orders"]},
            }
            result_lines.append(row)
            for field in ("budget_vnd", "recognized_payables_vnd",
                          "committed_purchase_orders_vnd", "recognized_cost_vnd",
                          "commitments_vnd", "exposure_vnd", "actual_vnd",
                          "variance_vnd", "exposure_variance_vnd"):
                totals[field] += row[field]
        return {"role": role, "lines": result_lines, "totals": totals,
                "basis": "as_of" if as_of_cutoff is not None else "live",
                "as_of_cutoff": None if as_of_cutoff is None else as_of_cutoff.isoformat()
                if hasattr(as_of_cutoff, "isoformat") else str(as_of_cutoff)}


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, _uuid(key, "Invalid command key"))
        if receipt is None:
            raise MaterialError(404, "Unknown budget command")
        return receipt["result"]
