"""Row 23: cash-flow read model: expected versus recorded by period/counterparty.

Expected amounts come from two source rows, each counted exactly once:

* an approved claim - the claim's latest revision whose latest decision snapshot
  is ``approve``; the row is dated by that approval decision;
* an issued purchase order - its commitment is the sum of its own line amounts
  (draft orders are not commitments; cancelled orders are released).

Recorded amounts come from the existing payment ledgers:

* receipts - verified owner advances (``advances.received_on``);
* disbursements - verified payment evidence (``payment_evidence.paid_on``).

The period is an explicit inclusive business-date range supplied by the caller;
business dates are derived with the project's operating timezone
(``Asia/Ho_Chi_Minh``) so the same timestamptz rows always fall in the same
period regardless of the database session timezone. Every source row is grouped
by counterparty id (never by name or UoM), the row lists are returned alongside
the per-counterparty aggregates and the period totals, and the sums are exact
integer VND. Rows that are not expected amounts (unapproved claims, draft or
cancelled purchase orders) are reported as explicit exclusion counts instead of
being silently dropped.
"""
from datetime import date, timedelta
import re

from .material_requests import MaterialError
from .claims import _authorize, _day

BUSINESS_TIMEZONE = "Asia/Ho_Chi_Minh"
MAX_SPAN_DAYS = 366


def period(date_from, date_to):
    start = _day(date_from)
    end = _day(date_to)
    if end < start:
        raise MaterialError(400, "Cash-flow period ends before it starts")
    if end - start > timedelta(days=MAX_SPAN_DAYS):
        raise MaterialError(400, "Cash-flow period is too long")
    return start, end


def _claims(db, project, start, end):
    return db.execute("""WITH head AS (
            SELECT r.claim_id, r.revision, r.amount_vnd
            FROM claim_revisions r
            JOIN (SELECT claim_id, max(revision) AS revision
                  FROM claim_revisions
                  WHERE workspace_id=%s AND project_id=%s
                  GROUP BY claim_id) h
              ON h.claim_id=r.claim_id AND h.revision=r.revision
            WHERE r.workspace_id=%s AND r.project_id=%s
        ), latest AS (
            SELECT DISTINCT ON (claim_id, revision) claim_id, revision, action, decided_at
            FROM claim_decisions
            WHERE workspace_id=%s AND project_id=%s
            ORDER BY claim_id, revision, seq DESC
        )
        SELECT c.id AS claim_id, c.party_type, c.party_id AS counterparty_id,
               h.revision, h.amount_vnd::bigint AS amount_vnd,
               (d.decided_at AT TIME ZONE %s)::date AS business_date
        FROM payment_claims c
        JOIN head h ON h.claim_id=c.id
        JOIN latest d ON d.claim_id=c.id AND d.revision=h.revision
        WHERE c.workspace_id=%s AND c.project_id=%s AND d.action='approve'
          AND (d.decided_at AT TIME ZONE %s)::date BETWEEN %s AND %s
        ORDER BY d.decided_at, c.id""",
                      (project[0], project[1], project[0], project[1],
                       project[0], project[1], BUSINESS_TIMEZONE,
                       project[0], project[1], BUSINESS_TIMEZONE, start, end)).fetchall()


def _purchase_orders(db, project, start, end):
    return db.execute("""SELECT o.id AS purchase_order_id, o.code, o.supplier_id,
               COALESCE(sum(l.amount_vnd), 0)::bigint AS amount_vnd,
               count(l.id)::integer AS line_count,
               (o.issued_at AT TIME ZONE %s)::date AS business_date
        FROM purchase_orders o
        LEFT JOIN purchase_order_lines l
          ON (l.workspace_id, l.project_id, l.order_id)
           = (o.workspace_id, o.project_id, o.id)
        WHERE o.workspace_id=%s AND o.project_id=%s AND o.state='issued'
          AND (o.issued_at AT TIME ZONE %s)::date BETWEEN %s AND %s
        GROUP BY o.id, o.code, o.supplier_id, o.issued_at
        ORDER BY o.issued_at, o.id""",
                      (BUSINESS_TIMEZONE, project[0], project[1], BUSINESS_TIMEZONE,
                       start, end)).fetchall()


def _receipts(db, project, start, end):
    return db.execute("""SELECT a.id AS advance_id, a.counterparty_id, a.agreement_id,
               a.amount_vnd::bigint AS amount_vnd, a.received_on AS business_date
        FROM advances a
        WHERE a.workspace_id=%s AND a.project_id=%s
          AND a.received_on BETWEEN %s AND %s
        ORDER BY a.received_on, a.id""", (*project, start, end)).fetchall()


def _disbursements(db, project, start, end):
    return db.execute("""SELECT e.id AS evidence_id, e.counterparty_id, e.reference,
               e.amount_vnd::bigint AS amount_vnd, e.paid_on AS business_date
        FROM payment_evidence e
        WHERE e.workspace_id=%s AND e.project_id=%s
          AND e.paid_on BETWEEN %s AND %s
        ORDER BY e.paid_on, e.id""", (*project, start, end)).fetchall()


def _excluded(db, project, start, end):
    rejected = db.execute("""WITH head AS (
            SELECT claim_id, max(revision) AS revision FROM claim_revisions
            WHERE workspace_id=%s AND project_id=%s GROUP BY claim_id
        ), latest AS (
            SELECT DISTINCT ON (claim_id, revision) claim_id, revision, action, decided_at
            FROM claim_decisions
            WHERE workspace_id=%s AND project_id=%s
            ORDER BY claim_id, revision, seq DESC
        )
        SELECT count(*)::integer AS n
        FROM head h
        JOIN latest d ON d.claim_id=h.claim_id AND d.revision=h.revision
        WHERE d.action<>'approve'
          AND (d.decided_at AT TIME ZONE %s)::date BETWEEN %s AND %s""",
                         (project[0], project[1], project[0], project[1],
                          BUSINESS_TIMEZONE, start, end)).fetchone()["n"]
    undecided = db.execute("""SELECT count(*)::integer AS n FROM payment_claims c
        WHERE c.workspace_id=%s AND c.project_id=%s
          AND NOT EXISTS (SELECT 1 FROM claim_decisions d
                          WHERE d.workspace_id=c.workspace_id AND d.project_id=c.project_id
                            AND d.claim_id=c.id)""", project).fetchone()["n"]
    draft = db.execute("""SELECT count(*)::integer AS n FROM purchase_orders
        WHERE workspace_id=%s AND project_id=%s AND state='draft'""",
                       project).fetchone()["n"]
    cancelled = db.execute("""SELECT count(*)::integer AS n FROM purchase_orders
        WHERE workspace_id=%s AND project_id=%s AND state='cancelled'
          AND (issued_at AT TIME ZONE %s)::date BETWEEN %s AND %s""",
                           (project[0], project[1], BUSINESS_TIMEZONE,
                            start, end)).fetchone()["n"]
    return {"claims_not_approved_in_period": int(rejected),
            "claims_without_decision": int(undecided),
            "purchase_orders_draft": int(draft),
            "purchase_orders_cancelled_in_period": int(cancelled)}


def _parties(db, project):
    return {row["id"]: row for row in db.execute("""
        SELECT p.id, p.role, o.name
        FROM project_counterparties p
        JOIN counterparty_organizations o
          ON (o.workspace_id, o.id) = (p.workspace_id, p.organization_id)
        WHERE p.workspace_id=%s AND p.project_id=%s""", project).fetchall()}


def read(db, scope, *, date_from, date_to, session_hash=None):
    start, end = period(date_from, date_to)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        claims = _claims(db, project, start, end)
        orders = _purchase_orders(db, project, start, end)
        receipts = _receipts(db, project, start, end)
        disbursements = _disbursements(db, project, start, end)
        parties = _parties(db, project)
        excluded = _excluded(db, project, start, end)

        expected_rows = [{
            "kind": "claim", "source_id": str(row["claim_id"]),
            "revision": int(row["revision"]),
            "party_type": row["party_type"],
            "counterparty_id": str(row["counterparty_id"]),
            "business_date": row["business_date"].isoformat(),
            "amount_vnd": int(row["amount_vnd"]),
            "direction": "inflow" if row["party_type"] == "owner" else "outflow",
        } for row in claims] + [{
            "kind": "purchase_order", "source_id": str(row["purchase_order_id"]),
            "code": row["code"], "counterparty_id": str(row["supplier_id"]),
            "business_date": row["business_date"].isoformat(),
            "amount_vnd": int(row["amount_vnd"]),
            "line_count": int(row["line_count"]),
            "direction": "outflow",
        } for row in orders]
        recorded_rows = [{
            "kind": "advance", "source_id": str(row["advance_id"]),
            "counterparty_id": str(row["counterparty_id"]),
            "agreement_id": str(row["agreement_id"]),
            "business_date": row["business_date"].isoformat(),
            "amount_vnd": int(row["amount_vnd"]),
            "direction": "receipt",
        } for row in receipts] + [{
            "kind": "payment_evidence", "source_id": str(row["evidence_id"]),
            "counterparty_id": str(row["counterparty_id"]),
            "reference": row["reference"],
            "business_date": row["business_date"].isoformat(),
            "amount_vnd": int(row["amount_vnd"]),
            "direction": "disbursement",
        } for row in disbursements]

        buckets = {}

        def bucket(counterparty_id):
            return buckets.setdefault(counterparty_id, {
                "expected_claims_vnd": 0, "expected_purchase_orders_vnd": 0,
                "receipts_vnd": 0, "disbursements_vnd": 0})

        for row in expected_rows:
            item = bucket(row["counterparty_id"])
            if row["kind"] == "claim":
                item["expected_claims_vnd"] += row["amount_vnd"]
            else:
                item["expected_purchase_orders_vnd"] += row["amount_vnd"]
        for row in recorded_rows:
            item = bucket(row["counterparty_id"])
            if row["kind"] == "advance":
                item["receipts_vnd"] += row["amount_vnd"]
            else:
                item["disbursements_vnd"] += row["amount_vnd"]

        counterparties = []
        totals = {"expected_claims_vnd": 0, "expected_purchase_orders_vnd": 0,
                  "expected_vnd": 0, "receipts_vnd": 0, "disbursements_vnd": 0,
                  "recorded_vnd": 0, "net_position_vnd": 0}
        for counterparty_id, item in buckets.items():
            expected = item["expected_claims_vnd"] + item["expected_purchase_orders_vnd"]
            recorded = item["receipts_vnd"] + item["disbursements_vnd"]
            party = parties.get(counterparty_id) or {}
            counterparties.append({
                "counterparty_id": str(counterparty_id),
                "name": party.get("name"), "role": party.get("role"),
                "expected_claims_vnd": item["expected_claims_vnd"],
                "expected_purchase_orders_vnd": item["expected_purchase_orders_vnd"],
                "expected_vnd": expected,
                "receipts_vnd": item["receipts_vnd"],
                "disbursements_vnd": item["disbursements_vnd"],
                "recorded_vnd": recorded,
                # Recorded minus expected: an outstanding commitment stays negative.
                "net_position_vnd": recorded - expected,
            })
            totals["expected_claims_vnd"] += item["expected_claims_vnd"]
            totals["expected_purchase_orders_vnd"] += item["expected_purchase_orders_vnd"]
            totals["receipts_vnd"] += item["receipts_vnd"]
            totals["disbursements_vnd"] += item["disbursements_vnd"]
        totals["expected_vnd"] = (totals["expected_claims_vnd"]
                                  + totals["expected_purchase_orders_vnd"])
        totals["recorded_vnd"] = totals["receipts_vnd"] + totals["disbursements_vnd"]
        totals["net_position_vnd"] = totals["recorded_vnd"] - totals["expected_vnd"]
        counterparties.sort(key=lambda row: ((row["name"] or ""),
                                             row["counterparty_id"]))
        return {"role": role,
                "period": {"from": start.isoformat(), "to": end.isoformat()},
                "business_timezone": BUSINESS_TIMEZONE,
                "expected_rows": expected_rows,
                "recorded_rows": recorded_rows,
                "counterparties": counterparties,
                "totals": totals,
                "excluded_counts": excluded}
