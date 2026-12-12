"""Rows 19-20: payment claims over certificates, advances and settlement recovery.

Claims cite certificates only (ADR-28 §4) and never touch installed work. A
claim identity owns append-only revisions; each revision cites certificate IDs
with integer VND amounts that add up to the claim amount and can never exceed a
certificate's certified amount (certificate quantity times the exact agreement
line version rate). Lifecycle: submit -> return with a mandatory reason ->
amend as a distinct revision -> resubmit -> approve. Every decision is an
append-only actor/time snapshot; an approved revision can never be overwritten.

OD-2/OD-3 (owner decisions, 2026-12-12): whoever returns or approves a
revision must be independent of everyone who prepared, amended or submitted
any revision of the claim -- claim-wide, at any amount, enforced
in-transaction before the decision row is inserted (403, leaving no decision
row and no receipt). Identity today is `accounts.id` (`sandbox_credentials`
is one row per account with a unique login and there is no person-linkage
column), so the comparison is by distinct `account_id` via
`_actor_identity`; person-level enforcement across multiple accounts awaits
the Workstream C SSO subject, which that one helper will swap to.

Advances are integer VND against one counterparty/agreement. A settlement
records its own value and applies advance lines; one advance can be applied at
most once (database unique constraint), so its outstanding recovery balance is
explicit. Exact command replay returns the stored receipt unchanged. Claims do
not create payables or payments: recognition and allocation belong to S5-003.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .claims_pilot import CLAIM_ACTION
from .material_requests import MaterialError, _membership, _session, _short

MAX_BODY = 64 * 1024
MAX_VND = 999_999_999_999
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 100
PARTY_TYPES = ("owner", "subcontract")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _expect(record, fields, message):
    if not isinstance(record, dict) or set(record) != fields:
        raise MaterialError(400, message)


def _uuid(value, message="Invalid identifier"):
    if not isinstance(value, str):
        raise MaterialError(400, message)
    try:
        return UUID(value)
    except (ValueError, AttributeError) as error:
        raise MaterialError(400, message) from error


def _vnd(value, message="Invalid VND amount"):
    if type(value) is not int or not 1 <= value <= MAX_VND:
        raise MaterialError(400, message)
    return value


def _day(value):
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise MaterialError(400, "Invalid business date")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise MaterialError(400, "Invalid business date") from error


def _party_type(value):
    if value not in PARTY_TYPES:
        raise MaterialError(400, "Invalid party type")
    return value


def _links(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise MaterialError(400, "Claim certificate links are required")
    links = []
    seen = set()
    for item in value:
        _expect(item, {"certificate_id", "amount_vnd"}, "Invalid claim certificate link")
        certificate_id = _uuid(item["certificate_id"], "Invalid certificate identifier")
        if certificate_id in seen:
            raise MaterialError(400, "Duplicate claim certificate link")
        seen.add(certificate_id)
        links.append({"certificate_id": certificate_id,
                      "amount_vnd": _vnd(item["amount_vnd"], "Invalid claim link amount")})
    return links


def _authorize(db, scope, *, manager=False, session_hash=None):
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


def _lock(db, kind, token):
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/commercial/' || %s || '/' || %s, 4716))""", (kind, token))


def _receipt(db, scope, key):
    return db.execute("""SELECT action, fingerprint, result FROM commercial_commands
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _save_receipt(db, scope, project, action, key, fingerprint, result):
    db.execute("""INSERT INTO commercial_commands
        (workspace_id, project_id, actor_id, command_key, action, fingerprint, result)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (*project, scope.actor, key, action, fingerprint, Jsonb(result)))


def _party(db, project, party_type, party_id):
    row = db.execute("""SELECT p.role, o.name FROM project_counterparties p
        JOIN counterparty_organizations o
          ON (o.workspace_id, o.id) = (p.workspace_id, p.organization_id)
        WHERE p.workspace_id=%s AND p.project_id=%s AND p.id=%s""",
                     (*project, party_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown counterparty")
    if party_type == "owner" and row["role"] != "client":
        raise MaterialError(409, "Owner claim requires a client counterparty")
    if party_type == "subcontract" and row["role"] not in ("supplier", "subcontractor"):
        raise MaterialError(409, "Subcontract claim requires a supplier or subcontractor")
    return row


def _certificate(db, project, certificate_id):
    row = db.execute("""SELECT c.id, c.party_type, c.party_id, c.uom,
            c.quantity::text AS quantity, lv.rate_vnd::text AS rate
        FROM certification_certificates c
        JOIN agreement_line_versions lv
          ON (lv.workspace_id, lv.project_id, lv.agreement_id, lv.line_id, lv.version)
           = (c.workspace_id, c.project_id, c.agreement_id, c.line_id, c.contract_version)
        WHERE c.workspace_id=%s AND c.project_id=%s AND c.id=%s""",
                       (*project, certificate_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown certificate")
    certified = Decimal(row["quantity"]) * Decimal(row["rate"])
    if certified != certified.to_integral_value():
        raise MaterialError(409, "Certificate certified amount is not integral VND")
    return {**row, "certified_vnd": int(certified)}


def _claimed(db, project, certificate_id):
    return int(db.execute("""WITH latest AS (
            SELECT DISTINCT ON (d.claim_id, d.revision) d.claim_id, d.revision, d.action
            FROM claim_decisions d
            WHERE d.workspace_id=%s AND d.project_id=%s
            ORDER BY d.claim_id, d.revision, d.seq DESC)
        SELECT COALESCE(sum(l.amount_vnd), 0)::bigint AS total
        FROM claim_certificate_links l
        JOIN latest d USING (claim_id, revision)
        WHERE l.workspace_id=%s AND l.project_id=%s AND l.certificate_id=%s
          AND d.action IN ('submit', 'approve')""",
                        (*project, *project, certificate_id)).fetchone()["total"])


def _claim(db, project, claim_id):
    row = db.execute("""SELECT id, party_type, party_id, created_by, created_at
        FROM payment_claims WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                     (*project, claim_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown claim")
    return row


def _actor_identity(scope):
    """Separation-of-duties identity key for the acting account (OD-2/OD-3).

    Today `accounts.id` is the only person identifier available:
    `sandbox_credentials` holds one row per account with a unique login and
    there is no person-linkage column, so distinct `account_id` is the
    enforced approximation. Workstream C SSO replaces this key with the
    one-subject-per-person identity; this single helper is the swap point,
    so person-level enforcement ("even through another account") lands
    here without touching the callers.
    """
    return scope.actor


def _require_independent_decider(db, scope, project, claim_id, pilot=None):
    """OD-3: a decider must be independent of the claim's preparers.

    Claim-wide, not revision-scoped: anyone who ever created the claim,
    authored/amended any revision (`claim_revisions.actor_id`, which also
    covers creation of revision 1) or submitted any revision
    (`claim_decisions` action='submit') may not return or approve any
    revision of this claim, at any amount. A prior returner is not a
    preparer and may later approve. Called from the decision handlers --
    i.e. inside the transaction, after `_authorize`, the command lock and
    the receipt lookup in `change()` (so an exact committed replay by the
    original approver still returns its receipt), under the per-claim
    lock, and before any decision row or receipt is written. Denial is
    403 (the claim is visible to project managers; the action is
    forbidden, per OD-8) and leaves no decision row and no receipt.
    """
    identity = _actor_identity(scope)
    prepared = db.execute("""SELECT
        EXISTS (SELECT 1 FROM payment_claims c
                WHERE c.workspace_id=%s AND c.project_id=%s AND c.id=%s
                  AND c.created_by=%s)
        OR EXISTS (SELECT 1 FROM claim_revisions r
                WHERE r.workspace_id=%s AND r.project_id=%s AND r.claim_id=%s
                  AND r.actor_id=%s)
        OR EXISTS (SELECT 1 FROM claim_decisions d
                WHERE d.workspace_id=%s AND d.project_id=%s AND d.claim_id=%s
                  AND d.action='submit' AND d.actor_id=%s) AS prepared""",
                          (*project, claim_id, identity, *project, claim_id, identity,
                           *project, claim_id, identity)).fetchone()["prepared"]
    if prepared:
        raise MaterialError(403, "Claim decision requires an independent manager")
    if pilot is not None:
        # In the isolated pilot, resolve every contributor account to a
        # canonical person. Read claim-wide history under the same claim lock.
        participants = db.execute("""SELECT created_by AS account_id FROM payment_claims
            WHERE workspace_id=%s AND project_id=%s AND id=%s
            UNION
            SELECT actor_id FROM claim_revisions
            WHERE workspace_id=%s AND project_id=%s AND claim_id=%s
            UNION
            SELECT actor_id FROM claim_decisions
            WHERE workspace_id=%s AND project_id=%s AND claim_id=%s AND action='submit'""",
                                  (*project, claim_id) * 3).fetchall()
        pilot.require_independent(scope, (row["account_id"] for row in participants))


def _header(db, project, claim_id):
    return db.execute("""SELECT r.revision, r.supersedes_revision, r.amount_vnd, r.note,
            r.reason, r.actor_id, r.created_at,
            (SELECT d.action FROM claim_decisions d
             WHERE d.workspace_id=r.workspace_id AND d.project_id=r.project_id
               AND d.claim_id=r.claim_id AND d.revision=r.revision
             ORDER BY d.seq DESC LIMIT 1) AS action
        FROM claim_revisions r
        WHERE r.workspace_id=%s AND r.project_id=%s AND r.claim_id=%s
        ORDER BY r.revision DESC LIMIT 1""", (*project, claim_id)).fetchone()


def _links_of(db, project, claim_id, revision):
    return db.execute("""SELECT certificate_id, amount_vnd FROM claim_certificate_links
        WHERE workspace_id=%s AND project_id=%s AND claim_id=%s AND revision=%s
        ORDER BY certificate_id""", (*project, claim_id, revision)).fetchall()


def _decisions_of(db, project, claim_id, revision):
    return db.execute("""SELECT seq, action, actor_id, decided_at, reason
        FROM claim_decisions
        WHERE workspace_id=%s AND project_id=%s AND claim_id=%s AND revision=%s
        ORDER BY seq""", (*project, claim_id, revision)).fetchall()


def _state(decisions):
    return {"submit": "submitted", "return": "returned", "approve": "approved"}.get(
        decisions[-1]["action"], "draft") if decisions else "draft"


def _validated_links(db, project, party_type, party_id, amount, links):
    """Every cited certificate belongs to the claim party and covers its link."""
    cited = {}
    total = 0
    for link in links:
        certificate = _certificate(db, project, link["certificate_id"])
        if (certificate["party_type"], certificate["party_id"]) != (party_type, party_id):
            raise MaterialError(409, "Certificate belongs to another party")
        if link["amount_vnd"] > certificate["certified_vnd"]:
            raise MaterialError(409, "Claim link exceeds the certificate certified amount")
        cited[link["certificate_id"]] = certificate
        total += link["amount_vnd"]
    if total != amount:
        raise MaterialError(409, "Claim amount must equal the cited certificate amounts")
    return cited


def _insert_links(db, project, claim_id, revision, links):
    for link in links:
        db.execute("""INSERT INTO claim_certificate_links
            (workspace_id, project_id, claim_id, revision, certificate_id, amount_vnd)
            VALUES (%s,%s,%s,%s,%s,%s)""",
                   (*project, claim_id, revision, link["certificate_id"], link["amount_vnd"]))


def _hold_capacity(db, project, links, *, projected=True):
    """Re-check the shared certificate ceiling under serialized locks."""
    for link in sorted(links, key=lambda item: str(item["certificate_id"])):
        certificate = _certificate(db, project, link["certificate_id"])
        used = _claimed(db, project, link["certificate_id"])
        if projected:
            used += link["amount_vnd"]
        if used > certificate["certified_vnd"]:
            raise MaterialError(409, "Claim exceeds the certificate certified amount")


def _lock_certificates(db, project, links):
    for link in sorted(links, key=lambda item: str(item["certificate_id"])):
        _lock(db, "certificate", f"{project[0]}/{project[1]}/{link['certificate_id']}")


def _result(db, project, claim_id, revision, action):
    row = _header(db, project, claim_id)
    decisions = _decisions_of(db, project, claim_id, revision)
    return {"action": action, "claim_id": str(claim_id), "revision": revision,
            "amount_vnd": row["amount_vnd"], "state": _state(decisions),
            "decisions": [{"seq": item["seq"], "action": item["action"],
                           "actor_id": str(item["actor_id"]),
                           "decided_at": item["decided_at"].isoformat(),
                           "reason": item["reason"]} for item in decisions]}


def _create(db, scope, project, data, key, fingerprint):
    _party(db, project, data["party_type"], data["party_id"])
    _validated_links(db, project, data["party_type"], data["party_id"], data["amount"],
                     data["links"])
    claim_id = uuid4()
    db.execute("""INSERT INTO payment_claims (workspace_id, project_id, id, party_type,
        party_id, created_by) VALUES (%s,%s,%s,%s,%s,%s)""",
               (*project, claim_id, data["party_type"], data["party_id"], scope.actor))
    db.execute("""INSERT INTO claim_revisions (workspace_id, project_id, claim_id, revision,
        amount_vnd, note, actor_id) VALUES (%s,%s,%s,1,%s,%s,%s)""",
               (*project, claim_id, data["amount"], data["note"], scope.actor))
    _insert_links(db, project, claim_id, 1, data["links"])
    result = _result(db, project, claim_id, 1, "create")
    _save_receipt(db, scope, project, "create", key, fingerprint, result)
    return result


def _submit(db, scope, project, data, key, fingerprint):
    _lock(db, "claim", f"{project[0]}/{project[1]}/{data['claim_id']}")
    _claim(db, project, data["claim_id"])
    row = _header(db, project, data["claim_id"])
    if row is None or row["revision"] != data["revision"]:
        raise MaterialError(409, "Claim changed; reload before retry")
    decisions = _decisions_of(db, project, data["claim_id"], data["revision"])
    if _state(decisions) != "draft":
        raise MaterialError(409, "Only a draft claim revision can be submitted")
    links = _links_of(db, project, data["claim_id"], data["revision"])
    _lock_certificates(db, project, links)
    _hold_capacity(db, project, links)
    db.execute("""INSERT INTO claim_decisions (workspace_id, project_id, claim_id, revision,
        seq, action, actor_id, command_key, fingerprint)
        VALUES (%s,%s,%s,%s,1,'submit',%s,%s,%s)""",
               (*project, data["claim_id"], data["revision"], scope.actor, key, fingerprint))
    result = _result(db, project, data["claim_id"], data["revision"], "submit")
    _save_receipt(db, scope, project, "submit", key, fingerprint, result)
    return result


def _return(db, scope, project, data, key, fingerprint, pilot=None):
    _lock(db, "claim", f"{project[0]}/{project[1]}/{data['claim_id']}")
    _claim(db, project, data["claim_id"])
    row = _header(db, project, data["claim_id"])
    if row is None or row["revision"] != data["revision"]:
        raise MaterialError(409, "Claim changed; reload before retry")
    decisions = _decisions_of(db, project, data["claim_id"], data["revision"])
    if _state(decisions) != "submitted":
        raise MaterialError(409, "Only a submitted claim revision can be returned")
    _require_independent_decider(db, scope, project, data["claim_id"], pilot)
    links = _links_of(db, project, data["claim_id"], data["revision"])
    _lock_certificates(db, project, links)
    db.execute("""INSERT INTO claim_decisions (workspace_id, project_id, claim_id, revision,
        seq, action, actor_id, reason, command_key, fingerprint)
        VALUES (%s,%s,%s,%s,%s,'return',%s,%s,%s,%s)""",
               (*project, data["claim_id"], data["revision"], decisions[-1]["seq"] + 1,
                scope.actor, data["reason"], key, fingerprint))
    result = _result(db, project, data["claim_id"], data["revision"], "return")
    _save_receipt(db, scope, project, "return", key, fingerprint, result)
    return result


def _amend(db, scope, project, data, key, fingerprint):
    _lock(db, "claim", f"{project[0]}/{project[1]}/{data['claim_id']}")
    claim = _claim(db, project, data["claim_id"])
    row = _header(db, project, data["claim_id"])
    if row is None or row["revision"] != data["expected_revision"]:
        raise MaterialError(409, "Claim changed; reload before retry")
    decisions = _decisions_of(db, project, data["claim_id"], data["expected_revision"])
    if _state(decisions) != "returned":
        raise MaterialError(409, "Only a returned claim can be amended")
    _validated_links(db, project, claim["party_type"], claim["party_id"], data["amount"],
                     data["links"])
    revision = row["revision"] + 1
    db.execute("""INSERT INTO claim_revisions (workspace_id, project_id, claim_id, revision,
        supersedes_revision, amount_vnd, note, reason, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, data["claim_id"], revision, row["revision"], data["amount"],
                data["note"], data["reason"], scope.actor))
    _insert_links(db, project, data["claim_id"], revision, data["links"])
    result = _result(db, project, data["claim_id"], revision, "amend")
    _save_receipt(db, scope, project, "amend", key, fingerprint, result)
    return result


def _approve(db, scope, project, data, key, fingerprint, pilot=None):
    _lock(db, "claim", f"{project[0]}/{project[1]}/{data['claim_id']}")
    _claim(db, project, data["claim_id"])
    row = _header(db, project, data["claim_id"])
    if row is None or row["revision"] != data["revision"]:
        raise MaterialError(409, "Claim changed; reload before retry")
    decisions = _decisions_of(db, project, data["claim_id"], data["revision"])
    if _state(decisions) != "submitted":
        raise MaterialError(409, "Only a submitted claim revision can be approved")
    _require_independent_decider(db, scope, project, data["claim_id"], pilot)
    links = _links_of(db, project, data["claim_id"], data["revision"])
    _lock_certificates(db, project, links)
    _hold_capacity(db, project, links, projected=False)
    decision = db.execute("""INSERT INTO claim_decisions (workspace_id, project_id, claim_id,
        revision, seq, action, actor_id, reason, command_key, fingerprint)
        VALUES (%s,%s,%s,%s,%s,'approve',%s,%s,%s,%s) RETURNING decided_at""",
                          (*project, data["claim_id"], data["revision"],
                           decisions[-1]["seq"] + 1, scope.actor, data["note"], key,
                           fingerprint)).fetchone()
    result = {**_result(db, project, data["claim_id"], data["revision"], "approve"),
              "approved_by": str(scope.actor), "approved_at": decision["decided_at"].isoformat()}
    _save_receipt(db, scope, project, "approve", key, fingerprint, result)
    return result


def _counterparty(db, project, counterparty_id):
    row = db.execute("""SELECT 1 FROM project_counterparties
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                     (*project, counterparty_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown counterparty")


def _advance(db, scope, project, data, key, fingerprint):
    _counterparty(db, project, data["counterparty_id"])
    row = db.execute("""SELECT counterparty_id FROM agreements
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                     (*project, data["agreement_id"])).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown agreement")
    if row["counterparty_id"] != data["counterparty_id"]:
        raise MaterialError(409, "Agreement belongs to another counterparty")
    advance_id = uuid4()
    db.execute("""INSERT INTO advances (workspace_id, project_id, id, counterparty_id,
        agreement_id, amount_vnd, received_on, note, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, advance_id, data["counterparty_id"], data["agreement_id"],
                data["amount"], data["received_on"], data["note"], scope.actor))
    result = {"action": "advance", "advance_id": str(advance_id),
              "counterparty_id": str(data["counterparty_id"]),
              "agreement_id": str(data["agreement_id"]), "amount_vnd": data["amount"],
              "received_on": data["received_on"].isoformat(), "applied_vnd": 0,
              "outstanding_vnd": data["amount"]}
    _save_receipt(db, scope, project, "advance", key, fingerprint, result)
    return result


def _settlement(db, scope, project, data, key, fingerprint):
    _counterparty(db, project, data["counterparty_id"])
    row = db.execute("""SELECT counterparty_id FROM agreements
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                     (*project, data["agreement_id"])).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown agreement")
    if row["counterparty_id"] != data["counterparty_id"]:
        raise MaterialError(409, "Agreement belongs to another counterparty")
    settlement_id = uuid4()
    applied = []
    total = 0
    for application in data["applications"]:
        advance = db.execute("""SELECT counterparty_id, agreement_id, amount_vnd, received_on
            FROM advances WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                             (*project, application["advance_id"])).fetchone()
        if advance is None:
            raise MaterialError(404, "Unknown advance")
        if (advance["counterparty_id"], advance["agreement_id"]) != \
                (data["counterparty_id"], data["agreement_id"]):
            raise MaterialError(409, "Advance belongs to another contract")
        if db.execute("""SELECT 1 FROM settlement_advance_applications
                WHERE workspace_id=%s AND project_id=%s AND advance_id=%s""",
                      (*project, application["advance_id"])).fetchone():
            raise MaterialError(409, "Advance was already applied")
        if application["amount_vnd"] > advance["amount_vnd"]:
            raise MaterialError(409, "Application exceeds the advance amount")
        total += application["amount_vnd"]
        applied.append({"advance_id": application["advance_id"],
                        "amount_vnd": application["amount_vnd"],
                        "outstanding_vnd": advance["amount_vnd"] - application["amount_vnd"]})
    if total > data["amount"]:
        raise MaterialError(409, "Applications exceed the settlement amount")
    db.execute("""INSERT INTO settlements (workspace_id, project_id, id, counterparty_id,
        agreement_id, amount_vnd, settled_on, note, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, settlement_id, data["counterparty_id"], data["agreement_id"],
                data["amount"], data["settled_on"], data["note"], scope.actor))
    for application in data["applications"]:
        db.execute("""INSERT INTO settlement_advance_applications
            (workspace_id, project_id, settlement_id, advance_id, amount_vnd, actor_id)
            VALUES (%s,%s,%s,%s,%s,%s)""",
                   (*project, settlement_id, application["advance_id"],
                    application["amount_vnd"], scope.actor))
    result = {"action": "settlement", "settlement_id": str(settlement_id),
              "counterparty_id": str(data["counterparty_id"]),
              "agreement_id": str(data["agreement_id"]), "amount_vnd": data["amount"],
              "settled_on": data["settled_on"].isoformat(),
              "applied_vnd": total, "applied": [
                  {**item, "advance_id": str(item["advance_id"])} for item in applied]}
    _save_receipt(db, scope, project, "settlement", key, fingerprint, result)
    return result


def _parse_create(record):
    _expect(record, {"action", "key", "party_type", "party_id", "amount_vnd",
                     "certificates", "note"}, "Invalid claim fields")
    note = record["note"]
    return {"party_type": _party_type(record["party_type"]),
            "party_id": _uuid(record["party_id"], "Invalid counterparty"),
            "amount": _vnd(record["amount_vnd"], "Invalid claim amount"),
            "links": _links(record["certificates"]),
            "note": None if note is None else _short(note, 1000)}


def _parse_decision(record, *, reason: bool, note: bool):
    fields = {"action", "key", "claim_id", "revision"} | ({"reason"} if reason else set()) \
        | ({"note"} if note else set())
    _expect(record, fields, "Invalid claim decision fields")
    result = {"claim_id": _uuid(record["claim_id"], "Invalid claim"),
              "revision": record["revision"]}
    if type(result["revision"]) is not int or result["revision"] < 1:
        raise MaterialError(400, "Invalid claim revision")
    if reason:
        result["reason"] = _short(record["reason"], 1000)
    if note:
        value = record["note"]
        result["note"] = None if value is None else _short(value, 1000)
    return result


def _parse_amend(record):
    _expect(record, {"action", "key", "claim_id", "expected_revision", "amount_vnd",
                     "certificates", "note", "reason"}, "Invalid claim amendment fields")
    note = record["note"]
    return {"claim_id": _uuid(record["claim_id"], "Invalid claim"),
            "expected_revision": _version(record["expected_revision"]),
            "amount": _vnd(record["amount_vnd"], "Invalid claim amount"),
            "links": _links(record["certificates"]),
            "note": None if note is None else _short(note, 1000),
            "reason": _short(record["reason"], 1000)}


def _version(value):
    if type(value) is not int or value < 1:
        raise MaterialError(400, "Invalid claim revision")
    return value


def _parse_advance(record):
    _expect(record, {"action", "key", "counterparty_id", "agreement_id", "amount_vnd",
                     "received_on", "note"}, "Invalid advance fields")
    note = record["note"]
    return {"counterparty_id": _uuid(record["counterparty_id"], "Invalid counterparty"),
            "agreement_id": _uuid(record["agreement_id"], "Invalid agreement"),
            "amount": _vnd(record["amount_vnd"], "Invalid advance amount"),
            "received_on": _day(record["received_on"]),
            "note": None if note is None else _short(note, 1000)}


def _parse_settlement(record):
    _expect(record, {"action", "key", "counterparty_id", "agreement_id", "amount_vnd",
                     "settled_on", "note", "applications"}, "Invalid settlement fields")
    note = record["note"]
    applications = record["applications"]
    if not isinstance(applications, list) or len(applications) > 100:
        raise MaterialError(400, "Invalid settlement applications")
    parsed = []
    seen = set()
    for item in applications:
        _expect(item, {"advance_id", "amount_vnd"}, "Invalid settlement application")
        advance_id = _uuid(item["advance_id"], "Invalid advance")
        if advance_id in seen:
            raise MaterialError(400, "Duplicate settlement application")
        seen.add(advance_id)
        parsed.append({"advance_id": advance_id,
                       "amount_vnd": _vnd(item["amount_vnd"], "Invalid application amount")})
    return {"counterparty_id": _uuid(record["counterparty_id"], "Invalid counterparty"),
            "agreement_id": _uuid(record["agreement_id"], "Invalid agreement"),
            "amount": _vnd(record["amount_vnd"], "Invalid settlement amount"),
            "settled_on": _day(record["settled_on"]),
            "note": None if note is None else _short(note, 1000),
            "applications": parsed}


def change(db, scope, record, session_hash=None, *, pilot=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid commercial command")
    action = record.get("action")
    if action == "create":
        data = _parse_create(record)
    elif action == "submit":
        data = _parse_decision(record, reason=False, note=False)
    elif action == "return":
        data = _parse_decision(record, reason=True, note=False)
    elif action == "amend":
        data = _parse_amend(record)
    elif action == "approve":
        data = _parse_decision(record, reason=False, note=True)
    elif action == "advance":
        data = _parse_advance(record)
    elif action == "settlement":
        data = _parse_settlement(record)
    else:
        raise MaterialError(400, "Unknown commercial action")
    key = _uuid(record["key"], "Invalid command key")
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            role = _authorize(db, scope, manager=pilot is None, session_hash=session_hash)
            if pilot is not None:
                pilot.require_command(scope, action)
                # This fixture also retains the deployed legacy trigger wall.
                if role != "manager":
                    raise MaterialError(403, "Manager required")
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/commercial-command/' || %s, 4717))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if receipt.pop("fingerprint") != fingerprint:
                    raise MaterialError(409, "Commercial command key reused")
                return receipt["result"]
            if action == "create":
                return _create(db, scope, project, data, key, fingerprint)
            if action == "submit":
                return _submit(db, scope, project, data, key, fingerprint)
            if action == "return":
                return _return(db, scope, project, data, key, fingerprint, pilot)
            if action == "amend":
                return _amend(db, scope, project, data, key, fingerprint)
            if action == "approve":
                return _approve(db, scope, project, data, key, fingerprint, pilot)
            if action == "advance":
                return _advance(db, scope, project, data, key, fingerprint)
            return _settlement(db, scope, project, data, key, fingerprint)
    except psycopg.errors.UniqueViolation as error:
        raise MaterialError(409, "Advance was already applied or the command was reused") from error


def _money(row, field):
    return int(row[field])


def read(db, scope, claim_id, session_hash=None, *, pilot=None):
    if not isinstance(claim_id, UUID):
        claim_id = _uuid(claim_id, "Invalid claim")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        if pilot is not None:
            pilot.require(scope, "read")
        claim = _claim(db, project, claim_id)
        party = _party(db, project, claim["party_type"], claim["party_id"])
        revisions = db.execute("""SELECT revision, supersedes_revision, amount_vnd, note,
                reason, actor_id, created_at FROM claim_revisions
            WHERE workspace_id=%s AND project_id=%s AND claim_id=%s ORDER BY revision""",
                              (*project, claim_id)).fetchall()
        certificates = {}
        items = []
        for revision in revisions:
            links = _links_of(db, project, claim_id, revision["revision"])
            decisions = _decisions_of(db, project, claim_id, revision["revision"])
            row = {**revision, "amount_vnd": _money(revision, "amount_vnd"),
                   "state": _state(decisions),
                   "created_at": revision["created_at"].isoformat(),
                   "decisions": [{"seq": item["seq"], "action": item["action"],
                                  "actor_id": str(item["actor_id"]),
                                  "decided_at": item["decided_at"].isoformat(),
                                  "reason": item["reason"]} for item in decisions],
                   "certificates": []}
            for link in links:
                certificate = _certificate(db, project, link["certificate_id"])
                claimed = _claimed(db, project, link["certificate_id"])
                row["certificates"].append({
                    "certificate_id": str(link["certificate_id"]),
                    "amount_vnd": _money(link, "amount_vnd"), "uom": certificate["uom"],
                    "certified_vnd": certificate["certified_vnd"],
                    "claimed_vnd": claimed,
                    "remaining_vnd": certificate["certified_vnd"] - claimed})
                certificates[str(link["certificate_id"])] = certificate["certified_vnd"]
            items.append(row)
        current = items[-1]
        return {"role": role, "claim_id": str(claim_id),
                "party_type": claim["party_type"], "party_id": str(claim["party_id"]),
                "party_name": party["name"], "state": current["state"],
                "revision": current["revision"], "amount_vnd": current["amount_vnd"],
                "revisions": items,
                "certificates": [{"certificate_id": key, "certified_vnd": value}
                                 for key, value in sorted(certificates.items())]}


def list_claims(db, scope, *, party_type=None, party_id=None, limit=DEFAULT_LIST_LIMIT,
                after=None, session_hash=None, pilot=None):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise MaterialError(400, "Invalid claim page")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        if pilot is not None:
            pilot.require(scope, "read")
        where = "c.workspace_id=%s AND c.project_id=%s"
        params = list(project)
        if party_type is not None or party_id is not None:
            if party_type not in PARTY_TYPES or party_id is None:
                raise MaterialError(400, "Invalid party filter")
            _party(db, project, party_type, party_id)
            where += " AND c.party_type=%s AND c.party_id=%s"
            params += [party_type, party_id]
        if after is not None:
            where += " AND (c.created_at, c.id) > (%s,%s)"
            params.extend(after)
        # Restrict the identity page before looking up its latest decisions and
        # names. Retain the original exclusion of claims without any revision.
        # The query is one snapshot; the project, filters and exact time/ID
        # order are carried in the WSGI adapter's signed cursor.
        rows = db.execute(f"""WITH claim_page AS MATERIALIZED (
            SELECT c.workspace_id, c.project_id, c.id, c.party_type, c.party_id,
                   c.created_at, r.revision, r.amount_vnd
            FROM payment_claims c
            JOIN LATERAL (
                SELECT r.revision, r.amount_vnd FROM claim_revisions r
                WHERE (r.workspace_id, r.project_id, r.claim_id)
                    = (c.workspace_id, c.project_id, c.id)
                ORDER BY r.revision DESC LIMIT 1
            ) r ON true
            WHERE {where} ORDER BY c.created_at, c.id LIMIT %s
        )
        SELECT c.id, c.party_type, c.party_id, c.created_at, o.name AS party_name,
               c.revision, c.amount_vnd,
               (SELECT d.action FROM claim_decisions d
                WHERE (d.workspace_id, d.project_id, d.claim_id, d.revision)
                    = (c.workspace_id, c.project_id, c.id, c.revision)
                ORDER BY d.seq DESC LIMIT 1) AS action
        FROM claim_page c
        JOIN project_counterparties p
          ON (p.workspace_id, p.project_id, p.id) = (c.workspace_id, c.project_id, c.party_id)
        JOIN counterparty_organizations o
          ON (o.workspace_id, o.id) = (p.workspace_id, p.organization_id)
        ORDER BY c.created_at, c.id""", (*params, limit + 1)).fetchall()
        anchor = ((rows[limit - 1]["created_at"], rows[limit - 1]["id"])
                  if len(rows) > limit else None)
        return {"role": role, "claims": [{
            "claim_id": str(row["id"]), "party_type": row["party_type"],
            "party_id": str(row["party_id"]), "party_name": row["party_name"],
            "revision": row["revision"], "amount_vnd": _money(row, "amount_vnd"),
            "state": _state([{"action": row["action"]}] if row["action"] else [])}
            for row in rows[:limit]], "after": anchor}


def read_advances(db, scope, *, counterparty_id=None, session_hash=None):
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        where = "a.workspace_id=%s AND a.project_id=%s"
        params = list(project)
        if counterparty_id is not None:
            where += " AND a.counterparty_id=%s"
            params.append(counterparty_id)
        rows = db.execute(f"""SELECT a.id, a.counterparty_id, a.agreement_id, a.amount_vnd,
                a.received_on, a.note, x.amount_vnd AS applied_vnd
            FROM advances a
            LEFT JOIN settlement_advance_applications x
              ON (x.workspace_id, x.project_id, x.advance_id) = (a.workspace_id, a.project_id, a.id)
            WHERE {where} ORDER BY a.created_at, a.id""", params).fetchall()
        return {"role": role, "advances": [{
            "advance_id": str(row["id"]), "counterparty_id": str(row["counterparty_id"]),
            "agreement_id": str(row["agreement_id"]), "amount_vnd": _money(row, "amount_vnd"),
            "received_on": row["received_on"].isoformat(), "note": row["note"],
            "applied_vnd": int(row["applied_vnd"] or 0),
            "outstanding_vnd": row["amount_vnd"] - int(row["applied_vnd"] or 0)}
            for row in rows]}


def read_settlements(db, scope, *, counterparty_id=None, session_hash=None):
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        where = "s.workspace_id=%s AND s.project_id=%s"
        params = list(project)
        if counterparty_id is not None:
            where += " AND s.counterparty_id=%s"
            params.append(counterparty_id)
        rows = db.execute(f"""SELECT s.id, s.counterparty_id, s.agreement_id, s.amount_vnd,
                s.settled_on, s.note FROM settlements s WHERE {where}
            ORDER BY s.created_at, s.id""", params).fetchall()
        items = []
        for row in rows:
            applications = db.execute("""SELECT x.advance_id, x.amount_vnd, a.amount_vnd AS advance_vnd
                FROM settlement_advance_applications x
                JOIN advances a ON (a.workspace_id, a.project_id, a.id)
                  = (x.workspace_id, x.project_id, x.advance_id)
                WHERE x.workspace_id=%s AND x.project_id=%s AND x.settlement_id=%s
                ORDER BY x.advance_id""", (*project, row["id"])).fetchall()
            items.append({
                "settlement_id": str(row["id"]), "counterparty_id": str(row["counterparty_id"]),
                "agreement_id": str(row["agreement_id"]),
                "amount_vnd": _money(row, "amount_vnd"),
                "settled_on": row["settled_on"].isoformat(), "note": row["note"],
                "applied_vnd": sum(item["amount_vnd"] for item in applications),
                "applications": [{"advance_id": str(item["advance_id"]),
                                  "amount_vnd": item["amount_vnd"],
                                  "outstanding_vnd": item["advance_vnd"] - item["amount_vnd"]}
                                 for item in applications]})
        return {"role": role, "settlements": items}


def command_status(db, scope, key, session_hash=None, *, pilot=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        if pilot is not None:
            pilot.require(scope, "receipt")
        receipt = _receipt(db, scope, _uuid(key, "Invalid command key"))
        if receipt is None or (pilot is not None and receipt["action"] not in CLAIM_ACTION):
            raise MaterialError(404, "Unknown commercial command")
        return receipt["result"]
