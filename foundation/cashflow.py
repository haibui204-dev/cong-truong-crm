"""Row 23: cash-flow read model: expected versus recorded by period/counterparty.

Expected amounts come from two source rows, each counted exactly once:

* an approved claim - the claim's latest revision whose latest decision snapshot
  is ``approve``; the row is dated by that approval decision;
* an issued purchase order - its commitment is the sum of its own line amounts
  (draft orders are not commitments; cancelled orders are released).

Recorded amounts come from the existing payment ledgers:

* receipts - verified owner advances (``advances.received_on``);
* disbursements - payment evidence with ``paid_on`` in period and verification
  strictly before the next Vietnam midnight after period end. An explicit
  ``verified_through`` requests a labelled verification-only restatement.

The period is an explicit inclusive business-date range supplied by the caller;
business dates are derived with the project's operating timezone
(``Asia/Ho_Chi_Minh``) so the same timestamptz rows always fall in the same
period regardless of the database session timezone. Every source row is grouped
by counterparty id (never by name or UoM), the row lists are returned alongside
the per-counterparty aggregates and the period totals, and the sums are exact
integer VND. Rows that are not expected amounts (unapproved claims, draft or
cancelled purchase orders) are reported as explicit exclusion counts instead of
being silently dropped.

Direction is explicit (A3): owner claims are expected inflow, subcontract
claims and issued purchase orders expected outflow; receipts and
disbursements are kept apart. The headline measures are the signed net
movement (receipts - disbursements) and the gross recorded volume
(receipts + disbursements) as separate fields - 10m in plus 10m out is a
signed movement of 0 with gross volume 20m, never a +20m "position".
Commitment relief on receipt/invoice, VAT, retention and correction
cut-offs remain open Finance decisions and are not invented here.
"""
from datetime import date, timedelta
import re

from .material_requests import MaterialError
from .claims import _authorize, _day
from .payment_verification import verification_scope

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


def _disbursements(db, project, start, end, verification_cutoff):
    return db.execute("""SELECT e.id AS evidence_id, e.counterparty_id, e.reference,
               e.amount_vnd::bigint AS amount_vnd, e.paid_on AS business_date,
               e.verified_at
        FROM payment_evidence e
        WHERE e.workspace_id=%s AND e.project_id=%s
          AND e.paid_on BETWEEN %s AND %s
          AND e.verified_at < %s
        ORDER BY e.paid_on, e.id""", (*project, start, end, verification_cutoff)).fetchall()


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


def read(db, scope, *, date_from, date_to, verified_through=None, session_hash=None):
    start, end = period(date_from, date_to)
    verification_cutoff, payment_scope = verification_scope(end, verified_through)
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        claims = _claims(db, project, start, end)
        orders = _purchase_orders(db, project, start, end)
        receipts = _receipts(db, project, start, end)
        disbursements = _disbursements(db, project, start, end, verification_cutoff)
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
            "paid_on": row["business_date"].isoformat(),
            "verified_at": row["verified_at"].isoformat(),
            "business_date": row["business_date"].isoformat(),
            "amount_vnd": int(row["amount_vnd"]),
            "direction": "disbursement",
        } for row in disbursements]

        # Finance measures (A3), kept separate and signed:
        # * expected_inflow_vnd  - owner claims (receivable direction);
        # * expected_outflow_vnd - subcontract claims + issued POs;
        # * signed_expected_net_vnd = inflow - outflow;
        # * signed_net_movement_vnd = receipts - disbursements (the signed
        #   cash change: 10m in + 10m out yields 0, not +20m);
        # * gross_recorded_volume_vnd = receipts + disbursements (20m above);
        # * recorded_vs_expected_variance_vnd = signed movement - signed
        #   expected net.
        # Compatibility aliases: expected_vnd = gross expected (in+out),
        # recorded_vnd = gross recorded volume, and net_position_vnd is
        # DEPRECATED as an alias of signed_net_movement_vnd (it previously
        # meant gross recorded - gross expected, which mislabels any period
        # with both receipts and disbursements). New consumers must use the
        # signed/gross pair.
        buckets = {}

        def bucket(counterparty_id):
            return buckets.setdefault(counterparty_id, {
                "expected_claims_vnd": 0, "expected_purchase_orders_vnd": 0,
                "expected_inflow_vnd": 0, "expected_outflow_vnd": 0,
                "receipts_vnd": 0, "disbursements_vnd": 0})

        for row in expected_rows:
            item = bucket(row["counterparty_id"])
            if row["kind"] == "claim":
                item["expected_claims_vnd"] += row["amount_vnd"]
            else:
                item["expected_purchase_orders_vnd"] += row["amount_vnd"]
            item["expected_inflow_vnd" if row["direction"] == "inflow"
                 else "expected_outflow_vnd"] += row["amount_vnd"]
        for row in recorded_rows:
            item = bucket(row["counterparty_id"])
            if row["kind"] == "advance":
                item["receipts_vnd"] += row["amount_vnd"]
            else:
                item["disbursements_vnd"] += row["amount_vnd"]

        def measures(item):
            signed_movement = item["receipts_vnd"] - item["disbursements_vnd"]
            signed_expected = item["expected_inflow_vnd"] - item["expected_outflow_vnd"]
            return {
                "expected_inflow_vnd": item["expected_inflow_vnd"],
                "expected_outflow_vnd": item["expected_outflow_vnd"],
                "signed_expected_net_vnd": signed_expected,
                "signed_net_movement_vnd": signed_movement,
                "gross_recorded_volume_vnd": (item["receipts_vnd"]
                                              + item["disbursements_vnd"]),
                "recorded_vs_expected_variance_vnd": signed_movement - signed_expected,
                # Deprecated aliases (see note above).
                "expected_vnd": (item["expected_inflow_vnd"]
                                 + item["expected_outflow_vnd"]),
                "recorded_vnd": item["receipts_vnd"] + item["disbursements_vnd"],
                "net_position_vnd": signed_movement,
            }

        counterparties = []
        totals = {"expected_claims_vnd": 0, "expected_purchase_orders_vnd": 0,
                  "expected_inflow_vnd": 0, "expected_outflow_vnd": 0,
                  "signed_expected_net_vnd": 0, "receipts_vnd": 0,
                  "disbursements_vnd": 0, "signed_net_movement_vnd": 0,
                  "gross_recorded_volume_vnd": 0,
                  "recorded_vs_expected_variance_vnd": 0,
                  "expected_vnd": 0, "recorded_vnd": 0, "net_position_vnd": 0}
        for counterparty_id, item in buckets.items():
            party = parties.get(counterparty_id) or {}
            row_measures = measures(item)
            counterparties.append({
                "counterparty_id": str(counterparty_id),
                "name": party.get("name"), "role": party.get("role"),
                "expected_claims_vnd": item["expected_claims_vnd"],
                "expected_purchase_orders_vnd": item["expected_purchase_orders_vnd"],
                "receipts_vnd": item["receipts_vnd"],
                "disbursements_vnd": item["disbursements_vnd"],
                **row_measures,
            })
            for field in ("expected_claims_vnd", "expected_purchase_orders_vnd",
                          "receipts_vnd", "disbursements_vnd"):
                totals[field] += item[field]
            for field, value in row_measures.items():
                totals[field] += value
        counterparties.sort(key=lambda row: ((row["name"] or ""),
                                             row["counterparty_id"]))
        return {"role": role,
                **payment_scope,
                "period": {"from": start.isoformat(), "to": end.isoformat()},
                "business_timezone": BUSINESS_TIMEZONE,
                "expected_rows": expected_rows,
                "recorded_rows": recorded_rows,
                "counterparties": counterparties,
                "totals": totals,
                "excluded_counts": excluded}
