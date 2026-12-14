"""Material allowances and purchase orders.

Row 13 keeps one material allowance per work item/BoQ line, expressed in the
line's published unit with no conversion. Its limit is revisioned with a reason
so previous terms stay readable; consumption is the effective installed quantity
(shared selector: a committed successor replaces its predecessor) of the exact
pinned BoQ line and the over-limit flag is computed on read, never clamped.
Net stock issued on the same pin is exposed as a separate basis alongside
installed consumption; the two are not added until Stores decides the basis.

OD-6 (production decisions 2026-12-12): allowances are two-step. Any project
member proposes an allowance/limit revision (pending, never effective); a
project manager other than the proposer approves it. Reads/judgement count
only the latest approved version; a pending proposal is visible alongside but
stays non-effective until approval, and a revision cannot stack on a pending
proposal. Purchase-order issue requires issuer != creator. Cancellation
requires canceller != issuer once issued -- interpretive choice flagged for
the owner: a draft (no issuer yet) may be cancelled by its creator and an
issued order may be cancelled by its creator (independent of the issuer),
but the issuer themselves may not undo their own issuance.

Row 14 keeps purchase orders issued to a project supplier against pinned BoQ
lines, with ordered quantity, integer VND unit price and draft/issued/cancelled
state. Each line starts with zero received quantity, so outstanding delivery is
ordered minus received and reconciles with the delivery receipts of S4-003.
"""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from .effective_measurements import current_released
from .material_requests import MaterialError, _membership, _session, _short
from .tasks import identifier

MAX_BODY = 64 * 1024
MAX_VERSION = 2**31 - 1
MAX_LINES = 20
MAX_HISTORY = 20
UNITS = ("m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls")
QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?")
POSITIVE = re.compile(r"(?:0\.[0-9]{1,3}|[1-9][0-9]{0,8}(?:\.[0-9]{1,3})?)")
PRICE = re.compile(r"0|[1-9][0-9]{0,14}")
CODE = re.compile(r"[A-Z0-9][A-Z0-9._/-]{0,31}")
ACTIONS = ("allowance", "revise_allowance", "approve_allowance", "purchase_order", "issue", "cancel")


def _expect(record, fields, message):
    if not isinstance(record, dict) or set(record) != fields:
        raise MaterialError(400, message)


def _uuid(value):
    return identifier(value)


def _quantity(value, label, *, zero=False):
    pattern = QUANTITY if zero else POSITIVE
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise MaterialError(400, f"Invalid {label}")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, f"Invalid {label}") from error
    if (parsed < 0) if zero else (parsed <= 0):
        raise MaterialError(400, f"Invalid {label}")
    if parsed > Decimal("999999999.999"):
        raise MaterialError(400, f"Invalid {label}")
    return parsed


def _price(value):
    if not isinstance(value, str) or not PRICE.fullmatch(value):
        raise MaterialError(400, "Invalid unit price")
    parsed = int(value)
    if parsed > 999999999999999:
        raise MaterialError(400, "Invalid unit price")
    return parsed


def _unit(value):
    if value not in UNITS:
        raise MaterialError(400, "Invalid supply unit")
    return value


def _boq_version(value):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise MaterialError(400, "Invalid BoQ version")
    return value


def _version(value, label):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise MaterialError(400, f"Invalid {label}")
    return value


def _code(value):
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise MaterialError(400, "Invalid purchase order code")
    return value


def _parse_allowance(record):
    _expect(record, {"action", "key", "boq_version", "boq_item_id", "unit", "limit_quantity"},
            "Invalid allowance fields")
    return {"boq_version": _boq_version(record["boq_version"]),
            "boq_item_id": _uuid(record["boq_item_id"]), "unit": _unit(record["unit"]),
            "limit_quantity": _quantity(record["limit_quantity"], "allowance limit", zero=True)}


def _parse_revise(record):
    _expect(record, {"action", "key", "allowance_id", "expected_version", "limit_quantity",
                     "reason"}, "Invalid allowance revision fields")
    return {"allowance_id": _uuid(record["allowance_id"]),
            "expected_version": _version(record["expected_version"], "allowance version"),
            "limit_quantity": _quantity(record["limit_quantity"], "allowance limit", zero=True),
            "reason": _short(record["reason"], 1000)}


def _parse_approve_allowance(record):
    _expect(record, {"action", "key", "allowance_id", "version"},
            "Invalid allowance approval fields")
    return {"allowance_id": _uuid(record["allowance_id"]),
            "version": _version(record["version"], "allowance version")}


def _parse_order_line(source):
    _expect(source, {"boq_version", "boq_item_id", "unit", "ordered_quantity", "unit_price_vnd"},
            "Invalid purchase order line fields")
    return {"boq_version": _boq_version(source["boq_version"]),
            "boq_item_id": _uuid(source["boq_item_id"]), "unit": _unit(source["unit"]),
            "ordered_quantity": _quantity(source["ordered_quantity"], "ordered quantity"),
            "unit_price_vnd": _price(source["unit_price_vnd"])}


def _parse_order(record):
    _expect(record, {"action", "key", "supplier_id", "code", "lines"},
            "Invalid purchase order fields")
    lines = record["lines"]
    if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_LINES:
        raise MaterialError(400, "Invalid purchase order lines")
    return {"supplier_id": _uuid(record["supplier_id"]), "code": _code(record["code"]),
            "lines": [_parse_order_line(item) for item in lines]}


def _parse_decision(record, cancel):
    fields = {"action", "key", "purchase_order_id", "expected_version"}
    if cancel:
        fields.add("reason")
    _expect(record, fields, "Invalid purchase order decision fields")
    data = {"purchase_order_id": _uuid(record["purchase_order_id"]),
            "expected_version": _version(record["expected_version"], "purchase order version")}
    if cancel:
        data["reason"] = _short(record["reason"], 1000)
    return data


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


def _require_independent(actor, other_id, message):
    # OD-2/OD-6 pilot identity is the account_id: distinct accounts stand in
    # for distinct people, enforced in-transaction here (and by the 023
    # triggers as a direct-SQL backstop). One person holding two accounts
    # could still satisfy this check, so it is NOT person-level enforcement;
    # production person identity is one SSO subject per person (Workstream C),
    # which is where the "even through another account" ban becomes real.
    if other_id is not None and str(actor) == str(other_id):
        raise MaterialError(403, message)


def _lock_allowance(db, scope, allowance_id):
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/supply-allowance/' || %s, 4711))""",
               (f"{scope.workspace}/{scope.project}/{allowance_id}",))


def _receipt(db, scope, key):
    return db.execute("""SELECT action, fingerprint, result FROM supply_commands
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _save_receipt(db, scope, project, action, key, fingerprint, result):
    db.execute("""INSERT INTO supply_commands
        (workspace_id, project_id, actor_id, command_key, action, fingerprint, result)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (*project, scope.actor, key, action, fingerprint, Jsonb(result)))


def _pinned_line(db, project, item):
    """The exact published BoQ line a supply record pins, with its unit."""
    return db.execute("""SELECT unit FROM boq_lines
        WHERE workspace_id=%s AND project_id=%s AND version=%s AND work_item_id=%s""",
                      (*project, item["boq_version"], item["boq_item_id"])).fetchone()


def _create_allowance(db, scope, project, data, key, fingerprint):
    # OD-6 step 1: any member proposes; the version starts pending and is
    # not effective until a different manager approves it (023 trigger).
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/supply-allowance-line/' || %s, 4711))""",
               (f"{scope.workspace}/{scope.project}/{data['boq_version']}/{data['boq_item_id']}",))
    line = _pinned_line(db, project, data)
    if line is None or line["unit"] == "":
        raise MaterialError(409, "Allowance is not pinned to a measured BoQ line")
    if line["unit"] != data["unit"]:
        raise MaterialError(409, "Allowance unit does not match the pinned BoQ line")
    if db.execute("""SELECT 1 FROM supply_allowance_versions
            WHERE workspace_id=%s AND project_id=%s AND boq_version=%s AND boq_item_id=%s
              AND version=1""",
                  (*project, data["boq_version"], data["boq_item_id"])).fetchone():
        raise MaterialError(409, "Allowance already exists for this BoQ line")
    allowance = uuid4()
    db.execute("""INSERT INTO supply_allowances (workspace_id, project_id, id, created_by)
        VALUES (%s,%s,%s,%s)""", (*project, allowance, scope.actor))
    row = db.execute("""INSERT INTO supply_allowance_versions
        (workspace_id, project_id, allowance_id, version, boq_version, boq_item_id, unit,
         limit_quantity, actor_id, status, proposed_by)
        VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,'pending',%s)
        RETURNING created_at""",
               (*project, allowance, data["boq_version"], data["boq_item_id"], data["unit"],
                str(data["limit_quantity"]), scope.actor, scope.actor)).fetchone()
    result = {"action": "allowance", "allowance_id": str(allowance), "version": 1,
              "boq_version": data["boq_version"], "boq_item_id": str(data["boq_item_id"]),
              "unit": data["unit"], "limit_quantity": format(data["limit_quantity"], ".3f"),
              "status": "pending", "proposed_by": str(scope.actor), "approved_by": None,
              "approved_at": None, "proposed_at": row["created_at"].isoformat()}
    _save_receipt(db, scope, project, "allowance", key, fingerprint, result)
    return result


def _revise_allowance(db, scope, project, data, key, fingerprint):
    # OD-6: a revision is a new pending proposal on top of the latest
    # approved version; the approved terms stay effective until approval.
    # A pending head refuses further revision (no stacking).
    _lock_allowance(db, scope, data["allowance_id"])
    allowance = db.execute("""SELECT id FROM supply_allowances
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                           (*project, data["allowance_id"])).fetchone()
    if allowance is None:
        raise MaterialError(404, "Unknown allowance")
    head = db.execute("""SELECT version, boq_version, boq_item_id, unit, status
        FROM supply_allowance_versions
        WHERE workspace_id=%s AND project_id=%s AND allowance_id=%s
        ORDER BY version DESC LIMIT 1""",
                      (*project, data["allowance_id"])).fetchone()
    if head is None or head["version"] != data["expected_version"]:
        raise MaterialError(409, "Allowance changed; reload before retry")
    if head["status"] != "approved":
        raise MaterialError(409, "Allowance has a pending proposal; reload before retry")
    version = head["version"] + 1
    row = db.execute("""INSERT INTO supply_allowance_versions
        (workspace_id, project_id, allowance_id, version, supersedes_version, boq_version,
         boq_item_id, unit, limit_quantity, reason, actor_id, status, proposed_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s)
        RETURNING created_at""",
               (*project, data["allowance_id"], version, head["version"], head["boq_version"],
                head["boq_item_id"], head["unit"], str(data["limit_quantity"]), data["reason"],
                scope.actor, scope.actor)).fetchone()
    result = {"action": "revise_allowance", "allowance_id": str(data["allowance_id"]),
              "version": version, "supersedes_version": head["version"],
              "boq_version": head["boq_version"], "boq_item_id": str(head["boq_item_id"]),
              "unit": head["unit"], "limit_quantity": format(data["limit_quantity"], ".3f"),
              "reason": data["reason"], "status": "pending",
              "proposed_by": str(scope.actor), "approved_by": None, "approved_at": None,
              "proposed_at": row["created_at"].isoformat()}
    _save_receipt(db, scope, project, "revise_allowance", key, fingerprint, result)
    return result


def _approve_allowance(db, scope, project, data, key, fingerprint):
    # OD-6 step 2: a manager other than the proposer approves the pending
    # head version, making it (and only it) effective. Independence is
    # checked before the pending state so a forbidden member gets 403 on a
    # record they can see; the check runs after the receipt lookup in
    # change(), so a denial saves no row/receipt while an exact committed
    # replay still returns its original result.
    _lock_allowance(db, scope, data["allowance_id"])
    allowance = db.execute("""SELECT id FROM supply_allowances
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                           (*project, data["allowance_id"])).fetchone()
    if allowance is None:
        raise MaterialError(404, "Unknown allowance")
    row = db.execute("""SELECT version, supersedes_version, boq_version, boq_item_id, unit,
            limit_quantity::text AS limit_quantity, reason, actor_id, created_at,
            status, proposed_by, approved_by, approved_at
        FROM supply_allowance_versions
        WHERE workspace_id=%s AND project_id=%s AND allowance_id=%s AND version=%s""",
                     (*project, data["allowance_id"], data["version"])).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown allowance version")
    _require_independent(scope.actor, row["proposed_by"],
                         "Allowance proposer cannot approve it")
    if row["status"] != "pending":
        raise MaterialError(409, "Allowance version is not pending")
    head = db.execute("""SELECT version FROM supply_allowance_versions
        WHERE workspace_id=%s AND project_id=%s AND allowance_id=%s
        ORDER BY version DESC LIMIT 1""",
                      (*project, data["allowance_id"])).fetchone()
    if head is None or head["version"] != data["version"]:
        raise MaterialError(409, "Allowance changed; reload before retry")
    approved = db.execute("""UPDATE supply_allowance_versions
        SET status='approved', approved_by=%s, approved_at=clock_timestamp()
        WHERE workspace_id=%s AND project_id=%s AND allowance_id=%s AND version=%s
          AND status='pending'
        RETURNING version, supersedes_version, boq_version, boq_item_id, unit,
                  limit_quantity::text AS limit_quantity, reason, actor_id, created_at,
                  status, proposed_by, approved_by, approved_at""",
                          (scope.actor, *project, data["allowance_id"], data["version"])).fetchone()
    if approved is None:
        raise MaterialError(409, "Allowance version is not pending")
    result = {"action": "approve_allowance", "allowance_id": str(data["allowance_id"]),
              "version": approved["version"], "supersedes_version": approved["supersedes_version"],
              "boq_version": approved["boq_version"], "boq_item_id": str(approved["boq_item_id"]),
              "unit": approved["unit"],
              "limit_quantity": format(Decimal(approved["limit_quantity"]), ".3f"),
              "reason": approved["reason"], "status": "approved",
              "proposed_by": str(approved["proposed_by"]),
              "approved_by": str(approved["approved_by"]),
              "approved_at": approved["approved_at"].isoformat(),
              "proposed_at": approved["created_at"].isoformat()}
    _save_receipt(db, scope, project, "approve_allowance", key, fingerprint, result)
    return result


def _create_order(db, scope, project, data, key, fingerprint):
    supplier = db.execute("""SELECT role FROM project_counterparties
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                          (*project, data["supplier_id"])).fetchone()
    if supplier is None:
        raise MaterialError(404, "Unknown supplier")
    if supplier["role"] != "supplier":
        raise MaterialError(409, "Purchase order requires a supplier counterparty")
    if db.execute("""SELECT 1 FROM purchase_orders
            WHERE workspace_id=%s AND project_id=%s AND code=%s""",
                  (*project, data["code"])).fetchone():
        raise MaterialError(409, "Purchase order code already used on the project")
    order = uuid4()
    db.execute("""INSERT INTO purchase_orders
        (workspace_id, project_id, id, supplier_id, code, state, version, created_by)
        VALUES (%s,%s,%s,%s,%s,'draft',1,%s)""",
               (*project, order, data["supplier_id"], data["code"], scope.actor))
    lines = []
    for position, item in enumerate(data["lines"], start=1):
        line = _pinned_line(db, project, item)
        if line is None or line["unit"] == "":
            raise MaterialError(409, "Purchase order line is not pinned to a measured BoQ line")
        if line["unit"] != item["unit"]:
            raise MaterialError(409, "Purchase order line unit does not match the pinned BoQ line")
        line_id = uuid4()
        db.execute("""INSERT INTO purchase_order_lines
            (workspace_id, project_id, order_id, id, position, boq_version, boq_item_id,
             unit, ordered_quantity, unit_price_vnd, created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, order, line_id, position, item["boq_version"], item["boq_item_id"],
                    item["unit"], str(item["ordered_quantity"]), item["unit_price_vnd"],
                    scope.actor))
        amount = (int(item["ordered_quantity"] * 1000) * item["unit_price_vnd"] + 500) // 1000
        lines.append({"line_id": str(line_id), "position": position,
                      "boq_version": item["boq_version"],
                      "boq_item_id": str(item["boq_item_id"]), "unit": item["unit"],
                      "ordered_quantity": format(item["ordered_quantity"], ".3f"),
                      "unit_price_vnd": item["unit_price_vnd"], "amount_vnd": amount,
                      "received_quantity": "0.000",
                      "outstanding_quantity": format(item["ordered_quantity"], ".3f")})
    result = {"action": "purchase_order", "purchase_order_id": str(order),
              "supplier_id": str(data["supplier_id"]), "code": data["code"], "state": "draft",
              "version": 1, "lines": lines}
    _save_receipt(db, scope, project, "purchase_order", key, fingerprint, result)
    return result


def _decision(db, scope, project, data, key, fingerprint, action, *, pilot=None, session_hash=None):
    row = db.execute("""SELECT id, state, version, created_by, issued_by FROM purchase_orders
        WHERE workspace_id=%s AND project_id=%s AND id=%s FOR UPDATE""",
                     (*project, data["purchase_order_id"])).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown purchase order")
    if pilot is not None:
        _session(db, scope, session_hash)
        pilot.require_independent(scope, row["id"], row["created_by"])
    if row["version"] != data["expected_version"]:
        raise MaterialError(409, "Purchase order changed; reload before retry")
    # OD-6 independence runs after the receipt lookup in change() (exact
    # replays still return their stored result) and before the state check,
    # so a forbidden actor gets 403 on a record they can see and no
    # receipt/row is saved. Issue: issuer != creator. Cancel: canceller !=
    # issuer once issued (see module docstring for the draft rationale).
    if action == "issue":
        _require_independent(scope.actor, row["created_by"],
                             "Purchase order creator cannot issue it")
        if row["state"] != "draft":
            raise MaterialError(409, "Only a draft purchase order can be issued")
        state, version = "issued", row["version"] + 1
        db.execute("""UPDATE purchase_orders
            SET state=%s, version=%s, issued_by=%s, issued_at=clock_timestamp()
            WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                   (state, version, scope.actor, *project, data["purchase_order_id"]))
        result = {"action": "issue", "purchase_order_id": str(data["purchase_order_id"]),
                  "state": state, "version": version}
    else:
        _require_independent(scope.actor, row["issued_by"],
                             "Purchase order issuer cannot cancel it")
        if row["state"] not in ("draft", "issued"):
            raise MaterialError(409, "Only a draft or issued purchase order can be cancelled")
        state, version = "cancelled", row["version"] + 1
        db.execute("""UPDATE purchase_orders
            SET state=%s, version=%s, cancelled_by=%s, cancelled_at=clock_timestamp(),
                cancel_reason=%s
            WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                   (state, version, scope.actor, data["reason"], *project,
                    data["purchase_order_id"]))
        result = {"action": "cancel", "purchase_order_id": str(data["purchase_order_id"]),
                  "state": state, "version": version, "reason": data["reason"]}
    _save_receipt(db, scope, project, action, key, fingerprint, result)
    return result


def _parse_command(record, action):
    if action == "allowance":
        data = _parse_allowance(record)
    elif action == "revise_allowance":
        data = _parse_revise(record)
    elif action == "approve_allowance":
        data = _parse_approve_allowance(record)
    elif action == "purchase_order":
        data = _parse_order(record)
    elif action == "issue":
        data = _parse_decision(record, cancel=False)
    elif action == "cancel":
        data = _parse_decision(record, cancel=True)
    else:
        raise MaterialError(400, "Unknown supply action")
    key = identifier(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    return data, key, fingerprint


def change(db, scope, record, session_hash=None, *, pilot=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid supply command")
    action = record.get("action")
    if pilot is None:
        data, key, fingerprint = _parse_command(record, action)
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            if pilot is not None and session_hash is None:
                raise MaterialError(401, "Session required")
            # OD-6: proposing an allowance/revision is open to any member on
            # the ordinary path; approving it and every purchase-order step
            # stay manager-only. The isolated pilot harness retains the
            # legacy manager wall for every action it routes (as in #70).
            # The role gate still precedes the receipt lookup (receipts are
            # re-authorized, as elsewhere); distinct-actor checks run after
            # it inside the handlers, preserving exact replay semantics.
            _authorize(db, scope,
                       manager=pilot is not None
                       or action not in ("allowance", "revise_allowance"),
                       session_hash=session_hash)
            if pilot is not None:
                pilot.require_command(scope, "orders", action)
                data, key, fingerprint = _parse_command(record, action)
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/supply/' || %s, 4711))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if pilot is not None and not pilot.owns("orders", receipt["result"]):
                    raise MaterialError(404, "Unknown supply command")
                if receipt["fingerprint"] != fingerprint:
                    raise MaterialError(409, "Supply command key reused")
                return receipt["result"]
            if action == "allowance":
                return _create_allowance(db, scope, project, data, key, fingerprint)
            if action == "revise_allowance":
                return _revise_allowance(db, scope, project, data, key, fingerprint)
            if action == "approve_allowance":
                return _approve_allowance(db, scope, project, data, key, fingerprint)
            if action == "purchase_order":
                return _create_order(db, scope, project, data, key, fingerprint)
            return _decision(db, scope, project, data, key, fingerprint, action,
                             pilot=pilot, session_hash=session_hash)
    except UniqueViolation as error:
        # A competing writer won a unique key: the whole command rolled back,
        # so report a reloadable conflict instead of a partial write.
        raise MaterialError(409, "Supply record changed; reload before retry") from error


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, _uuid(key))
        if receipt is None:
            raise MaterialError(404, "Unknown supply command")
        return receipt["result"]


def _allowance_rows(db, project, limit, after):
    rows = db.execute(f"""
        SELECT a.id AS allowance_id, ev.version AS effective_version,
               ev.limit_quantity::text AS effective_limit_raw,
               ev.actor_id AS effective_actor_id, ev.approved_by AS effective_approved_by,
               ev.approved_at AS effective_approved_at,
               hv.version AS head_version, hv.status AS head_status,
               hv.supersedes_version, hv.boq_version, hv.boq_item_id, hv.unit,
               hv.limit_quantity::text AS head_limit_raw, hv.reason,
               hv.created_at, hv.proposed_by AS head_proposed_by, hv.approved_by AS head_approved_by,
               hv.approved_at AS head_approved_at,
               COALESCE(ec.display_name, hc.display_name, 'Tài khoản cũ') AS actor,
               w.code AS boq_code, b.name AS boq_name,
               (SELECT sum(q.quantity)::text FROM quantity_measurements q
                 WHERE q.workspace_id=hv.workspace_id AND q.project_id=hv.project_id
                   AND q.boq_version=hv.boq_version AND q.boq_item_id=hv.boq_item_id
                   AND q.unit=hv.unit AND q.direction='installed'
                   AND {current_released('q')})
                   AS installed_quantity,
               (SELECT (COALESCE((SELECT sum(m.quantity) FROM stock_movements m
                                   WHERE m.workspace_id=hv.workspace_id AND m.project_id=hv.project_id
                                     AND m.boq_version=hv.boq_version AND m.boq_item_id=hv.boq_item_id
                                     AND m.unit=hv.unit AND m.kind='issue'), 0)
                        - COALESCE((SELECT sum(rv.quantity) FROM stock_movements rv
                                      JOIN stock_movements orig
                                        ON (orig.workspace_id, orig.project_id, orig.id)
                                         = (rv.workspace_id, rv.project_id, rv.reverses_movement_id)
                                     WHERE rv.workspace_id=hv.workspace_id AND rv.project_id=hv.project_id
                                       AND rv.boq_version=hv.boq_version AND rv.boq_item_id=hv.boq_item_id
                                       AND rv.unit=hv.unit AND rv.kind='reversal' AND orig.kind='issue'), 0)))::text
                   AS stock_issued_quantity
        FROM supply_allowances a
        LEFT JOIN LATERAL (
            SELECT lv.* FROM supply_allowance_versions lv
            WHERE lv.workspace_id=a.workspace_id AND lv.project_id=a.project_id
              AND lv.allowance_id=a.id AND lv.status='approved'
            ORDER BY lv.version DESC LIMIT 1
        ) ev ON true
        JOIN LATERAL (
            SELECT lv.* FROM supply_allowance_versions lv
            WHERE lv.workspace_id=a.workspace_id AND lv.project_id=a.project_id
              AND lv.allowance_id=a.id
            ORDER BY lv.version DESC LIMIT 1
        ) hv ON true
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id)
           = (hv.workspace_id, hv.project_id, hv.boq_item_id)
        JOIN boq_lines b
          ON (b.workspace_id, b.project_id, b.version, b.work_item_id)
           = (hv.workspace_id, hv.project_id, hv.boq_version, hv.boq_item_id)
        LEFT JOIN sandbox_credentials ec ON ec.account_id = ev.actor_id
        LEFT JOIN sandbox_credentials hc ON hc.account_id = hv.actor_id
        WHERE a.workspace_id=%s AND a.project_id=%s AND a.id > %s
        ORDER BY a.id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    ids = [row["allowance_id"] for row in items]
    versions = db.execute("""SELECT lv.allowance_id, lv.version, lv.supersedes_version,
            lv.limit_quantity::text AS limit_quantity, lv.reason, lv.created_at,
            lv.status, lv.proposed_by, lv.approved_by, lv.approved_at,
            COALESCE(c.display_name, 'Tài khoản cũ') AS actor,
            COALESCE(ac.display_name, 'Tài khoản cũ') AS approved_by_name
        FROM supply_allowance_versions lv
        LEFT JOIN sandbox_credentials c ON c.account_id = lv.actor_id
        LEFT JOIN sandbox_credentials ac ON ac.account_id = lv.approved_by
        WHERE lv.workspace_id=%s AND lv.project_id=%s AND lv.allowance_id = ANY(%s)
        ORDER BY lv.allowance_id, lv.version""", (*project, ids)).fetchall() if ids else []
    history = {}
    for row in versions:
        history.setdefault(row.pop("allowance_id"), []).append(row)
    for row in items:
        # OD-6: judgement uses approved terms only. limit_quantity/version
        # keep their historical meaning (the effective version) and fall
        # back to the pending head for display when nothing is approved
        # yet; approval_status/pending_* make that distinction explicit.
        effective_raw = row.pop("effective_limit_raw")
        effective_limit = Decimal(effective_raw) if effective_raw is not None else None
        head_limit = Decimal(row.pop("head_limit_raw"))
        pending_version = row["head_version"] if row["head_status"] == "pending" else None
        display_limit = effective_limit if effective_limit is not None else head_limit
        installed = (Decimal(row["installed_quantity"])
                     if row["installed_quantity"] is not None else Decimal(0))
        row["version"] = row["effective_version"] if effective_limit is not None else row["head_version"]
        row["limit_quantity"] = format(display_limit, ".3f")
        row["effective_limit_quantity"] = (format(effective_limit, ".3f")
                                           if effective_limit is not None else None)
        row["pending_version"] = pending_version
        row["pending_limit_quantity"] = (format(head_limit, ".3f")
                                         if pending_version is not None else None)
        row["pending_proposed_by"] = (str(row["head_proposed_by"])
                                      if pending_version is not None else None)
        row["approval_status"] = "pending" if pending_version is not None else "approved"
        row["effective_approved_by"] = (None if row["effective_approved_by"] is None
                                        else str(row["effective_approved_by"]))
        row["effective_approved_at"] = row.pop("effective_approved_at")
        row.pop("effective_actor_id"); row.pop("head_version"); row.pop("head_status")
        row.pop("head_proposed_by"); row.pop("head_approved_by"); row.pop("head_approved_at")
        stock_issued = (Decimal(row["stock_issued_quantity"])
                        if row.get("stock_issued_quantity") is not None else Decimal(0))
        # Bases are exposed separately and never silently conflated (A2):
        # the allowance limit is judged on effective installed quantity only;
        # net stock issued (issues minus reversals of issues, on the exact
        # pinned line/unit) is reported alongside, NOT added in - whether
        # Stores wants issued, installed or a consumption factor is an open
        # Stores decision, so no combined figure is invented here.
        # ``total_quantity`` is kept as a deprecated alias of the installed
        # basis for existing consumers.
        row["stock_issued_quantity"] = format(stock_issued, ".3f")
        row["consumption"] = {
            "basis": "installed",
            "installed_quantity": format(installed, ".3f"),
            "stock_issued_quantity": format(stock_issued, ".3f"),
            "stock_issued_basis": "net_issues_minus_issue_reversals",
            "total_quantity": format(installed, ".3f"),
        }
        if effective_limit is None:
            # No approved terms yet: the pending proposal is visible above
            # but judges nothing (no remaining/over-limit verdict).
            row["remaining_quantity"] = None
            row["over_limit"] = False
            row["status"] = "pending_approval"
        else:
            row["remaining_quantity"] = format(effective_limit - installed, ".3f")
            row["over_limit"] = installed > effective_limit
            row["status"] = "over_limit" if row["over_limit"] else "within_limit"
        history_rows = history.get(row["allowance_id"], [])
        for entry in history_rows:
            entry["limit_quantity"] = format(Decimal(entry["limit_quantity"]), ".3f")
            if entry["approved_by"] is None:
                entry["approved_by_name"] = None
        row["history"] = history_rows[-MAX_HISTORY:]
        row["history_truncated"] = len(history_rows) > MAX_HISTORY
    return {"items": items, "after": items[-1]["allowance_id"] if len(rows) > limit else None}


def _order_rows(db, project, limit, after):
    rows = db.execute("""
        SELECT o.id AS purchase_order_id, o.code, o.state, o.version, o.supplier_id,
               o.created_by, o.issued_by, o.cancelled_by,
               o.created_at, o.issued_at, o.cancelled_at, o.cancel_reason,
               org.name AS supplier_name, c.role AS supplier_role,
               cr.display_name AS created_by_name,
               i.display_name AS issued_by_name, x.display_name AS cancelled_by_name
        FROM purchase_orders o
        JOIN project_counterparties c
          ON (c.workspace_id, c.project_id, c.id)
           = (o.workspace_id, o.project_id, o.supplier_id)
        JOIN counterparty_organizations org
          ON (org.workspace_id, org.id) = (c.workspace_id, c.organization_id)
        LEFT JOIN sandbox_credentials cr ON cr.account_id = o.created_by
        LEFT JOIN sandbox_credentials i ON i.account_id = o.issued_by
        LEFT JOIN sandbox_credentials x ON x.account_id = o.cancelled_by
        WHERE o.workspace_id=%s AND o.project_id=%s AND o.id > %s
        ORDER BY o.id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    ids = [row["purchase_order_id"] for row in items]
    lines = db.execute("""
        SELECT l.order_id, l.id AS line_id, l.position, l.boq_version, l.boq_item_id, l.unit,
               l.ordered_quantity::text AS ordered_quantity, l.unit_price_vnd, l.amount_vnd,
               l.received_quantity::text AS received_quantity,
               w.code AS boq_code, b.name AS boq_name
        FROM purchase_order_lines l
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id) = (l.workspace_id, l.project_id, l.boq_item_id)
        JOIN boq_lines b
          ON (b.workspace_id, b.project_id, b.version, b.work_item_id)
           = (l.workspace_id, l.project_id, l.boq_version, l.boq_item_id)
        WHERE l.workspace_id=%s AND l.project_id=%s AND l.order_id = ANY(%s)
        ORDER BY l.order_id, l.position""", (*project, ids)).fetchall() if ids else []
    grouped = {}
    for row in lines:
        ordered = Decimal(row["ordered_quantity"])
        received = Decimal(row["received_quantity"])
        row["ordered_quantity"] = format(ordered, ".3f")
        row["received_quantity"] = format(received, ".3f")
        row["outstanding_quantity"] = format(ordered - received, ".3f")
        row["unit_price_vnd"] = int(row["unit_price_vnd"])
        row["amount_vnd"] = int(row["amount_vnd"])
        grouped.setdefault(row.pop("order_id"), []).append(row)
    for row in items:
        row["lines"] = grouped.get(row["purchase_order_id"], [])
    return {"items": items, "after": items[-1]["purchase_order_id"] if len(rows) > limit else None}


def read(db, scope, *, view="allowances", limit=50, after=None, session_hash=None):
    if view not in ("allowances", "orders"):
        raise MaterialError(400, "Unknown supply view")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise MaterialError(400, "Invalid supply page")
    if after is not None and not isinstance(after, UUID):
        raise MaterialError(400, "Invalid supply page")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        result = {"role": role, "project_name": project_name, "view": view}
        if view == "orders":
            return {**result, **_order_rows(db, project, limit, after)}
        return {**result, **_allowance_rows(db, project, limit, after)}
